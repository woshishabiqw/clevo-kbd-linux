#!/bin/bash
# 从源码构建 deb 包（无需 root，dpkg-deb 可用户态打包）
# 用法: ./build-deb.sh [版本号]
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:-5.7-1}"
ARCH="$(dpkg --print-architecture)"
OUT="$DIR/clevo-kbd-control_${VERSION}_${ARCH}.deb"
BUILD="$DIR/.build"
PKG="$BUILD/pkg"

echo "== 构建 $VERSION ($ARCH) =="

# 1) 内核模块
echo "-- 编译内核模块"
make -C "$DIR/src" clean >/dev/null 2>&1 || true
make -C "$DIR/src"

# 2) Rust GUI
echo "-- 编译 GUI"
if command -v cargo >/dev/null 2>&1; then
    (cd "$DIR/gui-rs" && cargo build --release)
    GUI_BIN="$DIR/gui-rs/target/release/clevo-kbd-gui"
else
    echo "   警告: 未找到 cargo，使用仓库内预编译的 clevo-kbd-gui"
    GUI_BIN="$DIR/clevo-kbd-gui"
fi

# 3) 组装包
echo "-- 组装 deb"
rm -rf "$BUILD"
mkdir -p "$PKG/DEBIAN" \
         "$PKG/usr/local/lib/clevo-kbd" \
         "$PKG/usr/local/bin" \
         "$PKG/usr/share/applications" \
         "$PKG/lib/systemd/system" \
         "$PKG/etc/clevo-kbd"

cp "$DIR/src/acpi_call.ko" "$DIR/src/clevo_wmi_keys.ko" "$PKG/usr/local/lib/clevo-kbd/"
cp "$DIR/clevo-kbd-daemon.py" "$DIR/kbdctl.py" "$PKG/usr/local/lib/clevo-kbd/"
cp "$DIR/src"/*.c "$DIR/src/Makefile" "$PKG/usr/local/lib/clevo-kbd/" 2>/dev/null || true
cp "$GUI_BIN" "$PKG/usr/local/bin/clevo-kbd-gui"
cp "$DIR/clevo-backlight.desktop" "$PKG/usr/share/applications/"
chmod +x "$PKG/usr/local/lib/clevo-kbd/clevo-kbd-daemon.py"

cat > "$PKG/usr/local/bin/kbdctl" <<'EOF'
#!/bin/bash
exec python3 /usr/local/lib/clevo-kbd/kbdctl.py "$@"
EOF
chmod +x "$PKG/usr/local/bin/kbdctl"

cat > "$PKG/lib/systemd/system/clevo-kbd.service" <<'EOF'
[Unit]
Description=Clevo/Hasee Fn hotkey kernel modules
Before=clevo-kbd-daemon.service
After=systemd-modules-load.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=-/sbin/modprobe ec_sys
ExecStart=/sbin/insmod /usr/local/lib/clevo-kbd/acpi_call.ko
ExecStart=-/sbin/insmod /usr/local/lib/clevo-kbd/clevo_wmi_keys.ko
ExecStop=-/sbin/rmmod clevo_wmi_keys
ExecStop=-/sbin/rmmod acpi_call

[Install]
WantedBy=multi-user.target
EOF

cat > "$PKG/lib/systemd/system/clevo-kbd-daemon.service" <<'EOF'
[Unit]
Description=Clevo/Hasee keyboard backlight daemon (Fn keys)
Requires=clevo-kbd.service
After=clevo-kbd.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/lib/clevo-kbd/clevo-kbd-daemon.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > "$PKG/etc/clevo-kbd/mapping.json" <<'EOF'
{
  "230": "dim",
  "228": "brighten",
  "149": "toggle",
  "229": "noop"
}
EOF

cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/bash
set -e
systemctl daemon-reload
systemctl enable clevo-kbd.service clevo-kbd-daemon.service
systemctl restart clevo-kbd.service || true
systemctl restart clevo-kbd-daemon.service || true
update-desktop-database /usr/share/applications 2>/dev/null || true
echo ""
echo "安装完成："
echo "  - Fn 热键与键盘背光服务已启用（开机自启）"
echo "  - 命令行: kbdctl on|off|level 9|color 255 0 0|idle on"
echo "  - 图形界面: 应用菜单「键盘背光控制」或运行 clevo-kbd-gui"
EOF
chmod +x "$PKG/DEBIAN/postinst"

cat > "$PKG/DEBIAN/prerm" <<'EOF'
#!/bin/bash
systemctl stop clevo-kbd-daemon.service 2>/dev/null || true
systemctl stop clevo-kbd.service 2>/dev/null || true
systemctl disable clevo-kbd-daemon.service 2>/dev/null || true
systemctl disable clevo-kbd.service 2>/dev/null || true
EOF
chmod +x "$PKG/DEBIAN/prerm"

cat > "$PKG/DEBIAN/control" <<EOF
Package: clevo-kbd-control
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Depends: python3, libgtk-3-0t64 | libgtk-3-0, kmod
Maintainer: daikali407 <daikali407@users.noreply.github.com>
Homepage: https://github.com/daikali407/clevo-kbd-linux
Description: Clevo/Hasee (Shenzhou Z7T-TA7NS) keyboard backlight, RGB and Fn hotkeys
 Keyboard backlight brightness, zone RGB colors, idle-dim power saving and
 Fn hotkey support for Clevo NH5x / Shenzhou Z7T-TA7NS laptops.
 Includes a Rust GTK panel, a root daemon and kernel WMI driver.
EOF

dpkg-deb --build --root-owner-group "$PKG" "$OUT" >/dev/null
echo "== 完成: $OUT =="
ls -lh "$OUT"
