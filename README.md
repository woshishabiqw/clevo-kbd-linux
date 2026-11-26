# Clevo / HASEE 笔记本键盘背光与 Fn 热键 Linux 支持

为 Clevo NH5x 系列模具（神舟战神等 OEM 机型，Intel Tiger Lake-H + RTX 3050Ti）提供 Linux 下的：

- ✅ **Fn 热键支持**（WMI 事件 → Linux input 按键）
- ✅ **键盘背光亮度控制**（ACPI `SCMD(0x67)`）

## 背景

这些笔记本的 Fn 热键在 Windows 下工作正常，但 Linux 下完全无响应。键盘背光也没有现成驱动。

原因是厂商依赖 Windows 专有驱动（Clevo HotKey Filter Driver）拦截 Fn 键、控制背光。本项目通过逆向 ACPI DSDT 表和官方 Control Center 软件，在 Linux 下重新实现了这些功能。

## 架构（v2.1）

```
Fn 键 → EC _Q50 → NEVT → WMI.EVTN → clevo_wmi_keys.ko（内核）
                                        ↓ 上报 KEY_KBDILLUM*
                              clevo-kbd-daemon（root 用户态）
                                        ↓ 写 /proc/acpi/call
                              ACPI SCMD(0x67) → EC → 键盘背光
```

> 为什么亮度由用户态守护进程写入：本机型上内核态 `acpi_evaluate_object`
> 调用 `SCMD(0x67)` 不生效（EC 无响应），而用户态写 `/proc/acpi/call`
> 经实测有效。因此驱动只负责按键翻译，实际写入交给 root 守护进程。

## 原理

### Fn 热键

```
Fn 按键 → EC _Q50 → NEVT(键码) → WMI.EVNT = 键码 + Notify(WMI, 0xD0)
```

- Windows 驱动通过 `WMI SCMD(0x46)` 设置 `HKDR=1` 打开热键上报
- 本项目的 `clevo_wmi_keys.ko` 绑定 GUID `ABBC0F6B`，收到 notify 后读 `EVNT`，映射成 Linux 按键上报到 input 子系统

### 键盘背光

逆向 DSDT 发现 `SCMD(0x67)` 命令控制键盘灯：

```
SCMD(0, 0x67, ARGS)
  ARGS bits[28-31] = 0x0D  (亮度功能)
  ARGS bits[12-15] = 亮度档位 0-9 (0=最亮), >=10 关闭
  固件转换: PWM = 0xFF - 档位*0x19
  → EC: FDAT=0x02, FBUF=PWM, FCMD=0xC4
```

## 图形界面面板（Rust）

用 Rust + GTK3 FFI 编写的原生面板（纯标准库，无需 gtk dev 包）：

```bash
# 需要 acpi_call 模块已加载，且以 root 运行（写 /proc/acpi/call）
sudo clevo-kbd-gui
```

功能：
- 亮度滑块（0-9 + 关灯/开灯）
- 灯效模式按钮（需实测哪些在本机硬件有效）
- 颜色选择器（需硬件支持 RGB）
- 开机后可从应用程序菜单启动「键盘背光控制」

源码在 `gui-rs/`，编译：`cargo build --release`。

## 安装

### 方式一：deb 包（推荐，含 CLI + GUI）

```bash
sudo dpkg -i clevo-kbd-control_2.1-1_amd64.deb
```

deb 包包含预编译模块（内核 `7.0.0-44-generic`）、`kbdctl` 命令和 `clevo-kbd-gui` 面板。其他内核版本请用源码编译。

### 方式二：源码编译

需要 `build-essential` 和内核头文件：

```bash
sudo apt install build-essential linux-headers-$(uname -r)
cd src && make
sudo insmod acpi_call.ko
sudo insmod clevo_wmi_keys.ko
cd .. && sudo cp *.ko /usr/local/lib/clevo-kbd/ 2>/dev/null || true
```

内核升级后运行 `sudo bash rebuild_modules.sh` 重新编译。

### 开机自启

```bash
sudo bash setup_autostart.sh
```

## 键位映射（实测）

| 物理键 | 驱动码 | Linux keycode | 动作 |
|---|---|---|---|
| Fn + `-` | 0x81 | KEY_KBDILLUMUP (230) | 逐渐变暗 |
| Fn + `+` | 0x82 | KEY_KBDILLUMTOGGLE (228) | 逐渐变亮 |
| Fn + `*` | 0x9F | KEY_PROG2 (149) | 开关灯 |
| Fn + `/` | 0x83 | KEY_KBDILLUMDOWN (229) | 未定义（noop） |

可在 `/etc/clevo-kbd/mapping.json` 里改：`brighten` / `dim` / `toggle` / `on` / `off` / `noop`。

## 使用

```bash
sudo kbdctl on          # 开灯
sudo kbdctl off         # 关灯
sudo kbdctl level 3     # 设亮度 (0-9, 0最亮 9最暗)
sudo kbdctl up          # 调亮一级
sudo kbdctl down        # 调暗一级
sudo kbdctl status      # 查看状态
```

Fn 键加载驱动后直接可用（键盘灯 Fn 键映射为 `KEY_KBDILLUM*`）。

## 兼容性

- 已在神舟 NH5x 系列（NH5x_NH7x_HHx_HJx_HKx，2021 款，BIOS 1.07.09THZX3）验证
- 理论上适用于使用相同 Clevo/Insyde WMI 方案的机型（GUID `ABBC0F6B/6C/6D`）
- 其他机型请先用 `docs/` 里的方法 dump DSDT 确认 GUID 和方法

## 文件说明

- `src/acpi_call.c` — 通用 ACPI 调用模块（来自 mkottman/acpi_call，已适配新内核）
- `src/clevo_wmi_keys.c` — WMI 热键 → input 按键驱动
- `kbdctl.py` — 键盘背光控制工具
- `clevo-hotkeys.service` — systemd 开机自启服务
- `docs/reverse-engineering.md` — 逆向分析文档（DSDT + Control Center exe）

## 许可

GPL-2.0（内核模块）/ MIT（用户态工具）

## 致谢

- acpi_call 原作者 Michal Kottman
- 逆向过程中参考了 Linux kernel acer-wmi 驱动的实现
