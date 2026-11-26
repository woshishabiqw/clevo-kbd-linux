#!/bin/bash
# 内核升级后重新编译 acpi_call 和 clevo_wmi_keys 模块
# 用法: sudo bash rebuild_modules.sh
set -e
if [ "$(id -u)" -ne 0 ]; then echo "请 sudo 运行"; exit 1; fi

DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$DIR/src"
echo "当前内核: $(uname -r)"

if [ ! -f "$SRC/acpi_call.c" ] || [ ! -f "$SRC/clevo_wmi_keys.c" ]; then
    echo "错误: 源码不完整: $SRC"
    exit 1
fi

cd "$SRC"
echo "重新编译模块..."
# 编译 acpi_call
sed -i 's/^obj-m.*/obj-m += acpi_call.o/' Makefile
make clean >/dev/null 2>&1 || true
make 2>&1 | tail -3
[ -f acpi_call.ko ] && cp acpi_call.ko "$DIR/" && echo "✓ acpi_call.ko 已更新"

# 编译 clevo_wmi_keys
sed -i 's/^obj-m.*/obj-m += clevo_wmi_keys.o/' Makefile
make clean >/dev/null 2>&1 || true
make 2>&1 | tail -3
[ -f clevo_wmi_keys.ko ] && cp clevo_wmi_keys.ko "$DIR/" && echo "✓ clevo_wmi_keys.ko 已更新"

sed -i 's/^obj-m.*/obj-m += acpi_call.o/' Makefile
echo
echo "完成！重启后生效，或手动:"
echo "  sudo rmmod clevo_wmi_keys acpi_call 2>/dev/null"
echo "  sudo insmod $DIR/acpi_call.ko"
echo "  sudo insmod $DIR/clevo_wmi_keys.ko"
