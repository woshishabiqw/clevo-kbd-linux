#![allow(unsafe_op_in_unsafe_fn)]
// Clevo 键盘背光控制面板 - Rust + GTK3 FFI
// 纯标准库，通过 FFI 调用系统 libgtk-3.so.0，无需 dev 包或第三方 crate

use std::ffi::CString;
use std::fs;
use std::os::raw::{c_char, c_double, c_int, c_void, c_ulong};
use std::ptr;

const ACPI_CALL: &str = "/proc/acpi/call";

// ===== GTK FFI 声明 =====
unsafe extern "C" {
    // 初始化/主循环
    fn gtk_init(argc: *mut c_int, argv: *mut *mut c_char);
    fn gtk_main();
    fn gtk_main_quit();

    // 窗口
    fn gtk_window_new(t: c_int) -> *mut c_void;
    fn gtk_window_set_title(w: *mut c_void, title: *const c_char);
    fn gtk_window_set_default_size(w: *mut c_void, x: c_int, y: c_int);
    fn gtk_window_set_position(w: *mut c_void, pos: c_int);
    fn gtk_container_add(c: *mut c_void, w: *mut c_void);
    fn gtk_widget_show_all(w: *mut c_void);

    // 布局容器 (GtkBox)
    fn gtk_box_new(orientation: c_int, spacing: c_int) -> *mut c_void;
    fn gtk_box_pack_start(b: *mut c_void, child: *mut c_void, expand: c_int, fill: c_int, pad: u32);

    // 标签
    fn gtk_label_new(text: *const c_char) -> *mut c_void;

    // 按钮
    fn gtk_button_new_with_label(text: *const c_char) -> *mut c_void;

    // 滑块 (GtkScale)
    fn gtk_scale_new_with_range(orientation: c_int, min: c_double, max: c_double, step: c_double) -> *mut c_void;
    fn gtk_range_get_value(r: *mut c_void) -> c_double;
    fn gtk_range_set_value(r: *mut c_void, v: c_double);

    // 信号连接
    fn g_signal_connect_data(
        instance: *mut c_void,
        signal: *const c_char,
        handler: Option<unsafe extern "C" fn(*mut c_void, *mut c_void)>,
        data: *mut c_void,
        destroy_data: *mut c_void,
        flags: c_int,
    ) -> c_ulong;

    // 颜色按钮
    fn gtk_color_button_new() -> *mut c_void;
    fn gtk_color_button_get_color(b: *mut c_void, color: *mut c_void);
    // GdkRGBA 结构: red, green, blue, alpha (f32 x4)

    // 杂项
}

// GTK 常量
const GTK_ORIENTATION_VERTICAL: c_int = 1;
const GTK_ORIENTATION_HORIZONTAL: c_int = 0;
const GTK_WIN_POS_CENTER: c_int = 1;
const GTK_WINDOW_TOPLEVEL: c_int = 0;

// ===== ACPI 控制 =====
fn acpi_call(cmd: &str) -> String {
    if !std::path::Path::new(ACPI_CALL).exists() {
        return "错误: acpi_call 未加载".to_string();
    }
    let mut f = match fs::OpenOptions::new().write(true).open(ACPI_CALL) {
        Ok(f) => f,
        Err(e) => return format!("错误: {}", e),
    };
    use std::io::Write;
    if let Err(e) = f.write_all(cmd.as_bytes()) {
        return format!("错误: {}", e);
    }
    match fs::read(ACPI_CALL) {
        Ok(b) => {
            let s = String::from_utf8_lossy(&b);
            s.split('\0').next().unwrap_or("").trim().to_string()
        }
        Err(e) => format!("读取失败: {}", e),
    }
}

/// 设置亮度 level 0-9, >=10 关闭
fn set_brightness(level: i32) -> String {
    let args = (0x0D_u32 << 28) | ((level as u32 & 0x0F) << 12);
    acpi_call(&format!("\\_SB.WMI.SCMD 0x00 0x67 0x{:08x}", args))
}

/// 设置模式
fn set_mode(mode: u32) -> String {
    let args = (mode << 28) | (0x03 << 12);
    acpi_call(&format!("\\_SB.WMI.SCMD 0x00 0x67 0x{:08x}", args))
}

/// 设置颜色 RGB
fn set_color(r: u8, g: u8, b: u8) -> String {
    let args = (0x0F_u32 << 28) | (0x06 << 24) | ((r as u32) << 16) | ((g as u32) << 8) | b as u32;
    acpi_call(&format!("\\_SB.WMI.SCMD 0x00 0x67 0x{:08x}", args))
}

/// 保存亮度到状态文件
fn save_level(level: i32) {
    let _ = fs::write("/tmp/kbdctl_level", level.to_string());
}

// ===== GTK 回调 =====
unsafe extern "C" fn on_destroy(_w: *mut c_void, _d: *mut c_void) {
    gtk_main_quit();
}

unsafe extern "C" fn on_brightness_changed(scale: *mut c_void, _d: *mut c_void) {
    let val = gtk_range_get_value(scale);
    let level = val as i32;
    set_brightness(level);
    save_level(level);
}

unsafe extern "C" fn on_off(_btn: *mut c_void, _d: *mut c_void) {
    // 关灯不覆盖记忆亮度，这样"开灯"能恢复到之前的档位
    set_brightness(10);
}

unsafe extern "C" fn on_on(_btn: *mut c_void, _d: *mut c_void) {
    let level = fs::read_to_string("/tmp/kbdctl_level")
        .ok().and_then(|s| s.trim().parse::<i32>().ok())
        .filter(|x| *x >= 0 && *x < 10).unwrap_or(3);
    set_brightness(level);
}

unsafe extern "C" fn on_mode(btn: *mut c_void, data: *mut c_void) {
    let mode = data as u32;
    set_mode(mode);
    let _ = btn;
}

unsafe extern "C" fn on_color(btn: *mut c_void, _d: *mut c_void) {
    // GdkRGBA: 4 个 f32
    let mut rgba = [0.0f32; 4];
    gtk_color_button_get_color(btn, rgba.as_mut_ptr() as *mut c_void);
    let r = (rgba[0] * 255.0) as u8;
    let g = (rgba[1] * 255.0) as u8;
    let b = (rgba[2] * 255.0) as u8;
    set_color(r, g, b);
}

unsafe extern "C" fn on_about(_btn: *mut c_void, _d: *mut c_void) {
    // 关于信息直接打印到终端，避免 GTK variadic 调用的 unsafe 警告
    println!("Clevo/Hasee 键盘背光控制 - Rust + GTK 面板 (ACPI SCMD 0x67)");
}

// ===== 辅助函数 =====
unsafe fn cstr(s: &str) -> CString { CString::new(s).unwrap() }

unsafe fn add_label(box_: *mut c_void, text: &str) -> *mut c_void {
    let s = cstr(text);
    let l = gtk_label_new(s.as_ptr());
    gtk_box_pack_start(box_, l, 0, 0, 4);
    l
}

unsafe fn add_button(box_: *mut c_void, text: &str, cb: unsafe extern "C" fn(*mut c_void, *mut c_void), data: *mut c_void) -> *mut c_void {
    let s = cstr(text);
    let b = gtk_button_new_with_label(s.as_ptr());
    g_signal_connect_data(b, b"clicked\0".as_ptr() as *const c_char, Some(cb), data, ptr::null_mut(), 0);
    gtk_box_pack_start(box_, b, 0, 0, 4);
    b
}

fn main() {
    unsafe {
        gtk_init(ptr::null_mut(), ptr::null_mut());

        // 主窗口
        let window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
        let title = cstr("键盘背光控制");
        gtk_window_set_title(window, title.as_ptr());
        gtk_window_set_default_size(window, 380, 520);
        gtk_window_set_position(window, GTK_WIN_POS_CENTER);
        g_signal_connect_data(window, b"destroy\0".as_ptr() as *const c_char, Some(on_destroy), ptr::null_mut(), ptr::null_mut(), 0);

        // 主垂直容器
        let vbox = gtk_box_new(GTK_ORIENTATION_VERTICAL, 8);

        // 标题
        add_label(vbox, "🎹 Clevo / 神舟 键盘背光控制");

        // ===== 亮度区 =====
        add_label(vbox, "── 亮度 (0最亮 → 9最暗) ──");
        let scale = gtk_scale_new_with_range(GTK_ORIENTATION_HORIZONTAL, 0.0, 9.0, 1.0);
        let saved = fs::read_to_string("/tmp/kbdctl_level")
            .ok().and_then(|s| s.trim().parse::<f64>().ok())
            .filter(|x| *x <= 9.0).unwrap_or(3.0);
        gtk_range_set_value(scale, saved);
        g_signal_connect_data(scale, b"value-changed\0".as_ptr() as *const c_char, Some(on_brightness_changed), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(vbox, scale, 0, 1, 4);

        // 开关按钮行
        let hbox1 = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 8);
        add_button(hbox1, "开灯", on_on, ptr::null_mut());
        add_button(hbox1, "关灯", on_off, ptr::null_mut());
        gtk_box_pack_start(vbox, hbox1, 0, 0, 4);

        // ===== 模式区 =====
        add_label(vbox, "── 灯效模式 (需实测哪些有效) ──");
        let modes = [
            ("静态", 0x0Du32), ("关闭", 0x0Cu32), ("模式1", 0x07u32),
            ("模式2", 0x08u32), ("模式3", 0x09u32), ("速度", 0x0Eu32),
        ];
        let mut hbox_mode = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 4);
        for (i, (name, mode)) in modes.iter().enumerate() {
            add_button(hbox_mode, name, on_mode, *mode as usize as *mut c_void);
            if i == 2 {
                gtk_box_pack_start(vbox, hbox_mode, 0, 0, 2);
                hbox_mode = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 4);
            }
        }
        gtk_box_pack_start(vbox, hbox_mode, 0, 0, 2);

        // ===== 颜色区 =====
        add_label(vbox, "── 颜色 (需硬件支持 RGB) ──");
        let color_btn = gtk_color_button_new();
        g_signal_connect_data(color_btn, b"color-set\0".as_ptr() as *const c_char, Some(on_color), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(vbox, color_btn, 0, 0, 4);

        // ===== 信息区 =====
        let info = cstr("基于 ACPI SCMD(0x67) 逆向实现\n部分灯效需硬件支持，无效请忽略");
        let il = gtk_label_new(info.as_ptr());
        gtk_box_pack_start(vbox, il, 0, 0, 8);

        add_button(vbox, "关于", on_about, ptr::null_mut());

        gtk_container_add(window, vbox);
        gtk_widget_show_all(window);
        gtk_main();
    }
}
