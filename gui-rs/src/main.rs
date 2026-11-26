// Clevo 键盘背光控制面板 - Rust + GTK3 FFI + Unix socket
// 通过 /run/clevo-kbd/control.sock 与守护进程通信，无需 root、免密启动。
// 亮度约定: 0 = 最暗, 9 = 最亮（与 Fn 键同步）
#![allow(unsafe_op_in_unsafe_fn)]

use std::ffi::CString;
use std::io::{Read, Write};
use std::os::raw::{c_char, c_double, c_int, c_void, c_ulong};
use std::os::unix::net::UnixStream;
use std::ptr;

const SOCK: &str = "/run/clevo-kbd/control.sock";

unsafe extern "C" {
    fn gtk_init(argc: *mut c_int, argv: *mut *mut c_char);
    fn gtk_main();
    fn gtk_main_quit();

    fn gtk_window_new(t: c_int) -> *mut c_void;
    fn gtk_window_set_title(w: *mut c_void, title: *const c_char);
    fn gtk_window_set_default_size(w: *mut c_void, x: c_int, y: c_int);
    fn gtk_window_set_position(w: *mut c_void, pos: c_int);
    fn gtk_container_add(c: *mut c_void, w: *mut c_void);
    fn gtk_widget_show_all(w: *mut c_void);

    fn gtk_box_new(orientation: c_int, spacing: c_int) -> *mut c_void;
    fn gtk_box_pack_start(b: *mut c_void, child: *mut c_void, expand: c_int, fill: c_int, pad: u32);

    fn gtk_label_new(text: *const c_char) -> *mut c_void;
    fn gtk_label_set_text(l: *mut c_void, text: *const c_char);

    fn gtk_button_new_with_label(text: *const c_char) -> *mut c_void;
    fn gtk_check_button_new_with_label(text: *const c_char) -> *mut c_void;
    fn gtk_spin_button_new_with_range(min: c_double, max: c_double, step: c_double) -> *mut c_void;
    fn gtk_spin_button_get_value_as_int(spin: *mut c_void) -> c_int;
    fn gtk_spin_button_set_value(spin: *mut c_void, value: c_double);
    fn gtk_color_button_new() -> *mut c_void;
    fn gtk_color_button_get_color(btn: *mut c_void, color: *mut c_void);
    fn gtk_color_button_set_color(btn: *mut c_void, color: *const c_void);
    fn gtk_widget_set_sensitive(w: *mut c_void, sensitive: c_int);
    fn gtk_combo_box_text_new() -> *mut c_void;
    fn gtk_combo_box_text_append_text(c: *mut c_void, text: *const c_char);
    fn gtk_combo_box_get_active(c: *mut c_void) -> c_int;
    fn gtk_combo_box_set_active(c: *mut c_void, index: c_int);
    fn gtk_toggle_button_get_active(b: *mut c_void) -> c_int;
    fn gtk_toggle_button_set_active(b: *mut c_void, active: c_int);

    fn gtk_scale_new_with_range(orientation: c_int, min: c_double, max: c_double, step: c_double) -> *mut c_void;
    fn gtk_range_get_value(r: *mut c_void) -> c_double;
    fn gtk_range_set_value(r: *mut c_void, v: c_double);

    fn g_signal_connect_data(
        instance: *mut c_void,
        signal: *const c_char,
        handler: Option<unsafe extern "C" fn(*mut c_void, *mut c_void)>,
        data: *mut c_void,
        destroy_data: *mut c_void,
        flags: c_int,
    ) -> c_ulong;

    // glib 定时器
    fn g_timeout_add(interval: u32, func: Option<unsafe extern "C" fn(*mut c_void) -> c_int>, data: *mut c_void) -> u32;
}

const ORIENT_V: c_int = 1;
const ORIENT_H: c_int = 0;
const WIN_POS_CENTER: c_int = 1;
const WIN_TOPLEVEL: c_int = 0;

// ---------------- socket ----------------
#[derive(Default, Clone)]
struct Status {
    ok: bool,
    level: i32,
    on: bool,
    idle_dim: bool,
    timeout: i32,
    rgb: bool,
}

fn parse_status(resp: &str) -> Status {
    fn get_i(s: &str, key: &str) -> Option<i32> {
        s.split(&format!("\"{key}\":"))
            .nth(1)
            .and_then(|x| x.split(|c: char| c == ',' || c == '}').next())
            .and_then(|x| x.trim().parse::<i32>().ok())
    }
    fn get_b(s: &str, key: &str) -> bool {
        s.contains(&format!("\"{key}\":true")) || s.contains(&format!("\"{key}\": true"))
    }
    Status {
        ok: get_b(resp, "ok"),
        level: get_i(resp, "level").unwrap_or(-1),
        on: get_b(resp, "on"),
        idle_dim: get_b(resp, "idle_dim"),
        timeout: get_i(resp, "idle_timeout_s").unwrap_or(20),
        rgb: get_b(resp, "rgb"),
    }
}

fn send(req: &str) -> Option<Status> {
    let mut s = UnixStream::connect(SOCK).ok()?;
    s.write_all(req.as_bytes()).ok()?;
    let mut buf = [0u8; 1024];
    let n = s.read(&mut buf).ok()?;
    Some(parse_status(&String::from_utf8_lossy(&buf[..n])))
}

// ---------------- 全局控件 ----------------
static mut SLIDER: *mut c_void = ptr::null_mut();
static mut LABEL: *mut c_void = ptr::null_mut();
static mut CHECK: *mut c_void = ptr::null_mut();
static mut SPIN: *mut c_void = ptr::null_mut();
static mut ZONE: *mut c_void = ptr::null_mut();
static mut UPDATING: bool = false;

unsafe fn set_label(text: &str) {
    if !LABEL.is_null() {
        if let Ok(c) = CString::new(text) {
            gtk_label_set_text(LABEL, c.as_ptr());
        }
    }
}

fn status_text(st: &Status) -> String {
    if !st.ok {
        return "无法连接守护进程（服务未运行？）".to_string();
    }
    let state = if st.on { "开" } else { "关" };
    let idle = if st.idle_dim { "省电模式:开" } else { "省电模式:关" };
    format!("状态: {state} | 亮度 {}/9（{}） | {}", st.level,
            if st.level == 0 { "最暗" } else if st.level == 9 { "最亮" } else { "中等" }, idle)
}

// ---------------- 回调 ----------------
unsafe extern "C" fn on_destroy(_w: *mut c_void, _d: *mut c_void) {
    gtk_main_quit();
}

unsafe extern "C" fn on_scale(scale: *mut c_void, _d: *mut c_void) {
    if UPDATING {
        return;
    }
    let v = gtk_range_get_value(scale) as i32;
    if let Some(st) = send(&format!("{{\"action\":\"set_level\",\"level\":{v}}}")) {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_on(_b: *mut c_void, _d: *mut c_void) {
    if let Some(st) = send("{\"action\":\"on\"}") {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_off(_b: *mut c_void, _d: *mut c_void) {
    if let Some(st) = send("{\"action\":\"off\"}") {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_up(_b: *mut c_void, _d: *mut c_void) {
    if let Some(st) = send("{\"action\":\"brighten\"}") {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_down(_b: *mut c_void, _d: *mut c_void) {
    if let Some(st) = send("{\"action\":\"dim\"}") {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_idle_toggle(btn: *mut c_void, _d: *mut c_void) {
    let enabled = gtk_toggle_button_get_active(btn) != 0;
    if let Some(st) = send(&format!("{{\"action\":\"idle_dim\",\"enabled\":{enabled}}}")) {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_timeout_changed(spin: *mut c_void, _d: *mut c_void) {
    if UPDATING {
        return;
    }
    let v = gtk_spin_button_get_value_as_int(spin);
    if let Some(st) = send(&format!("{{\"action\":\"set_config\",\"key\":\"idle_timeout_s\",\"value\":{v}}}")) {
        set_label(&status_text(&st));
    }
}

// 预设色板 (名称, R, G, B)
static PRESETS: [(&str, i32, i32, i32); 12] = [
    ("红", 255, 0, 0),
    ("橙", 255, 96, 0),
    ("黄", 255, 200, 0),
    ("绿", 0, 255, 0),
    ("青", 0, 255, 180),
    ("蓝", 0, 80, 255),
    ("靛", 60, 0, 255),
    ("紫", 160, 0, 255),
    ("粉", 255, 0, 160),
    ("白", 255, 255, 255),
    ("暖白", 255, 220, 160),
    ("关灯色", 0, 0, 0),
];

unsafe fn current_zone() -> i32 {
    if ZONE.is_null() { return 1; }
    match gtk_combo_box_get_active(ZONE) {
        0 => 1, // 全部
        1 => 2, // 左
        2 => 3, // 中
        3 => 4, // 右
        4 => 8, // Logo/灯条
        _ => 1,
    }
}

unsafe extern "C" fn on_preset(_btn: *mut c_void, data: *mut c_void) {
    let idx = data as usize;
    if idx >= PRESETS.len() { return; }
    let (name, r, g, b) = PRESETS[idx];
    let zone = current_zone();
    if let Some(st) = send(&format!(
        "{{\"action\":\"set_color\",\"r\":{r},\"g\":{g},\"b\":{b},\"zone\":{zone}}}"
    )) {
        set_label(&status_text(&st));
        let _ = name;
    }
}

unsafe extern "C" fn on_color(btn: *mut c_void, _d: *mut c_void) {
    // GdkRGBA: red, green, blue, alpha (f32 x4)
    let mut rgba = [0.0f32; 4];
    gtk_color_button_get_color(btn, rgba.as_mut_ptr() as *mut c_void);
    let r = (rgba[0] * 255.0).round() as i32;
    let g = (rgba[1] * 255.0).round() as i32;
    let b = (rgba[2] * 255.0).round() as i32;
    let zone = current_zone();
    if let Some(st) = send(&format!(
        "{{\"action\":\"set_color\",\"r\":{r},\"g\":{g},\"b\":{b},\"zone\":{zone}}}"
    )) {
        set_label(&status_text(&st));
    }
}

unsafe extern "C" fn on_reset(_b: *mut c_void, _d: *mut c_void) {
    if let Some(st) = send("{\"action\":\"reset_config\"}") {
        UPDATING = true;
        if !SLIDER.is_null() {
            gtk_range_set_value(SLIDER, st.level as f64);
        }
        if !CHECK.is_null() {
            gtk_toggle_button_set_active(CHECK, if st.idle_dim { 1 } else { 0 });
        }
        if !SPIN.is_null() {
            gtk_spin_button_set_value(SPIN, st.timeout as f64);
        }
        UPDATING = false;
        set_label(&status_text(&st));
    }
}

// 定时同步：读取守护进程状态刷新 UI（实现与 Fn 键同步）
unsafe extern "C" fn poll_status(_d: *mut c_void) -> c_int {
    if let Some(st) = send("{\"action\":\"status\"}") {
        UPDATING = true;
        if !SLIDER.is_null() && st.level >= 0 {
            gtk_range_set_value(SLIDER, st.level as f64);
        }
        if !CHECK.is_null() {
            gtk_toggle_button_set_active(CHECK, if st.idle_dim { 1 } else { 0 });
        }
        if !SPIN.is_null() && st.timeout > 0 {
            gtk_spin_button_set_value(SPIN, st.timeout as f64);
        }
        set_label(&status_text(&st));
        UPDATING = false;
    }
    1 // 继续轮询
}

// ---------------- 构建 UI ----------------
fn cstr(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}

unsafe fn add_label(b: *mut c_void, text: &str) -> *mut c_void {
    let c = cstr(text);
    let l = gtk_label_new(c.as_ptr());
    gtk_box_pack_start(b, l, 0, 0, 4);
    l
}

unsafe fn add_button(b: *mut c_void, text: &str, cb: unsafe extern "C" fn(*mut c_void, *mut c_void)) -> *mut c_void {
    let c = cstr(text);
    let btn = gtk_button_new_with_label(c.as_ptr());
    g_signal_connect_data(btn, b"clicked\0".as_ptr() as *const c_char, Some(cb), ptr::null_mut(), ptr::null_mut(), 0);
    gtk_box_pack_start(b, btn, 0, 0, 4);
    btn
}

fn main() {
    unsafe {
        gtk_init(ptr::null_mut(), ptr::null_mut());

        let win = gtk_window_new(WIN_TOPLEVEL);
        let t = cstr("键盘背光控制");
        gtk_window_set_title(win, t.as_ptr());
        gtk_window_set_default_size(win, 460, 560);
        gtk_window_set_position(win, WIN_POS_CENTER);
        g_signal_connect_data(win, b"destroy\0".as_ptr() as *const c_char, Some(on_destroy), ptr::null_mut(), ptr::null_mut(), 0);

        let vbox = gtk_box_new(ORIENT_V, 8);
        add_label(vbox, "🎹 Clevo / 神舟 键盘背光");

        let st0 = cstr("正在连接守护进程…");
        let lbl = gtk_label_new(st0.as_ptr());
        LABEL = lbl;
        gtk_box_pack_start(vbox, lbl, 0, 0, 6);

        add_label(vbox, "亮度（0 = 最暗 → 9 = 最亮）");
        let scale = gtk_scale_new_with_range(ORIENT_H, 0.0, 9.0, 1.0);
        SLIDER = scale;
        // 初始值从守护进程读
        if let Some(st) = send("{\"action\":\"status\"}") {
            UPDATING = true;
            gtk_range_set_value(scale, st.level as f64);
            UPDATING = false;
            set_label(&status_text(&st));
        }
        g_signal_connect_data(scale, b"value-changed\0".as_ptr() as *const c_char, Some(on_scale), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(vbox, scale, 0, 1, 6);

        let row1 = gtk_box_new(ORIENT_H, 8);
        add_button(row1, "开灯", on_on);
        add_button(row1, "关灯", on_off);
        gtk_box_pack_start(vbox, row1, 0, 0, 4);

        let row2 = gtk_box_new(ORIENT_H, 8);
        add_button(row2, "亮一点", on_up);
        add_button(row2, "暗一点", on_down);
        gtk_box_pack_start(vbox, row2, 0, 0, 4);

        // 省电模式开关
        let chk_text = cstr("省电模式（空闲 5 秒渐暗，有输入恢复）");
        let chk = gtk_check_button_new_with_label(chk_text.as_ptr());
        CHECK = chk;
        if let Some(st) = send("{\"action\":\"status\"}") {
            UPDATING = true;
            gtk_toggle_button_set_active(chk, if st.idle_dim { 1 } else { 0 });
            UPDATING = false;
        }
        g_signal_connect_data(chk, b"toggled\0".as_ptr() as *const c_char, Some(on_idle_toggle), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(vbox, chk, 0, 0, 8);

        // 省电超时设置
        let row3 = gtk_box_new(ORIENT_H, 8);
        let lab = cstr("空闲超时(秒):");
        let l3 = gtk_label_new(lab.as_ptr());
        gtk_box_pack_start(row3, l3, 0, 0, 4);
        let spin = gtk_spin_button_new_with_range(1.0, 600.0, 1.0);
        SPIN = spin;
        if let Some(st) = send("{\"action\":\"status\"}") {
            UPDATING = true;
            gtk_spin_button_set_value(spin, st.timeout as f64);
            UPDATING = false;
        }
        g_signal_connect_data(spin, b"value-changed\0".as_ptr() as *const c_char, Some(on_timeout_changed), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(row3, spin, 0, 0, 4);
        gtk_box_pack_start(vbox, row3, 0, 0, 4);

        // ===== 颜色区 =====
        add_label(vbox, "── 键盘颜色 ──");

        // 区域选择
        let rowz = gtk_box_new(ORIENT_H, 8);
        let lz = cstr("作用区域:");
        let lz_lbl = gtk_label_new(lz.as_ptr());
        gtk_box_pack_start(rowz, lz_lbl, 0, 0, 4);
        let combo = gtk_combo_box_text_new();
        for z in ["全部", "左区", "中区", "右区", "Logo/灯条"] {
            let zc = cstr(z);
            gtk_combo_box_text_append_text(combo, zc.as_ptr());
        }
        gtk_combo_box_set_active(combo, 0);
        ZONE = combo;
        gtk_box_pack_start(rowz, combo, 0, 0, 4);
        gtk_box_pack_start(vbox, rowz, 0, 0, 4);

        // 预设色板（两行）
        let mut row = gtk_box_new(ORIENT_H, 4);
        for (i, p) in PRESETS.iter().enumerate() {
            let label = cstr(p.0);
            let btn = gtk_button_new_with_label(label.as_ptr());
            g_signal_connect_data(btn, b"clicked\0".as_ptr() as *const c_char,
                                  Some(on_preset), i as *mut c_void, ptr::null_mut(), 0);
            gtk_box_pack_start(row, btn, 1, 1, 2);
            if i == 5 {
                gtk_box_pack_start(vbox, row, 0, 0, 2);
                row = gtk_box_new(ORIENT_H, 4);
            }
        }
        gtk_box_pack_start(vbox, row, 0, 0, 2);

        // 自定义取色
        let rowc = gtk_box_new(ORIENT_H, 8);
        let lc = cstr("自定义颜色:");
        let l4 = gtk_label_new(lc.as_ptr());
        gtk_box_pack_start(rowc, l4, 0, 0, 4);
        let cbtn = gtk_color_button_new();
        let white: [f32; 4] = [1.0, 1.0, 1.0, 1.0];
        gtk_color_button_set_color(cbtn, white.as_ptr() as *const c_void);
        g_signal_connect_data(cbtn, b"color-set\0".as_ptr() as *const c_char,
                              Some(on_color), ptr::null_mut(), ptr::null_mut(), 0);
        gtk_box_pack_start(rowc, cbtn, 0, 0, 4);
        gtk_box_pack_start(vbox, rowc, 0, 0, 4);

        add_button(vbox, "恢复默认设置", on_reset);

        add_label(vbox, "Fn 键：- 变暗   + 变亮   * 开关");

        gtk_container_add(win, vbox);
        gtk_widget_show_all(win);

        // 每 700ms 同步一次状态
        g_timeout_add(150, Some(poll_status), ptr::null_mut());

        gtk_main();
    }
}
