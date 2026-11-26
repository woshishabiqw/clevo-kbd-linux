#!/usr/bin/env python3
"""
clevo-kbd-daemon - 监听 Fn 热键输入设备，用 /proc/acpi/call 控制键盘背光

为什么用守护进程而不是内核模块直接调 ACPI：
  本机型上内核态 acpi_evaluate_object 调用 SCMD(0x67) 不生效，
  而用户态写 /proc/acpi/call 有效（已实测）。所以由 root 守护进程做控制。

用法（由 systemd 以 root 启动）:
  clevo-kbd-daemon.py
"""
import os
import sys
import struct
import glob
import time
import signal

ACPI_CALL = "/proc/acpi/call"
STATE_FILE = "/var/lib/clevo-kbd/level"
DEVICE_NAME = "Clevo/Hasee Fn Hotkeys"

LEVEL_MIN, LEVEL_MAX, LEVEL_OFF = 0, 9, 10


def log(msg):
    print(msg, flush=True)


# ---------- ACPI ----------
def _write_call(cmd):
    with open(ACPI_CALL, "w") as f:
        f.write(cmd)
    with open(ACPI_CALL, "rb") as f:
        return f.read().split(b"\0")[0].decode(errors="ignore").strip()


def acpi_scmd(args):
    return _write_call("\\_SB.WMI.SCMD 0x00 0x67 0x%08x" % args)


def enable_hotkeys():
    """打开 HKDR 热键上报开关。

    注意：必须由用户态写入 /proc/acpi/call 才生效。
    内核态 acpi_evaluate_object 在本机型上无效，所以驱动不做这件事。
    HKDR 是易失的 Name，重启/休眠恢复后需要重新打开。
    """
    try:
        ret = _write_call("\\_SB.WMI.SCMD 0x00 0x46 0x00")
        log("已打开 Fn 热键上报 (HKDR=1) ret=%s" % ret)
        return True
    except Exception as e:
        log("打开 HKDR 失败: %s" % e)
        return False


def set_backlight(level):
    level = max(LEVEL_MIN, min(LEVEL_OFF, level))
    args = (0x0D << 28) | ((level & 0x0F) << 12)
    try:
        ret = acpi_scmd(args)
        log("backlight -> level %d (args=0x%08x) ret=%s" % (level, args, ret))
        return True
    except Exception as e:
        log("ACPI 写入失败: %s" % e)
        return False


# ---------- 状态 ----------
def load_level():
    try:
        v = int(open(STATE_FILE).read().strip())
        if LEVEL_MIN <= v <= LEVEL_MAX:
            return v
    except Exception:
        pass
    return 3


def save_level(level):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w") as f:
            f.write(str(level))
    except Exception as e:
        log("保存状态失败: %s" % e)


# ---------- 设备 ----------
def find_event_device():
    """按名字查找 input 设备，返回 /dev/input/eventN"""
    for name_path in glob.glob("/sys/class/input/input*/name"):
        try:
            if open(name_path).read().strip() != DEVICE_NAME:
                continue
        except Exception:
            continue
        base = os.path.dirname(name_path)
        for ev in glob.glob(os.path.join(base, "event*")):
            dev = "/dev/input/" + os.path.basename(ev)
            if os.path.exists(dev):
                return dev
    return None


# Linux key codes (input-event-codes.h)
KEY_KBDILLUMTOGGLE = 228
KEY_KBDILLUMDOWN = 229
KEY_KBDILLUMUP = 230

EV_KEY = 1
EVENT_FMT = "llHHi"          # 64-bit: timeval=2*long, type, code, value
EVENT_SIZE = struct.calcsize(EVENT_FMT)


def main():
    if os.geteuid() != 0:
        log("需要 root 运行")
        sys.exit(1)
    if not os.path.exists(ACPI_CALL):
        log("错误: /proc/acpi/call 不存在（acpi_call 模块未加载）")
        sys.exit(1)

    level = load_level()
    if level in (LEVEL_MIN, LEVEL_MAX):
        level = 3
    was_on = True
    log("clevo-kbd-daemon 启动，当前记忆亮度 %d" % level)

    # 关键：先打开热键上报开关（易失，重启后必须重开）
    enable_hotkeys()
    set_backlight(level)
    save_level(level)

    running = {"v": True}

    def stop(signum, frame):
        running["v"] = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    # 等待设备出现（模块可能稍后才加载）
    dev = None
    for _ in range(60):
        dev = find_event_device()
        if dev:
            break
        time.sleep(1)
    if not dev:
        log("未找到输入设备 '%s'，退出" % DEVICE_NAME)
        sys.exit(1)
    log("监听设备: %s" % dev)

    # 后台线程：每 60 秒重新确认 HKDR（休眠恢复后自愈）
    import threading

    def hkdr_watchdog():
        while running["v"]:
            time.sleep(60)
            if running["v"]:
                enable_hotkeys()

    threading.Thread(target=hkdr_watchdog, daemon=True).start()

    fd = os.open(dev, os.O_RDONLY)
    try:
        while running["v"]:
            try:
                data = os.read(fd, EVENT_SIZE)
            except InterruptedError:
                continue
            except OSError as e:
                log("读取设备失败: %s，尝试重连" % e)
                time.sleep(2)
                newdev = find_event_device()
                if newdev and newdev != dev:
                    os.close(fd)
                    fd = os.open(newdev, os.O_RDONLY)
                    dev = newdev
                    log("重连到 %s" % dev)
                continue

            if len(data) < EVENT_SIZE:
                continue
            _sec, _usec, etype, code, value = struct.unpack(EVENT_FMT, data)
            if etype != EV_KEY or value != 1:
                continue

            if code == KEY_KBDILLUMUP:
                was_on = True
                if level <= LEVEL_MIN:
                    log("按键: 亮度+ (已是最亮 level 0)")
                    continue
                level -= 1
                log("按键: 亮度+ -> level %d" % level)
                if set_backlight(level):
                    save_level(level)

            elif code == KEY_KBDILLUMDOWN:
                was_on = True
                if level >= LEVEL_MAX:
                    log("按键: 亮度- (已是最暗 level 9)")
                    continue
                level += 1
                log("按键: 亮度- -> level %d" % level)
                if set_backlight(level):
                    save_level(level)

            elif code == KEY_KBDILLUMTOGGLE:
                if was_on:
                    log("按键: 开关 -> 关灯")
                    if set_backlight(LEVEL_OFF):
                        was_on = False
                else:
                    log("按键: 开关 -> 开灯 level %d" % level)
                    if set_backlight(level):
                        was_on = True
    finally:
        os.close(fd)
        log("clevo-kbd-daemon 已停止")


if __name__ == "__main__":
    main()
