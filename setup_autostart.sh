#!/bin/bash
# 一键安装：开机自动加载 Fn 热键驱动 + 恢复键盘灯亮度
# 用法: sudo bash setup_autostart.sh
set -e
if [ "$(id -u)" -ne 0 ]; then echo "请 sudo 运行"; exit 1; fi

DIR="$(cd "$(dirname "$0")" && pwd)"
echo "============================================"
echo " 安装 Fn 热键 + 键盘背光 开机自启"
echo "============================================"

# 1. 安装 systemd 服务（用当前用户路径）
echo "[1/3] 安装 systemd 服务..."
SED_DIR=$(printf '%s' "$DIR" | sed 's/[&/\]/\\&/g')
sed "s|/home/daikali407/文档/deepseek-harness/default-workspace/fn-key-fix|$DIR|g" \
    "$DIR/clevo-hotkeys.service" > /etc/systemd/system/clevo-hotkeys.service
systemctl daemon-reload
systemctl enable clevo-hotkeys.service
echo "  ✓ 服务已安装并启用"

# 2. 创建方便的命令行入口
echo "[2/3] 创建 kbdctl 命令..."
cat > /usr/local/bin/kbdctl <<EOF
#!/bin/bash
exec python3 "$DIR/kbdctl.py" "\$@"
EOF
chmod +x /usr/local/bin/kbdctl
echo "  ✓ 已创建 /usr/local/bin/kbdctl"
echo "    用法: sudo kbdctl on|off|level 3|up|down|status"

# 3. 立即启动
echo "[3/3] 立即启动服务..."
systemctl start clevo-hotkeys.service

echo
echo "============================================"
echo " 安装完成！"
echo "============================================"
echo
echo "键盘灯控制:"
echo "  sudo kbdctl on          # 开灯"
echo "  sudo kbdctl off         # 关灯"
echo "  sudo kbdctl level 3     # 设亮度 0-9"
echo "  sudo kbdctl up / down   # 调亮/调暗"
echo
echo "Fn 热键已映射为键盘灯键，开机自动生效。"
echo "查看服务状态: systemctl status clevo-hotkeys"
