#!/usr/bin/env python3
"""
Clevo 键盘灯控制库 (libclevo.py)
基于 DSDT SCMD(0x67) 逆向实现，支持亮度、颜色、灯效模式。

所有函数返回 (success: bool, message: str)
"""
import os

ACPI_CALL = "/proc/acpi/call"


class ClevoKB:
    def __init__(self):
        if not os.path.exists(ACPI_CALL):
            raise RuntimeError("acpi_call 未加载 (需要 /proc/acpi/call)")

    @staticmethod
    def _call(cmd):
        try:
            with open(ACPI_CALL, "w") as f:
                f.write(cmd)
            with open(ACPI_CALL, "rb") as f:
                return f.read().split(b"\0")[0].decode(errors="ignore").strip()
        except Exception as e:
            raise RuntimeError(f"ACPI 调用失败: {e}")

    def scmd67(self, args):
        """SCMD(0x67, ARGS) - 灯控主命令"""
        return self._call(f"\\_SB.WMI.SCMD 0x00 0x67 0x{args:08x}")

    def scmd68(self, args):
        """SCMD(0x68) - 额外的灯控/读取命令"""
        return self._call(f"\\_SB.WMI.SCMD 0x00 0x68 0x{args:08x}")

    # ---------- 亮度 ----------
    def set_brightness(self, level):
        """level 0-9 (0最亮, 9最暗), >=10 关闭"""
        if not 0 <= level <= 15:
            return False, "亮度范围 0-15"
        args = (0x0D << 28) | (level << 12)
        self.scmd67(args)
        return True, f"亮度 {level}" + (" (关闭)" if level >= 10 else "")

    def off(self):
        return self.set_brightness(10)

    # ---------- 模式 ----------
    def set_mode_simple(self, mode_id):
        """Local7=mode_id (0x00-0x0B), 简单模式切换
        DSDT: 0x07~0x0B -> FDAT=mode_id, FCMD=0xC4
        """
        if not 0 <= mode_id <= 0x0B:
            return False, "模式范围 0-0x0B"
        args = (mode_id << 28) | (0x03 << 12)
        self.scmd67(args)
        return True, f"模式 0x{mode_id:02x}"

    def set_color(self, r, g, b):
        """设置静态颜色 (Local7=0x0F, Local4=0x06 分支, FCMD=0xCA)
        ARGS: bits0-7=B, bits8-15=G, bits16-23=R, bits24-27=0x06, bits28-31=0x0F
        """
        if not all(0 <= x <= 255 for x in (r, g, b)):
            return False, "颜色值范围 0-255"
        args = (0x0F << 28) | (0x06 << 24) | (r << 16) | (g << 8) | b
        self.scmd67(args)
        return True, f"颜色 RGB({r},{g},{b})"

    def set_effect(self, effect, color=(255, 255, 255), speed=3):
        """灯效模式 (需要实测哪些在本机有效)
        effect: 名称或 Local7 值
        DSDT 中 Local4 分支 (0x0F 功能):
          Local4=0..2 -> FCMD=0xCA (FIAO效果)
          Local4=3    -> Local0=0x07
          Local4=6    -> 静态颜色 (见 set_color)
        """
        effects = {
            "off": 0, "static": 6, "breath": 1, "wave": 2,
            "scan": 3, "blink": 4, "random": 5,
        }
        e = effects.get(effect, effect) if isinstance(effect, str) else effect
        r, g, b = color
        # 用 0x0F 功能, Local4=e
        args = (0x0F << 28) | ((e & 0x0F) << 24) | (r << 16) | (g << 8) | b
        self.scmd67(args)
        return True, f"灯效 {effect}"

    def set_speed(self, speed):
        """速度 (Local7=0x0E 分支)"""
        if not 0 <= speed <= 31:
            return False, "速度范围 0-31"
        args = (0x0E << 28) | (speed << 14)
        self.scmd67(args)
        return True, f"速度 {speed}"

    # ---------- 读取 ----------
    def read_ec_byte(self, offset):
        try:
            with open("/sys/kernel/debug/ec/ec0/io", "rb") as f:
                f.seek(offset)
                return f.read(1)[0]
        except Exception:
            return None

    def get_status(self):
        """读取当前 EC 状态（近似）"""
        d = {}
        d["fbuf_0xfa"] = self.read_ec_byte(0xFA)  # FBUF (PWM)
        d["oem4_0xcc"] = self.read_ec_byte(0xCC)  # OEM4
        return d


# 全局实例（面板用）
_kb = None
def get_kb():
    global _kb
    if _kb is None:
        _kb = ClevoKB()
    return _kb
