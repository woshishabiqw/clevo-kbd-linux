#!/usr/bin/env python3
"""
clevo-kbd-daemon - Clevo/神舟 键盘背光守护进程 (v5)

功能:
  1. Fn 热键控制键盘背光
  2. Unix socket 免 root 控制接口
  3. 省电模式: 空闲 N 秒渐暗，有输入渐亮
  4. 配置持久化到 SQLite (/var/lib/clevo-kbd/config.db)

亮度约定: 0 = 最暗, 9 = 最亮
硬件映射: hw = 9 - ui
"""
import os
import sys
import json
import struct
import glob
import time
import signal
import socket
import sqlite3
import threading
import select

ACPI_CALL = "/proc/acpi/call"
CONFIG_DB = "/var/lib/clevo-kbd/config.db"
MAPPING_FILE = "/etc/clevo-kbd/mapping.json"
SOCK_PATH = "/run/clevo-kbd/control.sock"
DEVICE_NAME = "Clevo/Hasee Fn Hotkeys"

UI_MIN, UI_MAX = 0, 9
HW_OFF = 10

DEBOUNCE_MS = 40
ACCEL_WINDOW_MS = 1200
ACCEL_MAX_STEP = 9

# 默认配置
DEFAULTS = {
    "level": "5",
    "idle_dim": "1",
    "idle_timeout_s": "20",
    "fade_ms": "100",
}

DEFAULT_MAP = {
    230: "dim",
    228: "brighten",
    149: "toggle",
    229: "noop",
}


def log(msg):
    print(msg, flush=True)


# ---------------- SQLite 配置 ----------------
class Config:
    def __init__(self, path=CONFIG_DB):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.conn.commit()
        for k, v in DEFAULTS.items():
            self.conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v)
            )
        self.conn.commit()

        # 兼容旧默认值: 曾经默认 8 秒 -> 新默认 20 秒
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key='idle_timeout_s'"
        ).fetchone()
        if row and row[0] == "8":
            self.conn.execute(
                "UPDATE settings SET value=? WHERE key='idle_timeout_s'", ("20",)
            )
            self.conn.commit()

    def get(self, key, cast=str):
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        raw = row[0] if row else DEFAULTS.get(key)
        try:
            return cast(raw)
        except Exception:
            return cast(DEFAULTS.get(key))

    def set(self, key, value):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    def reset(self):
        with self.lock:
            for k, v in DEFAULTS.items():
                self.conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, v),
                )
            self.conn.commit()
        log("配置已恢复默认")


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


def hw_write(hw_level, quiet=False):
    hw_level = max(0, min(HW_OFF, hw_level))
    args = (0x0D << 28) | ((hw_level & 0x0F) << 12)
    try:
        ret = _write_call("\\_SB.WMI.SCMD 0x00 0x67 0x%08x" % args)
        if not quiet:
            log("hw=%d ret=%s" % (hw_level, ret))
        return True
    except Exception as e:
        log("ACPI 写入失败: %s" % e)
        return False


def apply_ui_level(ui_level, on=True, quiet=False):
    if not on:
        return hw_write(HW_OFF, quiet)
    return hw_write(UI_MAX - ui_level, quiet)


def detect_rgb():
    """检测是否存在 ITE RGB 控制器 (VID 048D, PID 8297)"""
    try:
        for m in glob.glob("/sys/bus/hid/devices/*/modalias"):
            try:
                txt = open(m).read()
            except Exception:
                continue
            if "v0000048D" in txt.upper() or "048d" in txt.lower():
                return True
    except Exception:
        pass
    return False


def load_map():
    m = dict(DEFAULT_MAP)
    try:
        with open(MAPPING_FILE) as f:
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


# ---------------- 守护进程 ----------------
class Daemon:
    def __init__(self):
        self.cfg = Config()
        self.ui_level = self.cfg.get("level", int)
        if not (UI_MIN <= self.ui_level <= UI_MAX):
            self.ui_level = 5
        self.idle_dim = bool(self.cfg.get("idle_dim", int))
        self.idle_timeout = max(1, self.cfg.get("idle_timeout_s", int))
        self.fade_ms = max(20, self.cfg.get("fade_ms", int))

        self.keymap = load_map()
        # 颜色走 ACPI SCMD(0x67) 区域色协议（逆向自官方面板），不依赖 USB HID
        self.rgb = True
        self.on = True
        self.saved_level = max(1, self.ui_level)
        self.last_activity = time.time()
        self.fading = False
        self.dimmed = False
        self.waking = False
        self.next_step = 0.0

        self.last_code = -1
        self.last_ts = 0.0
        self.last_action = None
        self.last_action_ts = 0.0
        self.accel = 0
        self.running = True

    # ---- 状态 ----
    def status(self):
        return {
            "ok": True,
            "level": self.ui_level,
            "on": self.on,
            "idle_dim": self.idle_dim,
            "idle_timeout_s": self.idle_timeout,
            "fade_ms": self.fade_ms,
            "rgb": self.rgb,
        }

    def _persist_level(self):
        self.cfg.set("level", self.ui_level)

    # ---- 动作 ----
    def set_level(self, lv, save=True):
        self.fading = False
        self.dimmed = False
        self.waking = False
        lv = max(UI_MIN, min(UI_MAX, int(lv)))
        if apply_ui_level(lv, True):
            self.ui_level = lv
            self.on = True
            self.saved_level = max(1, lv)
            if save:
                self._persist_level()
        return self.status()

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
        return self.status()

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
        self.cfg.set("idle_dim", 1 if self.idle_dim else 0)
        log("省电模式: %s" % ("开启" if self.idle_dim else "关闭"))
        return self.status()

    def set_color(self, r, g, b, zone=1):
        """设置键盘颜色 (逆向自 Control Center LedKeyboardSetting.exe)

        协议: SCMD(0x67, ARGS)
          ARGS = (zone_code << 24) | (R*200/255 << 16) | (G << 8) | B
          zone_code: 0xF0=全部 0xF1=左 0xF2=中 0xF3=右 0xF6=Logo/灯条

        说明: R 通道固件上限 200 (0xC8)，需按 200/255 缩放；
              EXE 里对 R=0,G=255,B=127 有特殊值 0x460000 例外，此处忽略。
        """
        r = max(0, min(255, int(r)))
        g = max(0, min(255, int(g)))
        b = max(0, min(255, int(b)))
        zone_codes = {1: 0xF0, 2: 0xF1, 3: 0xF2, 4: 0xF3, 8: 0xF6}
        zc = zone_codes.get(int(zone), 0xF0)

        # 实测标定结果（2026-11-26）: 固件通道顺序为 B, R, G
        #   bits16-23 = Blue, bits8-15 = Red, bits0-7 = Green
        args = (zc << 24) | (b << 16) | (r << 8) | g
        try:
            ret = _write_call("\\_SB.WMI.SCMD 0x00 0x67 0x%08x" % args)
            log("color zone=0x%02x RGB(%d,%d,%d) args=0x%08x ret=%s"
                % (zc, r, g, b, args, ret))
        except Exception as e:
            log("颜色写入失败: %s" % e)
            return {"ok": False, "error": str(e)}
        return self.status()

    def set_color_raw(self, a, b, c, zone=0xF0):
        """原始注入: ARGS = (zone<<24) | (a<<16) | (b<<8) | c，不做缩放/交换。用于标定。"""
        args = ((zone & 0xFF) << 24) | ((a & 0xFF) << 16) | ((b & 0xFF) << 8) | (c & 0xFF)
        try:
            ret = _write_call("\\_SB.WMI.SCMD 0x00 0x67 0x%08x" % args)
            log("raw_color a=%d b=%d c=%d args=0x%08x ret=%s" % (a, b, c, args, ret))
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return self.status()

    def set_config(self, key, value):
        if key == "idle_timeout_s":
            self.idle_timeout = max(1, min(600, int(value)))
            self.cfg.set(key, self.idle_timeout)
        elif key == "fade_ms":
            self.fade_ms = max(20, min(2000, int(value)))
            self.cfg.set(key, self.fade_ms)
        elif key == "idle_dim":
            self.idle_dim = bool(int(value))
            self.cfg.set(key, 1 if self.idle_dim else 0)
        else:
            return {"ok": False, "error": "未知配置项: %s" % key}
        log("配置更新: %s = %s" % (key, value))
        return self.status()

    def reset_config(self):
        self.cfg.reset()
        self.idle_timeout = self.cfg.get("idle_timeout_s", int)
        self.fade_ms = self.cfg.get("fade_ms", int)
        self.idle_dim = bool(self.cfg.get("idle_dim", int))
        lv = self.cfg.get("level", int)
        self.ui_level = lv if UI_MIN <= lv <= UI_MAX else 5
        apply_ui_level(self.ui_level, True)
        self.on = True
        return self.status()

    # ---- 活动 / 渐亮 ----
    def activity(self):
        self.last_activity = time.time()
        if self.fading or self.dimmed:
            self.fading = False
            self.dimmed = False
            self.waking = True
            self.next_step = 0.0
            log("检测到输入，开始渐亮 -> level %d" % self.saved_level)
        elif self.waking:
            pass

    # ---- 定时: 渐暗 / 渐亮 ----
    def tick(self):
        now = time.time()

        # 渐亮（灭 -> 亮）
        if self.waking:
            if now < self.next_step:
                return
            self.next_step = now + self.fade_ms / 1000.0
            if self.ui_level < self.saved_level:
                self.ui_level += 1
            apply_ui_level(self.ui_level, True, quiet=True)
            if self.ui_level >= self.saved_level:
                self.waking = False
                self.on = True
                self.ui_level = self.saved_level
                log("渐亮完成 -> level %d" % self.ui_level)
            return

        # 渐暗（亮 -> 灭）
        if not self.idle_dim or not self.on:
            return
        idle = now - self.last_activity
        if idle < self.idle_timeout:
            return
        if not self.fading:
            self.fading = True
            self.dimmed = True
            self.saved_level = max(self.ui_level, 1)
            self.next_step = now
            log("空闲 %.1fs，开始渐暗（记忆 level %d）" % (idle, self.saved_level))
        if now < self.next_step:
            return
        self.next_step = now + self.fade_ms / 1000.0
        if self.ui_level > 0:
            self.ui_level -= 1
            apply_ui_level(self.ui_level, True, quiet=True)
        else:
            apply_ui_level(0, False, quiet=True)
            self.on = False
            self.fading = False
            self.dimmed = True
            log("已熄灭（有输入将渐亮恢复）")

    # ---- 按键 ----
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
                log("Fn+ 变亮 step=%d" % step)
                self.brighten(step)
            else:
                log("Fn- 变暗 step=%d" % step)
                self.dim(step)
        elif action == "toggle":
            log("Fn* 开关")
            self.toggle()
        elif action == "on":
            self.turn_on()
        elif action == "off":
            self.turn_off()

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
            elif act == "set_color":
                resp = self.set_color(req.get("r", 255), req.get("g", 255), req.get("b", 255), req.get("zone", 1))
            elif act == "raw_color":
                resp = self.set_color_raw(req.get("a", 0), req.get("b", 0), req.get("c", 0))
            elif act == "set_config":
                resp = self.set_config(str(req.get("key", "")), req.get("value", 0))
            elif act == "reset_config":
                resp = self.reset_config()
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
        srv.settimeout(0.3)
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

        log("启动: level=%d idle_dim=%s timeout=%ss fade=%sms"
            % (self.ui_level, self.idle_dim, self.idle_timeout, self.fade_ms))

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

        # fds: fd -> (path, kind)，kind ∈ {"clevo", "activity"}
        fds = {}

        def open_dev(path, kind):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except Exception as e:
                log("打开 %s 失败: %s" % (path, e))
                return False
            fds[fd] = (path, kind)
            return True

        def close_fd(fd):
            fds.pop(fd, None)
            try:
                os.close(fd)
            except Exception:
                pass

        def rescan():
            """补扫新增/重新枚举的设备（已断开的 fd 在读循环中移除）"""
            clevo = find_clevo_device()
            if clevo and not any(k == "clevo" for _p, k in fds.values()):
                if open_dev(clevo, "clevo"):
                    log("监听热键: %s" % clevo)
            opened = {p for p, _k in fds.values()}
            for d in find_activity_devices():
                if d not in opened:
                    open_dev(d, "activity")

        if not open_dev(dev, "clevo"):
            sys.exit(1)
        log("监听热键: %s" % dev)
        rescan()
        log("监听活动设备: %d 个" % sum(1 for _p, k in fds.values() if k == "activity"))

        def stop(signum, frame):
            self.running = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        last_scan = time.time()
        while self.running:
            # 定期补扫，捡回被重新枚举的设备（模块重载 / USB 拔插等）
            now = time.time()
            if now - last_scan >= 3.0:
                last_scan = now
                rescan()

            try:
                ready, _, _ = select.select(list(fds.keys()), [], [], 0.05)
            except InterruptedError:
                continue
            except OSError:
                # 有坏 fd 时 select 会持续报错，清空后重扫
                for fd in list(fds):
                    close_fd(fd)
                last_scan = 0.0
                continue

            for fd in ready:
                info = fds.get(fd)
                if info is None:
                    continue
                path, kind = info
                try:
                    data = os.read(fd, EVENT_SIZE * 16)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError as e:
                    log("设备读取失败 %s：%s，移除并重扫" % (path, e))
                    close_fd(fd)
                    last_scan = 0.0
                    continue
                if not data:
                    # 关键修复: 设备断开(EOF)必须移除 fd，
                    # 否则 select 永远认为它可读 -> 主循环 100% 空转烧 CPU
                    log("设备已断开 %s，移除并重扫" % path)
                    close_fd(fd)
                    last_scan = 0.0
                    continue
                for off in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                    _s, _u, etype, code, value = struct.unpack_from(EVENT_FMT, data, off)
                    if kind == "activity":
                        if etype in (1, 2, 3) and value != 0:
                            self.activity()
                        continue
                    if etype != EV_KEY or value != 1:
                        continue
                    t = time.time()
                    if code == self.last_code and (t - self.last_ts) * 1000 < DEBOUNCE_MS:
                        continue
                    self.last_code, self.last_ts = code, t
                    self.activity()
                    action = self.keymap.get(code)
                    if action is None:
                        log("按键码 %d 未配置" % code)
                        continue
                    self.handle_action(action)

            self.tick()

        for fd in fds:
            try:
                os.close(fd)
            except Exception:
                pass
        log("守护进程退出")


if __name__ == "__main__":
    Daemon().run()
