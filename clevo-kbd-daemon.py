#!/usr/bin/env python3
"""
clevo-kbd-daemon - Clevo/神舟 键盘背光守护进程

职责:
  1. 监听 Fn 热键（内核驱动翻译成 Linux 按键），控制键盘背光
  2. 提供 Unix socket 控制接口（GUI / 命令行免 root 使用）
  3. 省电模式：空闲指定时间后逐渐变暗，有输入再亮起

亮度约定（UI 层）: 0 = 最暗, 9 = 最亮
硬件映射: hw_level = 9 - ui_level  (硬件 0=最亮, 9=最暗)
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
import select

ACPI_CALL = "/proc/acpi/call"
STATE_FILE = "/var/lib/clevo-kbd/level"
IDLE_FILE = "/var/lib/clevo-kbd/idle_dim"
CONFIG_FILE = "/etc/clevo-kbd/mapping.json"
SOCK_PATH = "/run/clevo-kbd/control.sock"
DEVICE_NAME = "Clevo/Hasee Fn Hotkeys"

UI_MIN, UI_MAX = 0, 9          # 0 最暗, 9 最亮
HW_OFF = 10                    # 硬件关闭值

DEBOUNCE_MS = 40
ACCEL_WINDOW_MS = 1200
ACCEL_MAX_STEP = 9

IDLE_TIMEOUT_S = 5.0           # 空闲多久开始变暗
FADE_INTERVAL_S = 0.12         # 渐暗每步间隔
FADE_FLOOR = 0                 # 渐暗最低到 0

DEFAULT_MAP = {
    230: "dim",       # Fn + "-"  变暗
    228: "brighten",  # Fn + "+"  变亮
    149: "toggle",    # Fn + "*"  开关
    229: "noop",      # Fn + "/"  未定义
}


def log(msg):
    print(msg, flush=True)


# ---------------- ACPI ----------------
def _write_call(cmd):
    with open(ACPI_CALL, "w") as f:
        f.write(cmd)
    with open(ACPI_CALL, "rb") as f:
        return f.read().split(b"\0")[0].decode(errors="ignore").strip()


def enable_hotkeys():
    try:
        ret = _write_call("\\_SB.WMI.SCMD 0x00 0x46 0x00")
        log("已打开 Fn 热键上报 (HKDR) ret=%s" % ret)
        return True
    except Exception as e:
        log("打开 HKDR 失败: %s" % e)
        return False


def hw_write(hw_level):
    """写硬件亮度: 0..9 或 10(关闭)"""
    hw_level = max(0, min(HW_OFF, hw_level))
    args = (0x0D << 28) | ((hw_level & 0x0F) << 12)
    try:
        ret = _write_call("\\_SB.WMI.SCMD 0x00 0x67 0x%08x" % args)
        log("hw=%d (args=0x%08x) ret=%s" % (hw_level, args, ret))
        return True
    except Exception as e:
        log("ACPI 写入失败: %s" % e)
        return False


def apply_ui_level(ui_level, on=True):
    """UI 亮度 -> 硬件"""
    if not on:
        return hw_write(HW_OFF)
    hw = (UI_MAX - ui_level)
    return hw_write(hw)


# ---------------- 状态持久化 ----------------
def load_int(path, default):
    try:
        return int(open(path).read().strip())
    except Exception:
        return default


def save_int(path, value):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(str(value))
    except Exception as e:
        log("保存 %s 失败: %s" % (path, e))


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
    except FileNotFoundError:
        pass
    except Exception as e:
        log("映射配置读取失败(%s)，使用默认" % e)
    return m


# ---------------- 输入设备 ----------------
EV_KEY = 1
EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)

ACTIVITY_HINTS = ("keyboard", "Touchpad", "Mouse", "ELAN", "uu-remote")


def list_event_devices():
    out = []
    for ev in sorted(glob.glob("/sys/class/input/event*")):
        try:
            name = open(os.path.join(ev, "device", "name")).read().strip()
        except Exception:
            continue
        out.append((os.path.basename(ev), name))
    return out


def find_clevo_device():
    for evname, name in list_event_devices():
        if name == DEVICE_NAME:
            dev = "/dev/input/" + evname
            if os.path.exists(dev):
                return dev
    return None


def find_activity_devices():
    devs = []
    for evname, name in list_event_devices():
        if name == DEVICE_NAME:
            continue
        if any(h.lower() in name.lower() for h in ACTIVITY_HINTS):
            dev = "/dev/input/" + evname
            if os.path.exists(dev):
                devs.append(dev)
    return devs


# ---------------- 主逻辑 ----------------
class Daemon:
    def __init__(self):
        self.ui_level = load_int(STATE_FILE, 5)
        if not (UI_MIN <= self.ui_level <= UI_MAX):
            self.ui_level = 5
        self.on = True
        self.idle_dim = bool(load_int(IDLE_FILE, 0))
        self.keymap = load_map()
        self.saved_level = self.ui_level
        self.last_activity = time.time()
        self.fading = False
        self.dimmed = False
        self.last_code = -1
        self.last_ts = 0.0
        self.last_action = None
        self.last_action_ts = 0.0
        self.accel = 0
        self.running = True

    # ---- 动作 ----
    def set_level(self, lv, save=True):
        self.dimmed = False
        lv = max(UI_MIN, min(UI_MAX, int(lv)))
        if apply_ui_level(lv, True):
            self.ui_level = lv
            self.on = True
            if save:
                save_int(STATE_FILE, lv)
        return {"ok": True, "level": self.ui_level, "on": self.on,
                "idle_dim": self.idle_dim}

    def brighten(self, step=1):
        return self.set_level(self.ui_level + step)

    def dim(self, step=1):
        return self.set_level(self.ui_level - step)

    def toggle(self):
        if self.on:
            apply_ui_level(self.ui_level, False)
            self.on = False
        else:
            apply_ui_level(self.ui_level, True)
            self.on = True
        return {"ok": True, "level": self.ui_level, "on": self.on,
                "idle_dim": self.idle_dim}

    def turn_on(self):
        apply_ui_level(self.ui_level, True)
        self.on = True
        return self.status()

    def turn_off(self):
        apply_ui_level(self.ui_level, False)
        self.on = False
        return self.status()

    def set_idle_dim(self, enabled):
        self.idle_dim = bool(enabled)
        save_int(IDLE_FILE, 1 if self.idle_dim else 0)
        log("省电模式: %s" % ("开启" if self.idle_dim else "关闭"))
        return self.status()

    def status(self):
        return {"ok": True, "level": self.ui_level, "on": self.on,
                "idle_dim": self.idle_dim}

    def activity(self):
        self.last_activity = time.time()
        if self.fading or self.dimmed:
            # 唤醒：立即恢复到原亮度
            self.fading = False
            self.dimmed = False
            self.ui_level = self.saved_level
            apply_ui_level(self.ui_level, True)
            self.on = True
            log("检测到输入，恢复到 level %d" % self.ui_level)

    # ---- 空闲渐暗 ----
    def tick_idle(self):
        if not self.idle_dim or not self.on:
            return
        idle = time.time() - self.last_activity
        if idle < IDLE_TIMEOUT_S:
            return
        if not self.fading:
            self.fading = True
            self.dimmed = True
            self.saved_level = self.ui_level if self.ui_level > 0 else self.saved_level
            log("空闲 %.1fs，开始渐暗（记忆 level %d）" % (idle, self.saved_level))
        if self.ui_level > FADE_FLOOR:
            self.ui_level -= 1
            apply_ui_level(self.ui_level, True)
        else:
            apply_ui_level(self.ui_level, False)
            self.on = False
            self.fading = False
            self.dimmed = True
            log("已渐暗至关闭（按任意键恢复）")

    # ---- 按键处理 ----
    def handle_action(self, action):
        if action == "noop":
            return
        now = time.time()
        if action in ("brighten", "dim"):
            if action == self.last_action and (now - self.last_action_ts) * 1000 < ACCEL_WINDOW_MS:
                self.accel += 1
            else:
                self.accel = 0
            self.last_action, self.last_action_ts = action, now
            step = min(1 + self.accel * 2, ACCEL_MAX_STEP)
            if action == "brighten":
                log("Fn+ 变亮 step=%d -> %d" % (step, min(UI_MAX, self.ui_level + step)))
                self.brighten(step)
            else:
                log("Fn- 变暗 step=%d -> %d" % (step, max(UI_MIN, self.ui_level - step)))
                self.dim(step)
        elif action == "toggle":
            log("Fn* 开关")
            self.toggle()
        elif action == "on":
            self.turn_on()
        elif action == "off":
            self.turn_off()
        elif action == "idle_on":
            self.set_idle_dim(True)
        elif action == "idle_off":
            self.set_idle_dim(False)

    # ---- socket ----
    def handle_client(self, conn):
        try:
            data = conn.recv(4096).decode(errors="ignore").strip()
            req = json.loads(data) if data else {}
            act = req.get("action", "")
            if act == "set_level":
                resp = self.set_level(int(req.get("level", self.ui_level)))
            elif act == "brighten":
                resp = self.brighten()
            elif act == "dim":
                resp = self.dim()
            elif act == "toggle":
                resp = self.toggle()
            elif act == "on":
                resp = self.turn_on()
            elif act == "off":
                resp = self.turn_off()
            elif act == "idle_dim":
                resp = self.set_idle_dim(bool(req.get("enabled", False)))
            elif act == "status":
                resp = self.status()
            else:
                resp = {"ok": False, "error": "未知动作: %s" % act}
            conn.sendall((json.dumps(resp) + "\n").encode())
        except Exception as e:
            try:
                conn.sendall((json.dumps({"ok": False, "error": str(e)}) + "\n").encode())
            except Exception:
                pass
        finally:
            conn.close()

    def socket_server(self):
        os.makedirs(os.path.dirname(SOCK_PATH), exist_ok=True)
        if os.path.exists(SOCK_PATH):
            os.unlink(SOCK_PATH)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK_PATH)
        os.chmod(SOCK_PATH, 0o666)
        srv.listen(8)
        srv.settimeout(0.5)
        log("控制接口: %s" % SOCK_PATH)
        while self.running:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self.handle_client, args=(conn,), daemon=True).start()
        srv.close()
        try:
            os.unlink(SOCK_PATH)
        except Exception:
            pass

    # ---- 主循环 ----
    def run(self):
        if os.geteuid() != 0:
            log("需要 root 运行")
            sys.exit(1)
        if not os.path.exists(ACPI_CALL):
            log("错误: /proc/acpi/call 不存在")
            sys.exit(1)

        log("启动: level=%d on=%s idle_dim=%s map=%s"
            % (self.ui_level, self.on, self.idle_dim, self.keymap))

        enable_hotkeys()
        apply_ui_level(self.ui_level, True)

        dev = None
        for _ in range(60):
            dev = find_clevo_device()
            if dev:
                break
            time.sleep(1)
        if not dev:
            log("未找到 Clevo 热键设备，退出")
            sys.exit(1)

        threading.Thread(target=self.socket_server, daemon=True).start()

        def watchdog():
            while self.running:
                time.sleep(60)
                if self.running:
                    enable_hotkeys()

        threading.Thread(target=watchdog, daemon=True).start()

        fds = {}
        try:
            fds[os.open(dev, os.O_RDONLY | os.O_NONBLOCK)] = "clevo"
        except Exception as e:
            log("打开 %s 失败: %s" % (dev, e))
            sys.exit(1)
        log("监听热键: %s" % dev)

        for d in find_activity_devices():
            try:
                fds[os.open(d, os.O_RDONLY | os.O_NONBLOCK)] = "activity"
            except Exception:
                pass
        log("监听活动设备: %d 个" % sum(1 for v in fds.values() if v == "activity"))

        def stop(signum, frame):
            self.running = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        while self.running:
            try:
                ready, _, _ = select.select(list(fds.keys()), [], [], 0.2)
            except InterruptedError:
                continue
            except OSError:
                break

            for fd in ready:
                kind = fds[fd]
                try:
                    data = os.read(fd, EVENT_SIZE * 16)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    continue
                if not data:
                    continue
                for off in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                    _s, _u, etype, code, value = struct.unpack_from(EVENT_FMT, data, off)

                    if kind == "activity":
                        # EV_KEY(1)/EV_REL(2)/EV_ABS(3) 且 value 非零都算活动
                        if etype in (1, 2, 3) and value != 0:
                            self.activity()
                        continue

                    # Clevo 热键: 只处理按下
                    if etype != EV_KEY or value != 1:
                        continue
                    now = time.time()
                    if code == self.last_code and (now - self.last_ts) * 1000 < DEBOUNCE_MS:
                        continue
                    self.last_code, self.last_ts = code, now
                    self.activity()
                    action = self.keymap.get(code)
                    if action is None:
                        log("按键码 %d 未配置" % code)
                        continue
                    self.handle_action(action)

            self.tick_idle()

        for fd in fds:
            try:
                os.close(fd)
            except Exception:
                pass
        log("守护进程退出")


if __name__ == "__main__":
    Daemon().run()
