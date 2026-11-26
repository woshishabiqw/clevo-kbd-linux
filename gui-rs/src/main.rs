// Clevo 键盘背光控制面板 - Rust + GTK3 FFI + Unix socket
// 通过 /run/clevo-kbd/control.sock 与守护进程通信，无需 root。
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
    fn gtk_widget_queue_draw(w: *mut c_void);

    fn gtk_box_new(orientation: c_int, spacing: c_int) -> *mut c_void;
    fn gtk_box_pack_start(b: *mut c_void, child: *mut c_void, expand: c_int, fill: c_int, pad: u32);

    fn gtk_label_new(text: *const c_char) -> *mut c_void;
    fn gtk_label_set_text(l: *mut c_void, text: *const c_char);

    fn gtk_button_new_with_label(text: *const c_char) -> *mut c_void;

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
}

const ORIENT_V: c_int = 1;
const ORIENT_H: c_int = 0;
const WIN_POS_CENTER: c_int = 1;
const WIN_TOPLEVEL: c_int = 0;

// ---------- socket 调用 ----------
fn sock_raw(req: &str) -> Result<String, String> {
    let mut s = UnixStream::connect(SOCK).map_err(|e| format!("连接守护进程失败: {e}"))?;
    s.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    let mut buf = [0u8; 1024];
    let n = s.read(&mut buf).map_err(|e| e.to_string())?;
    Ok(String::from_utf8_lossy(&buf[..n]).trim().to_string())
}

fn call(action: &str, level: Option<i32>) -> Result<(i32, bool), String> {
    let req = match level {
        Some(l) => format!("{{\"action\":\"{action}\",\"level\":{l}}}"),
        None => format!("{{\"action\":\"{action}\"}}"),
    };
    let resp = sock_raw(&req)?;
    // 极简解析：取 level / on
    let level_val = resp
        .split("\"level\":")
        .nth(1)
        .and_then(|s| s.split(|c: char| c == ',' || c == '}').next())
        .and_then(|s| s.trim().parse::<i32>().ok())
        .unwrap_or(-1);
    let on = resp.contains("\"on\":true") || resp.contains("\"on\": true");
    if resp.contains("\"ok\":true") || resp.contains("\"ok\": true") {
        Ok((level_val, on))
    } else {
        Err(resp)
    }
}

fn status_text(level: i32, on: bool) -> String {
    if level < 0 {
        return "无法读取状态".to_string();
    }
    if !on {
        return format!("状态: 已关闭（记忆亮度 {level}/9）");
    }
    format!("状态: 开启，亮度 {level}/9 （0 最亮 → 9 最暗）")
}

// ---------- GTK 回调 ----------
static mut STATUS_LABEL: *mut c_void = ptr::null_mut();

unsafe fn set_status(text: &str) {
    if !STATUS_LABEL.is_null() {
        if let Ok(c) = CString::new(text) {
            gtk_label_set_text(STATUS_LABEL, c.as_ptr());
        }
    }
}

unsafe extern "C" fn on_destroy(_w: *mut c_void, _d: *mut c_void) {
    gtk_main_quit();
}

unsafe extern "C" fn on_scale(scale: *mut c_void, _d: *mut c_void) {
    let v = gtk_range_get_value(scale) as i32;
    match call("set_level", Some(v)) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("设置失败: {e}")),
    }
}

unsafe extern "C" fn on_on(_b: *mut c_void, _d: *mut c_void) {
    match call("on", None) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("失败: {e}")),
    }
}

unsafe extern "C" fn on_off(_b: *mut c_void, _d: *mut c_void) {
    match call("off", None) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("失败: {e}")),
    }
}

unsafe extern "C" fn on_up(_b: *mut c_void, _d: *mut c_void) {
    match call("brighten", None) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("失败: {e}")),
    }
}

unsafe extern "C" fn on_down(_b: *mut c_void, _d: *mut c_void) {
    match call("dim", None) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("失败: {e}")),
    }
}

unsafe extern "C" fn on_refresh(_b: *mut c_void, _d: *mut c_void) {
    match call("status", None) {
        Ok((lv, on)) => set_status(&status_text(lv, on)),
        Err(e) => set_status(&format!("刷新失败: {e}")),
    }
}

fn cstr(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}

unsafe fn add_label(b: *mut c_void, text: &str) -> *mut c_void {
    let c = cstr(text);
    let l = gtk_label_new(c.as_ptr());
    gtk_box_pack_start(b, l, 0, 0, 4);
    l
}

unsafe fn add_button(
    b: *mut c_void,
    text: &str,
    cb: unsafe extern "C" fn(*mut c_void, *mut c_void),
) -> *mut c_void {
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
        gtk_window_set_default_size(win, 380, 300);
        gtk_window_set_position(win, WIN_POS_CENTER);
        g_signal_connect_data(
            win,
            b"destroy\0".as_ptr() as *const c_char,
            Some(on_destroy),
            ptr::null_mut(),
            ptr::null_mut(),
            0,
        );

        let vbox = gtk_box_new(ORIENT_V, 8);

        add_label(vbox, "🎹 Clevo / 神舟 键盘背光");

        // 状态
        let st = cstr("状态: 正在读取…");
        let lbl = gtk_label_new(st.as_ptr());
        STATUS_LABEL = lbl;
        gtk_box_pack_start(vbox, lbl, 0, 0, 6);

        // 亮度滑块
        add_label(vbox, "亮度（0 最亮 → 9 最暗）");
        let scale = gtk_scale_new_with_range(ORIENT_H, 0.0, 9.0, 1.0);
        if let Ok((lv, on)) = call("status", None) {
            if lv >= 0 {
                gtk_range_set_value(scale, lv as f64);
                set_status(&status_text(lv, on));
            }
        }
        g_signal_connect_data(
            scale,
            b"value-changed\0".as_ptr() as *const c_char,
            Some(on_scale),
            ptr::null_mut(),
            ptr::null_mut(),
            0,
        );
        gtk_box_pack_start(vbox, scale, 0, 1, 6);

        // 按钮行
        let row1 = gtk_box_new(ORIENT_H, 8);
        add_button(row1, "开灯", on_on);
        add_button(row1, "关灯", on_off);
        gtk_box_pack_start(vbox, row1, 0, 0, 4);

        let row2 = gtk_box_new(ORIENT_H, 8);
        add_button(row2, "亮一点", on_up);
        add_button(row2, "暗一点", on_down);
        gtk_box_pack_start(vbox, row2, 0, 0, 4);

        add_button(vbox, "刷新状态", on_refresh);

        add_label(vbox, "Fn 键：- 变暗  + 变亮  * 开关");

        gtk_container_add(win, vbox);
        gtk_widget_show_all(win);
        let _ = gtk_widget_queue_draw(win);
        gtk_main();
    }
}
