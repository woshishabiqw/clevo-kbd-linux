# 逆向分析记录

## 1. 环境

- 机型：神舟 NH5x_NH7x_HHx_HJx_HKx（Clevo 公模，HASEE OEM）
- BIOS：1.07.09THZX3 (2021-11-19)
- 内核：Linux 7.0.0-44-generic
- EC 固件含 `GETAC` 字样（神基方案），ACPI 厂商为 Clevo/Insyde

## 2. Fn 热键逆向

### DSDT 分析

用 `acpidump`/`iasl` 反编译 DSDT：

```bash
sudo xxd -p /sys/firmware/acpi/tables/DSDT > DSDT.hex
python3 -c "h=open('DSDT.hex').read().replace('\n','');open('DSDT.aml','wb').write(bytes.fromhex(h))"
iasl -d DSDT.aml
```

关键发现：

**WMI 设备** (`\_SB.WMI`, `_HID=PNP0C14`)：
```
_WDG GUID:
  ABBC0F6D-8EA1-11D1-00A0-C90629100000  (method, object_id=BB)
  ABBC0F6B-8EA1-11D1-00A0-C90629100000  (event, notify_id=0xD0)
  ABBC0F6C-8EA1-11D1-00A0-C90629100000  (event)
```

**HKDR 标志**（热键上报开关）：
```
Method (SCMD, 3) {
  If (Arg1 == 0x46) {
    HKDR = One        // 打开热键事件上报
    PRM0 = 0x12
    SSMP = 0xC0
  }
}
```

**NEVT 方法**（热键事件上报）：
```
Method (NEVT, 2) {
  If (WMI.HKDR) {
    WMI.EVNT = Arg0   // 键码
    Notify(WMI, 0xD0)
  }
}
```

EC 的 `_Q50` 方法处理所有 Fn 键：
```
If (OEM4 == 0x81) { NEVT(0x81, 0x81) }  // 键盘灯
If (OEM4 == 0x82) { NEVT(0x82, 0x82) }
If (OEM4 == 0x83) { NEVT(0x83, 0x83) }
...
```

### 结论

Windows 驱动通过 `SCMD(0x46)` 打开 HKDR，然后监听 WMI event `ABBC0F6B`。Linux 缺少这一步，导致 Fn 键完全无响应。

解法：`clevo_wmi_keys.ko` 完成打开 HKDR + 监听 WMI + 映射按键。

## 3. 键盘背光逆向

### DSDT 中的背光命令

`SCMD(0x67)` 是背光控制入口：

```asl
If (Arg1 == 0x67) {
    Local2 = (ARGS >> 0x0C) & 0x0F       // 亮度档位
    If (Local2 >= 0x0A) { Local2 = 0 }   // >=10 关闭
    Else { Local2 = (0xFF - Local2*0x19) } // 转 PWM
    Local7 = (ARGS >> 0x1C) & 0x0F       // 功能号
    If (Local7 == 0x0D) {                // 亮度功能
        EC.FDAT = 0x02
        EC.FBUF = Local2
        EC.FCMD = 0xC4
    }
}
```

### 参数打包

```
ARGS = (0x0D << 28) | (level << 12)
```

| level | PWM | 效果 |
|-------|-----|------|
| 0 | 0xFF | 最亮 |
| 3 | 0xB4 | 中亮 |
| 9 | 0x1E | 最暗 |
| 10+ | 0x00 | 关闭 |

### 实测验证

通过 `/proc/acpi/call` 调用 `\_SB.WMI.SCMD 0 0x67 0xD000A000` 成功关闭键盘灯，各档位均生效。

### 为什么不能直接写 EC

早期尝试直接写 EC `0x07` 字节无效——该字节是状态反映，固件会覆盖。正确路径是通过 ACPI `SCMD` 方法（它内部处理 EC 命令序列和同步）。

## 4. Windows 控制面板 exe 分析

从神舟官网下载 Control Center 3.0（NH50JNx 同模具驱动包），解包 InstallShield CAB：

```bash
# 官网驱动下载（需绕过反爬 cookie）
curl "http://www.hasee.com/after/download/452"  # 控制中心
# 解包 InstallShield CAB (unshield)
unshield -d out x data1.cab '*.appxbundle'
```

### 发现的关键文件

- `Keyboard.appxbundle` → `KB_Perkey` → `CC/LedKeyboardSetting.exe`
- `CC/perkey_api.dll`, `CC/LineLEDAPI.dll` — 逐键背光 API
- `FnKey.appxbundle` → `HKFltrLib.dll` — Clevo HotKey Filter Driver 控制库

### LedKeyboardSetting.exe 分析（.NET）

用 `dnfile` 提取类型和方法（786 个方法）：

```
- SetBrightnessLevel / SetBrightnessValue / UpdateBrightness
- GetBrightness / GetBrightnessNow / ReadAcpiBrightness / WriteAcpiBrightness
- SetLED_OFF / SetLEDStatus / SetLEDMode
- SetPerkeyStaticColor / SetPerkeyWaveMode / SetPerkeyBreathColorMode ...
- SendMsg_WMI / GetMsg_WMI / WMI_122
- SetDCHU_Data / GetDCHU_Data_Integer
```

字符串常量：
```
ClevoMsg_ControlCenter_WMI
HKEY_CURRENT_USER\Software\ControlCenter2.0\LED
root\WMI
```

### 关键发现

- 控制面板通过 WMI 类 `ClevoMsg_ControlCenter` 与内核驱动通信
- Fn 热键通过 `HKFltrLib.dll`（`D:\Projects\Clevo\Clevo_HotKeyDriver`）的 `DeviceIoControl` 拦截
- 逐键 RGB 通过 HID 设备 `VID_048D&PID_8297`（ITE Tech）用 `HidD_SetFeature` 控制 —— 本机无此设备，故无逐键 RGB 硬件

**这说明**：本机硬件的键盘灯只支持整键亮度（通过 ACPI SCMD），不支持逐键 RGB（缺少 ITE 控制器）。我们实现的正是这台机器实际支持的全部功能。

## 5. 工具链记录

- DSDT dump: `xxd` (经 sudo) + Python hex 还原
- 反编译: `iasl -d` (acpica-tools)
- .NET 分析: `dnfile` (pip install dnfile)
- CAB 解包: `unshield` (apt download 免 root 解包)
- 内核模块: gcc + 内核头文件，修补 acpi_call 的 `proc_ops` 兼容性

## 6. 相关 GUID/IOCTL 速查

| 项目 | 值 |
|------|-----|
| 热键 WMI event GUID | ABBC0F6B-8EA1-11D1-00A0-C90629100000 |
| 热键 WMI method GUID | ABBC0F6D-8EA1-11D1-00A0-C90629100000 |
| 热键 notify ID | 0xD0 |
| 打开热键命令 | SCMD(0x46) |
| 键盘灯亮度命令 | SCMD(0x67), ARGS=(0x0D<<28)\|(level<<12) |
| Fn 键码 (键盘灯) | 0x81, 0x82, 0x83, 0x9F |
| 逐键 RGB HID | VID_048D PID_8297 (本机无) |
