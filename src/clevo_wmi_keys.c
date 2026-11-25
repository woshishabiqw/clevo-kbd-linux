// SPDX-License-Identifier: GPL-2.0-only
/*
 * clevo-wmi-keys - Clevo/神舟 Fn 热键 -> 直接控制键盘背光 + 上报输入按键
 *
 * 机制:
 *   Fn 键 -> EC _Q50 -> NEVT(code) -> WMI.EVNT=code + Notify(WMI,0xD0)
 *   本模块绑定 ABBC0F6B，收到 notify 后用 workqueue 读 EVNT:
 *     - 键盘灯键 (0x81/0x82/0x83/0x9f) -> 直接调用 SCMD(0x67) 调背光
 *     - 其他键 -> 映射成 Linux input 按键上报
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/wmi.h>
#include <linux/acpi.h>
#include <linux/workqueue.h>
#include <linux/mutex.h>
#include <linux/input.h>

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Clevo/Hasee Fn hotkeys with direct keyboard backlight control");

#define CLEVO_HOTKEY_GUID "ABBC0F6B-8EA1-11D1-00A0-C90629100000"
#define DRV_NAME "clevo-wmi-keys"

/* 键盘背光亮度档位: 0=最亮 ... 9=最暗, 10=关 */
#define KBD_LEVEL_MIN 0
#define KBD_LEVEL_MAX 9
#define KBD_LEVEL_OFF 10

/* Clevo 热键码 -> Linux 按键 (非背光键) */
static const struct {
	u16 clevo_code;
	u16 linux_key;
	const char *name;
} keymap[] = {
	{ 0x74, KEY_VOLUMEDOWN,        "Volume Down" },
	{ 0x75, KEY_VOLUMEUP,          "Volume Up" },
	{ 0x7B, KEY_MUTE,              "Mute" },
	{ 0x7F, KEY_SLEEP,             "Sleep" },
	{ 0x89, KEY_WLAN,              "Wireless Toggle" },
	{ 0x8A, KEY_BLUETOOTH,         "Bluetooth Toggle" },
	{ 0x8B, KEY_TOUCHPAD_TOGGLE,   "Touchpad Toggle" },
	{ 0x8C, KEY_CAMERA,            "Camera" },
	{ 0x8D, KEY_MUTE,              "Mic Mute" },
	{ 0x8E, KEY_VOLUMEUP,          "Volume Up Alt" },
	{ 0x9E, KEY_PROG1,             "Performance Mode" },
	{ 0x9B, KEY_PROG3,             "Program Key 3" },
	{ 0x95, KEY_PROG4,             "Program Key 4" },
	{ 0x9C, KEY_HELP,              "Help" },
	{ 0x84, KEY_CONFIG,            "Config" },
	{ 0x86, KEY_PROG1,             "Program Key" },
	{ 0x70, KEY_SLEEP,             "Sleep 2" },
};

static struct input_dev *clevo_input;
static DEFINE_MUTEX(evnt_lock);
/* 注意: 不能用 last_evnt 去重! EVNT 值不会自动清零,
 * 连续按同一个键时 EVNT 相同, 但每次 notify 都是独立按键事件。
 * 去重会导致连续调节失效。 */

/* 当前亮度状态 (0-9), 初始中等亮度 */
static int kbd_level = 3;
static bool kbd_was_on = true;
static int ready;  /* probe 完成后才处理按键, 忽略初始化阶段的 notify */

/* 直接读 EVNT Name 对象 */
static u32 read_evnt(void)
{
	acpi_status status;
	union acpi_object *obj;
	struct acpi_buffer out = { ACPI_ALLOCATE_BUFFER, NULL };
	u32 result = 0;

	status = acpi_evaluate_object(NULL, "\\_SB.WMI.EVNT", NULL, &out);
	if (ACPI_FAILURE(status))
		return 0;
	obj = out.pointer;
	if (obj && obj->type == ACPI_TYPE_INTEGER)
		result = (u32)obj->integer.value;
	kfree(out.pointer);
	return result;
}

/* 调用 ACPI 设置键盘灯亮度 (SCMD 0x67) */
static void set_kbd_backlight(int level)
{
	union acpi_object args[3] = {
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0 },
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0x67 },
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0 },
	};
	struct acpi_object_list in = { 3, args };
	struct acpi_buffer out = { ACPI_ALLOCATE_BUFFER, NULL };
	u32 scmd_args;
	acpi_status status;

	if (level < 0)
		level = 0;
	if (level > KBD_LEVEL_OFF)
		level = KBD_LEVEL_OFF;

	/* ARGS = (0x0D << 28) | (level << 12) */
	scmd_args = (0x0D << 28) | ((u32)level << 12);
	args[2].integer.value = scmd_args;

	status = acpi_evaluate_object(NULL, "\\_SB.WMI.SCMD", &in, &out);
	if (ACPI_SUCCESS(status)) {
		pr_info(DRV_NAME ": backlight -> level %d (args=0x%08x)\n", level, scmd_args);
		kfree(out.pointer);
	} else {
		pr_err(DRV_NAME ": SCMD(0x67) failed: %s\n", acpi_format_exception(status));
	}
}

/* 处理键盘灯类按键返回值 */
static void handle_kbd_light_key(u32 evnt)
{
	switch (evnt) {
	case 0x81:  /* 亮度加 */
		if (kbd_level > KBD_LEVEL_MIN)
			kbd_level--;
		kbd_was_on = true;
		set_kbd_backlight(kbd_level);
		break;
	case 0x83:  /* 亮度减 */
		if (kbd_level < KBD_LEVEL_MAX)
			kbd_level++;
		kbd_was_on = true;
		set_kbd_backlight(kbd_level);
		break;
	case 0x82:  /* 循环/切换 */
	case 0x9F:
		if (kbd_was_on) {
			set_kbd_backlight(KBD_LEVEL_OFF);
			kbd_was_on = false;
		} else {
			set_kbd_backlight(kbd_level);
			kbd_was_on = true;
		}
		break;
	}
}

/* 上报按键 */
static void report_key(u16 keycode)
{
	input_report_key(clevo_input, keycode, 1);
	input_sync(clevo_input);
	input_report_key(clevo_input, keycode, 0);
	input_sync(clevo_input);
}

/* workqueue: 读 EVNT 并处理 */
static void evnt_work_fn(struct work_struct *work)
{
	u32 evnt;
	int i;

	mutex_lock(&evnt_lock);
	evnt = read_evnt();
	/* 不能去重: EVNT 不清零, 连续按同键值相同但都是有效事件 */
	if (!ready || evnt == 0 || evnt == 0xffffffff) {
		mutex_unlock(&evnt_lock);
		return;
	}

	/* 键盘灯键：直接控制背光 */
	if (evnt == 0x81 || evnt == 0x82 || evnt == 0x83 || evnt == 0x9F) {
		pr_info(DRV_NAME ": KbdLight key 0x%04x -> direct control\n", evnt);
		handle_kbd_light_key(evnt);
		mutex_unlock(&evnt_lock);
		return;
	}

	/* 其他键：上报 input */
	for (i = 0; i < ARRAY_SIZE(keymap); i++) {
		if (keymap[i].clevo_code == evnt) {
			pr_info(DRV_NAME ": KEY 0x%04x -> %s\n", evnt, keymap[i].name);
			report_key(keymap[i].linux_key);
			break;
		}
	}
	if (i == ARRAY_SIZE(keymap))
		pr_info(DRV_NAME ": KEY 0x%04x (unmapped)\n", evnt);
	mutex_unlock(&evnt_lock);
}
static DECLARE_WORK(evnt_work, evnt_work_fn);

static void clevo_wmi_notify(struct wmi_device *wdev, union acpi_object *data)
{
	schedule_work(&evnt_work);
}

static const struct wmi_device_id clevo_wmi_id_table[] = {
	{ .guid_string = CLEVO_HOTKEY_GUID },
	{ }
};

/* 打开 HKDR */
static void enable_hotkeys(void)
{
	union acpi_object args[3] = {
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0 },
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0x46 },
		{ .type = ACPI_TYPE_INTEGER, .integer.value = 0 },
	};
	struct acpi_object_list in = { 3, args };
	struct acpi_buffer out = { ACPI_ALLOCATE_BUFFER, NULL };
	acpi_status status = acpi_evaluate_object(NULL, "\\_SB.WMI.SCMD", &in, &out);

	if (ACPI_SUCCESS(status)) {
		pr_info(DRV_NAME ": Fn hotkeys enabled (SCMD 0x46)\n");
		kfree(out.pointer);
	} else {
		pr_err(DRV_NAME ": SCMD failed: %s\n", acpi_format_exception(status));
	}
}

static int clevo_wmi_probe(struct wmi_device *wdev, const void *context)
{
	return 0;
}

static struct wmi_driver clevo_wmi_driver = {
	.driver = { .name = DRV_NAME },
	.id_table = clevo_wmi_id_table,
	.notify = clevo_wmi_notify,
	.no_notify_data = true,
	.probe = clevo_wmi_probe,
};

static int __init clevo_keys_init(void)
{
	int ret, i;

	clevo_input = input_allocate_device();
	if (!clevo_input)
		return -ENOMEM;

	clevo_input->name = "Clevo/Hasee Fn Hotkeys";
	clevo_input->phys = "wmi/input0";
	clevo_input->id.bustype = BUS_HOST;
	for (i = 0; i < ARRAY_SIZE(keymap); i++)
		input_set_capability(clevo_input, EV_KEY, keymap[i].linux_key);

	ret = input_register_device(clevo_input);
	if (ret) {
		input_free_device(clevo_input);
		return ret;
	}

	enable_hotkeys();
	/* 初始化为中等亮度 */
	set_kbd_backlight(kbd_level);

	ret = wmi_driver_register(&clevo_wmi_driver);
	if (ret) {
		input_unregister_device(clevo_input);
		return ret;
	}

	ready = 1;
	pr_info(DRV_NAME ": loaded. Fn keys + backlight direct control active.\n");
	return 0;
}

static void __exit clevo_keys_exit(void)
{
	cancel_work_sync(&evnt_work);
	wmi_driver_unregister(&clevo_wmi_driver);
	input_unregister_device(clevo_input);
	pr_info(DRV_NAME ": unloaded\n");
}

module_init(clevo_keys_init);
module_exit(clevo_keys_exit);
