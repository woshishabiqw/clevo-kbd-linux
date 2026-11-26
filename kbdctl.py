#!/usr/bin/env python3
"""
kbdctl - Clevo 键盘背光命令行工具（免 root，通过守护进程 socket）

亮度约定: 0 = 最暗, 9 = 最亮

用法:
  kbdctl status
  kbdctl on | off
  kbdctl level <0-9>
  kbdctl up | down
  kbdctl idle on | off          # 省电模式（空闲渐暗）
  kbdctl timeout <秒>           # 设置空闲超时（默认 8 秒）
  kbdctl reset                  # 恢复默认设置
  kbdctl color <R> <G> <B> [区]  # 颜色: 1=全部 2=左 3=中 4=右 8=灯条
"""
import sys
import json
import socket

SOCK = "/run/clevo-kbd/control.sock"


def call(req):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3)
        s.connect(SOCK)
        s.sendall(json.dumps(req).encode())
        data = s.recv(2048).decode(errors="ignore").strip()
        s.close()
        return json.loads(data)
    except Exception as e:
        print("无法连接守护进程 (clevo-kbd-daemon): %s" % e)
        sys.exit(1)


def show(st):
    if not st.get("ok"):
        print("失败:", st.get("error", "未知错误"))
        return
    on = "开" if st.get("on") else "关"
    idle = "开" if st.get("idle_dim") else "关"
    print("状态: %s | 亮度 %s/9 | 省电模式 %s" % (on, st.get("level"), idle))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]

    if cmd == "status":
        show(call({"action": "status"}))
    elif cmd == "on":
        show(call({"action": "on"}))
    elif cmd == "off":
        show(call({"action": "off"}))
    elif cmd == "level":
        if len(sys.argv) < 3:
            print("用法: kbdctl level <0-9>")
            return
        show(call({"action": "set_level", "level": int(sys.argv[2])}))
    elif cmd == "up":
        show(call({"action": "brighten"}))
    elif cmd == "down":
        show(call({"action": "dim"}))
    elif cmd == "toggle":
        show(call({"action": "toggle"}))
    elif cmd == "color":
        if len(sys.argv) < 5:
            print("用法: kbdctl color <R> <G> <B>   (0-255)")
            return
        zone = int(sys.argv[5]) if len(sys.argv) > 5 else 1
        show(call({"action": "set_color", "r": int(sys.argv[2]),
                   "g": int(sys.argv[3]), "b": int(sys.argv[4]), "zone": zone}))
    elif cmd == "rawcolor":
        if len(sys.argv) < 5:
            print("用法: kbdctl rawcolor <a> <b> <c>")
            return
        show(call({"action": "raw_color", "a": int(sys.argv[2]),
                   "b": int(sys.argv[3]), "c": int(sys.argv[4])}))
    elif cmd == "timeout":
        if len(sys.argv) < 3:
            print("用法: kbdctl timeout <秒>")
            return
        show(call({"action": "set_config", "key": "idle_timeout_s", "value": int(sys.argv[2])}))
    elif cmd == "reset":
        show(call({"action": "reset_config"}))
    elif cmd == "idle":
        if len(sys.argv) < 3 or sys.argv[2] not in ("on", "off"):
            print("用法: kbdctl idle on|off")
            return
        show(call({"action": "idle_dim", "enabled": sys.argv[2] == "on"}))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
