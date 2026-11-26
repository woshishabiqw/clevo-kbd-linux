#!/bin/bash
# 轻量面板（zenity 版）——备用方案，必定能在 GNOME 显示
SOCK=/run/clevo-kbd/control.sock

ask() {
    echo "$1" | python3 -c '
import socket,sys,json
cmd=sys.stdin.read().strip()
try:
    s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM); s.settimeout(3)
    s.connect("/run/clevo-kbd/control.sock"); s.sendall(cmd.encode())
    print(s.recv(512).decode().strip()); s.close()
except Exception as e:
    print("ERR", e)
'
}

status=$(ask '{"action":"status"}')
cur=$(echo "$status" | sed -n 's/.*"level": *\([0-9-]*\).*/\1/p')
[ -z "$cur" ] && cur=3

while true; do
    val=$(zenity --scale --title="键盘背光控制" \
        --text="拖动调整亮度（左=最亮，右=最暗）" \
        --min-value=0 --max-value=9 --value="$cur" --step=1 \
        --ok-label="应用" --cancel-label="关闭" 2>/dev/null)
    [ -z "$val" ] && break
    ask "{\"action\":\"set_level\",\"level\":$val}" >/dev/null
    cur=$val
done
