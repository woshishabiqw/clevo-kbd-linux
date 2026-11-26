# 神州 Z7T-TA7NS 键盘驱动（Clevo NH5x）

Linux 下为 **神舟 Z7T-TA7NS / Clevo NH5x 系列** 笔记本提供键盘背光与 Fn 热键支持。

在 Windows 下需要安装官方 Control Center 才能用的功能，这里用开源方式在 Linux 上重新实现。

## 功能

| 功能 | 状态 | 说明 |
|---|---|---|
| Fn 热键识别 | ✅ | `Fn + -` / `Fn + +` / `Fn + *` |
| 键盘背光亮度 | ✅ | 0（最暗）~ 9（最亮），支持连按加速 |
| 键盘 RGB 颜色 | ✅ | 12 个预设色（固件通道顺序为 B,R,G） |
| 空闲省电渐暗 | ✅ | 默认 20 秒，可调，有输入渐亮恢复 |
| 图形面板 | ✅ | Rust + GTK3，免 root |
| 命令行工具 | ✅ | `kbdctl`，免 root |
| 逐键 RGB 灯效 | ❌ | 需 ITE `048D:8910` HID 芯片，本机型无 |
| 灯条 / Logo 颜色 | ⚠️ | 需 `048D:8297`，本机型无 |

## 硬件实测环境

- 机型：神舟 Z7T-TA7NS（Clevo NH5x_NH7x_HHx_HJx_HKx）
- BIOS：1.07.09THZX3 (2021-11-19)
- 系统：Ubuntu 26.04，内核 7.0.0-44-generic
- EC 固件：GETAC 方案

## 安装

### 方式一：deb 包（推荐）

```bash
sudo apt install ./clevo-kbd-control_5.7-1_amd64.deb
```

安装后：

- 系统服务 `clevo-kbd.service` 与 `clevo-kbd-daemon.service` 自动启用（开机自启）
- 应用菜单出现「键盘背光控制」
- 命令行可用 `kbdctl`

### 方式二：从源码构建

```bash
sudo apt install build-essential linux-headers-$(uname -r) python3 libgtk-3-0t64
./build-deb.sh          # 生成 deb 包
sudo apt install ./clevo-kbd-control_*.deb
```

## 使用

### 图形面板

```bash
clevo-kbd-gui      # 免 root，也可从应用菜单启动
```

### 命令行

```bash
kbdctl status                  # 查看状态
kbdctl on / off                # 开灯 / 关灯
kbdctl level 9                 # 亮度 0(最暗) ~ 9(最亮)
kbdctl up / down               # 亮一点 / 暗一点
kbdctl color 255 0 0           # 设颜色（预设色也可用面板点）
kbdctl idle on / off           # 省电模式（空闲渐暗）
kbdctl timeout 20              # 空闲超时秒数
kbdctl reset                   # 恢复默认设置
```

配置保存在 SQLite：`/var/lib/clevo-kbd/config.db`

### Fn 键

| 按键 | 功能 |
|---|---|
| `Fn + -` | 变暗 |
| `Fn + +` | 变亮 |
| `Fn + *` | 开关灯 |

按键映射可改：`/etc/clevo-kbd/mapping.json`

## 工作原理

```
Fn 键 → EC _Q50 → NEVT → WMI Notify(0xD0)
          ↓
   clevo_wmi_keys.ko（内核，翻译成 Linux 按键）
          ↓
   clevo-kbd-daemon（root，用户态）
          ↓ 写 /proc/acpi/call
   ACPI SCMD(0x67) → EC → 键盘背光
```

关键点：

1. **HKDR 开关**：Fn 事件上报需先执行 `SCMD(0x46)` 把 `HKDR` 置 1。该调用**必须由用户态**发起（内核态 `acpi_evaluate_object` 在本机型不生效），且重启后失效，由守护进程每次启动/每 60 秒重新打开。
2. **亮度**：`SCMD(0x67, ARGS)`，`ARGS = (0x0D << 28) | (level << 12)`，硬件 0=最亮、9=最暗，用户层做了反向映射。
3. **颜色**：`SCMD(0x67, ARGS)`，`ARGS = (0xF0 << 24) | (B << 16) | (R << 8) | G`。
   固件通道顺序经实测标定为 **B, R, G**（非常规 RGB），位置见 `docs/HARDWARE.md`。
4. **省电渐暗**：软件实现，守护进程监听 7 个输入设备，空闲超时后逐档降亮，有输入逐档恢复。

## 文档

- [`docs/reverse-engineering.md`](docs/reverse-engineering.md) — DSDT / 官方 Control Center exe 逆向过程
- [`docs/HARDWARE.md`](docs/HARDWARE.md) — 硬件能力实测与颜色通道标定记录
- [`GITHUB-PUSH.md`](GITHUB-PUSH.md) — 推送到 GitHub 的步骤

## 许可

本项目**全部开源**：

- 用户态工具（`kbdctl.py`、`clevo-kbd-daemon.py`、GUI）：**MIT**
- 内核模块（`src/*.c`）：**GPL-2.0-only**（Linux 内核模块的强制要求）

详见 [`LICENSE`](LICENSE) 与 [`LICENSE-GPL-2.0`](LICENSE-GPL-2.0)。

## 免责声明

修改 ACPI / EC 存在风险。本项目只调用厂商固件本身提供的 ACPI 方法（与 Windows 官方驱动行为一致），但仍请自行评估风险。刷 BIOS、直接写 EC 寄存器等操作不在本项目范围内。

## 致谢

- [acpi_call](https://github.com/mkottman/acpi_call) — 用户态调用 ACPI 方法
- Linux 内核 `acer-wmi` 驱动 — WMI 热键实现参考
- 神舟 / Clevo / Insyde 官方 Control Center — 逆向参考
