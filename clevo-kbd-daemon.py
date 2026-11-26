#!/usr/bin/env python3
"""
clevo-kbd-daemon - 监听 Fn 热键输入设备，通过 /proc/acpi/call 控制键盘背光

架构:
  Fn 键 → clevo_wmi_keys.ko（翻译成 Linux 按键）→ 本守护进程 → /proc/acpi/call → EC

为什么由用户态守护进程写 ACPI：
  本机型内核态 acpi_evaluate_object 调用 SCMD(0x67) 不生效，
  用户态写 /proc/acpi/call 有效（已实测）。

配置文件 /etc/clevo-kbd/mapping.json（可选）:
  {
    "230": "brighten",   # KEY_KBDILLUMUP
    "229": "dim",        # KEY_KBDILLUMDOWN
    "228": "toggle",     # KEY_KBDILLUMTOGGLE
    "149": "toggle"      # KEY_PROG2 (0x9F)
  }
  可用动作: brighten / dim / toggle / on / off / noop
"""
import os
import sys
import json
import struct
import glob
import time
import signal
import socket
import threading

ACPI_CALL = "/proc/acpi/call"
STATE_FILE = "/var/lib/clevo-kbd/level"
CONFIG_FILE = "/etc/clevo-kbd/mapping.json"
DEVICE_NAME = "Clevo/Hasee Fn Hotkeys"

LEVEL_MIN, LEVEL_MAX, LEVEL_OFF = 0, 9, 10

# 默认映射（Linux keycode -> 动作）
# 按本机实体键校准（2026-11-26 实测）:
#   Fn + "-"  -> 驱动码 0x81 -> KEY_KBDILLUMUP(230)   -> 逐渐变暗
#   Fn + "+"  -> 驱动码 0x82 -> KEY_KBDILLUMTOGGLE(228) -> 逐渐变亮
#   Fn + "*"  -> 驱动码 0x9F -> KEY_PROG2(149)        -> 开关
#   Fn + "/"  -> 驱动码 0x83 -> KEY_KBDILLUMDOWN(229) -> 未定(默认 noop)
DEFAULT_MAP = {
    230: "dim",        # Fn + "-"  逐渐变暗
    228: "brighten",   # Fn + "+"  逐渐变亮
    149: "toggle",     # Fn + "*"  开关
    229: "noop",       # Fn + "/"  未定义
}

DEBOUNCE_MS = 40
# 连按加速: 同一方向 1.2 秒内连续触发时，每次多跳若干档
ACCEL_WINDOW_MS = 1200
ACCEL_MAX_STEP = 9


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
    """打开 HKDR 热键上报开关（易失，必须用户态写才生效）"""
    try:
        ret = _write_call("\\_SB.WMI.SCMD 0x00 0x46 0x00")
        log("已打开 Fn 热键上报 (HKDR) ret=%s" % ret)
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


def load_map():
    m = dict(DEFAULT_MAP)
    try:
        with open(CONFIG_FILE) as f:
            cfg = json.load(f)
        for k, v in cfg.items():
            try:
                m[int(k)] = str(v)
            except Exception:
                pass
        log("已加载映射配置: %s" % CONFIG_FILE)
    except FileNotFoundError:
        pass
    except Exception as e:
        log("读取映射配置失败(%s)，使用默认" % e)
    return m


# ---------- 设备 ----------
def find_event_device():
    for ev in glob.glob("/sys/class/input/event*"):
        try:
            name_path = os.path.join(ev, "device", "name")
            if open(name_path).read().strip() != DEVICE_NAME:
                continue
        except Exception:
            continue
        dev = "/dev/input/" + os.path.basename(ev)
        if os.path.exists(dev):
            return dev
    return None


EV_KEY = 1
EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)


def main():
    if os.geteuid() != 0:
        log("需要 root 运行")
        sys.exit(1)
    if not os.path.exists(ACPI_CALL):
        log("错误: /proc/acpi/call 不存在")
        sys.exit(1)

    level = load_level()
    if level in (LEVEL_MIN, LEVEL_MAX):
        level = 3
    was_on = True
    keymap = load_map()
    log("clevo-kbd-daemon 启动，记忆亮度 %d，映射 %s" % (level, keymap))

    enable_hotkeys()
    set_backlight(level)
    save_level(level)

    running = {"v": True}

    def stop(signum, frame):
        running["v"] = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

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

    import threading

    def hkdr_watchdog():
        while running["v"]:
            time.sleep(60)
            if running["v"]:
                enable_hotkeys()

    threading.Thread(target=hkdr_watchdog, daemon=True).start()

    # ---- 本地控制接口（供 GUI / 命令行使用，无需 root）----
    SOCK_PATH = "/run/clevo-kbd/control.sock"

    def handle_client(conn, level_ref):
        try:
            data = conn.recv(4096).decode(errors="ignore").strip()
            if not data:
                return
            req = json.loads(data)
            action = req.get("action", "")
            cur = level_ref[0]

            if action == "set_level":
                new = int(req.get("level", cur))
                new = max(LEVEL_MIN, min(LEVEL_MAX, new))
                if set_backlight(new):
                    level_ref[0] = new
                    save_level(new)
                resp = {"ok": True, "level": level_ref[0]}
            elif action == "brighten":
                if cur > LEVEL_MIN:
                    new = cur - 1
                    if set_backlight(new):
                        level_ref[0] = new
                        save_level(new)
                resp = {"ok": True, "level": level_ref[0]}
            elif action == "dim":
                if cur < LEVEL_MAX:
                    new = cur + 1
                    if set_backlight(new):
                        level_ref[0] = new
                        save_level(new)
                resp = {"ok": True, "level": level_ref[0]}
            elif action == "toggle":
                if level_ref[1]:
                    set_backlight(LEVEL_OFF)
                    level_ref[1] = False
                else:
                    set_backlight(level_ref[0])
                    level_ref[1] = True
                resp = {"ok": True, "level": level_ref[0], "on": level_ref[1]}
            elif action == "off":
                set_backlight(LEVEL_OFF)
                level_ref[1] = False
                resp = {"ok": True, "level": level_ref[0], "on": False}
            elif action == "on":
                set_backlight(level_ref[0])
                level_ref[1] = True
                resp = {"ok": True, "level": level_ref[0], "on": True}
            elif action == "status":
                resp = {"ok": True, "level": level_ref[0], "on": level_ref[1]}
            else:
                resp = {"ok": False, "error": "未知动作: %s" % action}
            conn.sendall((json.dumps(resp) + "\n").encode())
        except Exception as e:
            try:
                conn.sendall((json.dumps({"ok": False, "error": str(e)}) + "\n").encode())
            except Exception:
                pass
        finally:
            conn.close()

    state = [level, was_on]

    def socket_server():
        os.makedirs(os.path.dirname(SOCK_PATH), exist_ok=True)
        if os.path.exists(SOCK_PATH):
            os.unlink(SOCK_PATH)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK_PATH)
        os.chmod(SOCK_PATH, 0o666)
        srv.listen(8)
        log("控制接口: %s" % SOCK_PATH)
        while running["v"]:
            try:
                srv.settimeout(1.0)
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=handle_client, args=(conn, state), daemon=True).start()
        srv.close()
        try:
            os.unlink(SOCK_PATH)
        except Exception:
            pass

    threading.Thread(target=socket_server, daemon=True).start()

    fd = os.open(dev, os.O_RDONLY)
    last_code = -1
    last_ts = 0.0
    last_action = None
    last_action_ts = 0.0
    accel_burst = 0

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
            _s, _us, etype, code, value = struct.unpack(EVENT_FMT, data)
            if etype != EV_KEY or value != 1:
                continue

            now = time.time()
            if code == last_code and (now - last_ts) * 1000 < DEBOUNCE_MS:
                log("按键码 %d 重复触发，忽略" % code)
                continue
            last_code, last_ts = code, now

            action = keymap.get(code)
            if action is None:
                log("按键码 %d 未配置动作，忽略" % code)
                continue

            level = state[0]
            was_on = state[1]

            if action == "noop":
                log("按键码 %d -> noop" % code)

            elif action == "brighten":
                was_on = True
                now2 = time.time()
                if action == last_action and (now2 - last_action_ts) * 1000 < ACCEL_WINDOW_MS:
                    accel_burst += 1
                else:
                    accel_burst = 0
                last_action, last_action_ts = action, now2
                step = min(1 + accel_burst * 2, ACCEL_MAX_STEP)

                if level <= LEVEL_MIN:
                    log("动作 brighten：已是最亮 (level 0)")
                    continue
                level = max(LEVEL_MIN, level - step)
                log("动作 brighten -> level %d (step %d)" % (level, step))
                if set_backlight(level):
                    state[0] = level
                    save_level(level)

            elif action == "dim":
                was_on = True
                now2 = time.time()
                if action == last_action and (now2 - last_action_ts) * 1000 < ACCEL_WINDOW_MS:
                    accel_burst += 1
                else:
                    accel_burst = 0
                last_action, last_action_ts = action, now2
                step = min(1 + accel_burst * 2, ACCEL_MAX_STEP)

                if level >= LEVEL_MAX:
                    log("动作 dim：已是最暗 (level 9)")
                    continue
                level = min(LEVEL_MAX, level + step)
                log("动作 dim -> level %d (step %d)" % (level, step))
                if set_backlight(level):
                    state[0] = level
                    save_level(level)

            elif action == "toggle":
                if was_on:
                    log("动作 toggle -> 关灯")
                    if set_backlight(LEVEL_OFF):
                        state[1] = False
                else:
                    log("动作 toggle -> 开灯 level %d" % level)
                    if set_backlight(level):
                        state[1] = True

            elif action == "on":
                log("动作 on -> level %d" % level)
                if set_backlight(level):
                    state[1] = True

            elif action == "off":
                log("动作 off -> 关灯")
                if set_backlight(LEVEL_OFF):
                    state[1] = False

            else:
                log("未知动作 '%s'（按键码 %d）" % (action, code))
    finally:
        os.close(fd)
        log("clevo-kbd-daemon 已停止")


if __name__ == "__main__":
    main()
