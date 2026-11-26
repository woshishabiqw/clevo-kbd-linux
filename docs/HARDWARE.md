# 硬件能力与实测记录

> 机型：神舟 Z7T-TA7NS（Clevo NH5x_NH7x_HHx_HJx_HKx）
> BIOS：1.07.09THZX3 (2021-11-19)
> 内核：7.0.0-44-generic

## 1. 设备识别

| 项目 | 值 |
|---|---|
| DMI 厂商 | HASEE Computer |
| 产品名 | NH5x_NH7x_HHx_HJx_HKx |
| EC 固件 | 含 `GETAC` 标识（神基方案） |
| 显卡 | Intel UHD (TGL-H) + NVIDIA RTX 3050 Ti Mobile |
| 无线 | Realtek RTL8822CE（`rtw88_8822ce`） |
| 读卡器 | O2 Micro OZ711（`sdhci-pci`） |

## 2. Fn 热键

### ACPI 路径

```
Device (\_SB.WMI)  _HID = PNP0C14
  _WDG:
    ABBC0F6D-8EA1-11D1-00A0-C90629100000   method (object_id=BB)
    ABBC0F6B-8EA1-11D1-00A0-C90629100000   event  (notify_id=0xD0)
    ABBC0F6C-8EA1-11D1-00A0-C90629100000   event
```

- `SCMD(Arg0, Arg1, Arg2)`：`Arg1 == 0x46` 时执行 `HKDR = One`，打开热键上报
- `NEVT(code, code)`：`WMI.EVNT = code; Notify(WMI, 0xD0)`
- EC `_Q50` 把 OEM4 值映射为热键码

### 实测键码

| 物理键 | EVNT 码 | Linux keycode | 动作 |
|---|---|---|---|
| `Fn + -` | 0x81 | KEY_KBDILLUMUP (230) | 变暗 |
| `Fn + +` | 0x82 | KEY_KBDILLUMTOGGLE (228) | 变亮 |
| `Fn + *` | 0x9F | KEY_PROG2 (149) | 开关 |
| `Fn + /` | 0x83 | KEY_KBDILLUMDOWN (229) | 未定义 |

### 关键坑

`HKDR` 是 ACPI 里易失的 `Name`，重启归零。且**内核态** `acpi_evaluate_object` 调用 `SCMD(0x46)` 在本机型不生效，必须由用户态写 `/proc/acpi/call`。守护进程启动时及每 60 秒重新打开。

## 3. 键盘背光

### 亮度

```
SCMD(0x67, ARGS)
ARGS = (0x0D << 28) | (level << 12)
固件: PWM = 0xFF - level*0x19  (level 0..9)
      level >= 0x0A -> PWM = 0 (关闭)
```

### 颜色（通道标定）

`SCMD(0x67, ARGS)`：

```
ARGS = (0xF0 << 24) | (B << 16) | (R << 8) | G
```

**重要**：固件通道顺序是 **B, R, G**，不是标准 RGB。标定过程（发送 → 观察）：

| 发送 (byte1,byte2,byte3) | 实际显示 | 结论 |
|---|---|---|
| 255, 0, 0 | 蓝 | byte1 = B |
| 0, 255, 0 | 红 | byte2 = R |
| 0, 0, 255 | 绿 | byte3 = G |
| 255, 255, 0 | 紫 | B+R ✓ |
| 0, 255, 255 | 黄 | R+G ✓ |
| 255, 255, 255 | 白 | ✓ |

官方 exe 中还有 `R * 200/255` 的缩放，但本机全 255 可正常出白，故未采用。

### 区域

`0xF0=全部`、`0xF1=左`、`0xF2=中`、`0xF3=右`、`0xF6=Logo/灯条`。
本机实测**只有 0xF0 生效**，其他区域码被固件忽略，因此面板未提供区域选择。

## 4. 硬件不支持的项

| 功能 | 需要的硬件 | 本机 |
|---|---|---|
| 逐键 RGB（波浪/涟漪/呼吸） | ITE HID `VID_048D&PID_8910` | ❌ 无 |
| 灯条 / Logo 独立颜色 | ITE HID `VID_048D&PID_8297` | ❌ 无 |

`perkey_api.dll` / `LineLEDAPI.dll` 通过 `HidD_SetFeature` 与上述 HID 设备通信；本机 USB 与 HID 总线上均无 `048D` 设备，故这些灯效无法实现。

## 5. 官方 Control Center 逆向摘要

`LedKeyboardSetting.exe`（.NET，786 个方法）关键点：

- 亮度/颜色/模式 → `InsydeDCHU.dll` → ACPI `SCMD(0x67)`
- 逐键 RGB → `perkey_api.dll` → HID `048D:8910`
- 灯条 → `LineLEDAPI.dll` → HID `048D:8297`
- 空闲渐灭 → `SleepTimer` / `SleepTimerTrigger`（注册表 `HKCU\Software\ControlCenter2.0\LED`）

`SetColor` 的 IL 还原出颜色打包公式（区域码 + 通道），是本项目颜色实现的依据。
