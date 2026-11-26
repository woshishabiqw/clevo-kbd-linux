#!/bin/bash
# 安装后验证脚本
echo "===== 1. 服务状态 ====="
systemctl is-active clevo-kbd.service 2>/dev/null && echo "  clevo-kbd: 运行中" || echo "  clevo-kbd: 未运行"
systemctl is-active clevo-kbd-daemon.service 2>/dev/null && echo "  daemon: 运行中" || echo "  daemon: 未运行"
echo
echo "===== 2. 模块 ====="
lsmod | grep -E 'clevo_wmi_keys|acpi_call' || echo "  模块未加载"
echo
echo "===== 3. 输入设备 ====="
grep -A2 'Clevo/Hasee Fn' /proc/bus/input/devices 2>/dev/null || echo "  设备不存在"
echo
echo "===== 4. 守护进程日志（最近） ====="
journalctl -u clevo-kbd-daemon -n 15 --no-pager 2>/dev/null | tail -15
echo
echo "===== 5. 现在按 Fn 亮度键，看上面日志/实时 ====="
echo "  实时: journalctl -u clevo-kbd-daemon -f"
