#!/bin/bash
# 颜色通道标定：依次发送纯色，记录实际显示
# 用法: bash calibrate_colors.sh
call() {
  python3 - "$@" <<'PY'
import socket, json, sys
req = {"action": "raw_color", "a": int(sys.argv[1]), "b": int(sys.argv[2]), "c": int(sys.argv[3])}
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(3)
s.connect("/run/clevo-kbd/control.sock")
s.sendall(json.dumps(req).encode()); s.recv(512); s.close()
PY
}

echo "=================================================="
echo " 颜色通道标定（请盯着键盘灯看）"
echo "=================================================="
echo
i=1
for trio in "255 0 0" "0 255 0" "0 0 255" "255 255 0" "255 0 255" "0 255 255" "255 255 255"; do
  set -- $trio
  echo "第 $i 步: 发送 (a=$1, b=$2, c=$3)"
  call $1 $2 $3
  sleep 2
  i=$((i+1))
done
echo
echo "=================================================="
echo " 请按顺序告诉我你看到的颜色，例如："
echo " 1红 2绿 3蓝 4黄 5紫 6青 7白"
echo "=================================================="
