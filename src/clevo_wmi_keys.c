// SPDX-License-Identifier: GPL-2.0-only
/*
 * clevo-wmi-keys - 把 Clevo/神舟 Fn 热键 WMI 事件转成 Linux 输入按键
 *
 * 机制:
 *   Fn 键 -> EC _Q50 -> NEVT(code) -> WMI.EVNT=code + Notify(WMI,0xD0)
 *   本模块绑定 ABBC0F6B，收到 notify 后用 workqueue 读 EVNT，
 *   查表映射成 Linux keycode，通过 input 子系统上报。
 *
 * 键码映射基于 Clevo/Insyde 标准热键码，可在 keymap 表里调整。
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/wmi.h>
#include <linux/acpi.h>
#include <linux/workqueue.h>
#include <linux/mutex.h>
#include <linux/input.h>

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Clevo/Hasee Fn hotkeys -> Linux input keys");

#define CLEVO_HOTKEY_GUID "ABBC0F6B-8EA1-11D1-00A0-C90629100000"
#define DRV_NAME "clevo-wmi-keys"

/* Clevo 热键码 -> Linux 按键映射（实测可调整） */
static const struct {
	u16 clevo_code;
	u16 linux_key;
	const char *name;
} keymap[] = {
	{ 0x74, KEY_VOLUMEDOWN,        "Volume Down" },
	{ 0x75, KEY_VOLUMEUP,          "Volume Up" },
	{ 0x7B, KEY_MUTE,              "Mute" },
	{ 0x81, KEY_KBDILLUMUP,       "KbdLight Up" },
	{ 0x83, KEY_KBDILLUMDOWN,     "KbdLight Down" },
	{ 0x82, KEY_KBDILLUMTOGGLE,   "KbdLight Toggle" },
	{ 0x7F, KEY_SLEEP,             "Sleep" },
	{ 0x89, KEY_WLAN,              "Wireless Toggle" },
	{ 0x8A, KEY_BLUETOOTH,         "Bluetooth Toggle" },
	{ 0x8B, KEY_TOUCHPAD_TOGGLE,   "Touchpad Toggle" },
	{ 0x8C, KEY_CAMERA,            "Camera" },
	{ 0x8D, KEY_MUTE,              "Mic Mute" },
	{ 0x8E, KEY_VOLUMEUP,          "Volume Up Alt" },
	{ 0x9E, KEY_PROG1,             "Performance Mode" },
	{ 0x9F, KEY_KBDILLUMTOGGLE,   "KbdLight Toggle2" },
	{ 0x9B, KEY_PROG3,             "Program Key 3" },
	{ 0x95, KEY_PROG4,             "Program Key 4" },
	{ 0x9C, KEY_HELP,              "Help" },
	{ 0x84, KEY_CONFIG,            "Config" },
	{ 0x86, KEY_PROG1,             "Program Key" },
	{ 0x70, KEY_SLEEP,             "Sleep 2" },
};

static struct input_dev *clevo_input;
static DEFINE_MUTEX(evnt_lock);
static u32 last_evnt;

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

/* 上报按键 */
static void report_key(u16 keycode)
{
	input_report_key(clevo_input, keycode, 1);
	input_sync(clevo_input);
	input_report_key(clevo_input, keycode, 0);
	input_sync(clevo_input);
}

/* workqueue: 读 EVNT 并上报 */
static void evnt_work_fn(struct work_struct *work)
{
	u32 evnt;
	int i;

	mutex_lock(&evnt_lock);
	evnt = read_evnt();
	if (evnt == 0 || evnt == 0xffffffff || evnt == last_evnt) {
		mutex_unlock(&evnt_lock);
		return;
	}
	last_evnt = evnt;

	for (i = 0; i < ARRAY_SIZE(keymap); i++) {
		if (keymap[i].clevo_code == evnt) {
			pr_info(DRV_NAME ": KEY 0x%04x -> KEY_%s (%s)\n",
				evnt, keymap[i].name, keymap[i].name);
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

	/* 创建 input 设备 */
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

	ret = wmi_driver_register(&clevo_wmi_driver);
	if (ret) {
		input_unregister_device(clevo_input);
		return ret;
	}

	pr_info(DRV_NAME ": loaded. Press Fn keys - they should now work.\n");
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
