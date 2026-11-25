#!/usr/bin/env python3
"""
键盘背光控制 - 最终版
用法:
  sudo python3 kbdctl.py on          # 开灯(中等亮度 3)
  sudo python3 kbdctl.py off         # 关灯
  sudo python3 kbdctl.py level <0-9> # 设亮度(0=最亮, 9=最暗)
  sudo python3 kbdctl.py up          # 亮一级
  sudo python3 kbdctl.py down        # 暗一级
  sudo python3 kbdctl.py status      # 查看状态
"""
import os, sys

ACPI_CALL = "/proc/acpi/call"
STATE_FILE = "/tmp/kbdctl_level"

def call(cmd):
    with open(ACPI_CALL, "w") as f:
        f.write(cmd)
    with open(ACPI_CALL, "rb") as f:
        return f.read().split(b"\0")[0].decode(errors="ignore").strip()

def set_level(level, remember=True):
    """level: 0-9 亮度, 10 = 关闭"""
    args = (0x0D << 0x1C) | ((level & 0x0F) << 0x0C)
    call(f"\\_SB.WMI.SCMD 0x00 0x67 0x{args:08x}")
    if remember and level < 10:
        open(STATE_FILE, "w").write(str(level))

def get_level():
    try:
        return int(open(STATE_FILE).read().strip())
    except:
        return 3  # 默认中等

def main():
    if os.geteuid() != 0:
        print("错误: 需要 sudo"); sys.exit(1)
    if not os.path.exists(ACPI_CALL):
        # 自动加载 acpi_call
        ko = os.path.join(os.path.dirname(__file__), "acpi_call.ko")
        if os.path.exists(ko):
            os.system(f"insmod {ko} 2>/dev/null")
        if not os.path.exists(ACPI_CALL):
            print("错误: /proc/acpi/call 不可用"); sys.exit(1)

    if len(sys.argv) < 2:
        print(__doc__); return
    cmd = sys.argv[1]

    if cmd == "on":
        set_level(get_level() if get_level() < 10 else 3)
        print(f"键盘灯已开，亮度 {get_level()}/9")
    elif cmd == "off":
        set_level(10, remember=False)
        print("键盘灯已关闭")
    elif cmd == "level":
        lv = int(sys.argv[2])
        if not 0 <= lv <= 9:
            print("亮度范围 0-9"); return
        set_level(lv)
        print(f"键盘灯亮度设为 {lv}/9")
    elif cmd == "up":
        lv = max(0, get_level() - 1)  # 0=最亮，所以 up 是减数值
        set_level(lv)
        print(f"亮度 {lv}/9（更亮）")
    elif cmd == "down":
        lv = min(9, get_level() + 1)
        set_level(lv)
        print(f"亮度 {lv}/9（更暗）")
    elif cmd == "status":
        print(f"记忆亮度: {get_level()}/9")
        print("提示: 0=最亮, 9=最暗, off=关闭")
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
