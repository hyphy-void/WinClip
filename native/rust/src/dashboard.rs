//! Qt Widgets layout and interaction model. All widget handles are confined
//! to the tray thread. Only the top-level windows own memory here.
use super::*;
use audio::repair::Action;
mod shared_battery;
use shared_battery::SharedBattery;
use std::{
    cell::{Cell, OnceCell, RefCell},
    ffi::{CString, c_char, c_void},
};
type Ptr = *mut c_void;
#[repr(C)]
struct Point {
    age: f64,
    rate: f64,
}
unsafe extern "C" {
    fn qt_init(icon: *const c_char);
    fn qt_destroy();
    fn qt_exec() -> i32;
    fn qt_quit();
    fn qt_dark() -> bool;
    fn qt_widget(kind: i32, name: *const c_char, text: *const c_char, event: i32) -> Ptr;
    fn qt_box(owner: Ptr, vertical: bool, gap: i32, l: i32, t: i32, r: i32, b: i32) -> Ptr;
    fn qt_add(parent: Ptr, w: Ptr, stretch: i32, align: i32);
    fn qt_layout(parent: Ptr, child: Ptr, stretch: i32);
    fn qt_page(stack: Ptr, page: Ptr);
    fn qt_menu_model(w: Ptr, model: *const c_char);
    fn qt_text(w: Ptr, s: *const c_char);
    fn qt_style(w: Ptr, s: *const c_char);
    fn qt_controls(
        w: Ptr,
        dark: bool,
        connected: bool,
        power: i32,
        muted: bool,
        volume: i32,
        paused: bool,
        ready: bool,
    );
    fn qt_options(w: Ptr, items: *const c_char, index: i32);
    fn qt_set(w: Ptr, k: *const c_char, v: i32);
    fn qt_get(w: Ptr, k: *const c_char) -> i32;
    fn qt_monitor(w: Ptr, live: bool);
    fn qt_chart(w: Ptr, p: *const Point, n: i32, rate: i32, live: bool, dark: bool);
    fn qt_fixed_size(w: Ptr, width: i32, height: i32);
    fn qt_show(w: Ptr, mode: i32);
    fn qt_delete(w: Ptr);
    #[cfg(test)]
    fn qt_hidden(w: Ptr);
    #[cfg(test)]
    fn qt_capture_choices(w: Ptr, path: *const c_char) -> bool;
    #[cfg(test)]
    fn qt_test_drag(w: Ptr, start: bool);
    #[cfg(test)]
    fn qt_test_glass(w: Ptr) -> bool;
    #[cfg(test)]
    fn qt_test_monitor(w: Ptr, live: bool) -> bool;
    #[cfg(test)]
    fn qt_test_menu(w: Ptr) -> bool;
    #[cfg(test)]
    fn qt_capture(w: Ptr, path: *const c_char) -> bool;
}
fn c(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}
#[derive(Clone, Copy)]
struct Widget(Ptr);
#[derive(Clone, Copy)]
struct Layout(Ptr);
fn widget(kind: i32, name: &str, text: &str, event: i32) -> Widget {
    Widget(unsafe { qt_widget(kind, c(name).as_ptr(), c(text).as_ptr(), event) })
}
impl Widget {
    fn set(self, k: &str, v: i32) {
        unsafe { qt_set(self.0, c(k).as_ptr(), v) }
    }
    fn get(self, k: &str) -> i32 {
        unsafe { qt_get(self.0, c(k).as_ptr()) }
    }
    fn enable(self, b: bool) {
        self.set("enabled", b as i32)
    }
    fn text(self, s: &str) {
        unsafe { qt_text(self.0, c(s).as_ptr()) }
    }
    fn options(self, items: &str, index: i32) {
        unsafe { qt_options(self.0, c(items).as_ptr(), index) }
    }
    fn layout(self, vertical: bool, gap: i32, m: [i32; 4]) -> Layout {
        Layout(unsafe { qt_box(self.0, vertical, gap, m[0], m[1], m[2], m[3]) })
    }
    fn page(self, gap: i32) -> Layout {
        let w = widget(0, "", "", 0);
        unsafe { qt_page(self.0, w.0) };
        w.layout(true, gap, [0; 4])
    }
}
impl Layout {
    fn add(self, w: Widget, stretch: i32, align: i32) -> Widget {
        unsafe { qt_add(self.0, w.0, stretch, align) };
        w
    }
    fn label(self, text: &str, name: &str) -> Widget {
        self.add(widget(2, name, text, 0), 0, 0)
    }
    fn button(self, text: &str, name: &str, event: i32) -> Widget {
        self.add(widget(3, name, text, event), 0, 0)
    }
    fn nested(self, vertical: bool, gap: i32, stretch: i32) -> Layout {
        let l = Widget(std::ptr::null_mut()).layout(vertical, gap, [0; 4]);
        unsafe { qt_layout(self.0, l.0, stretch) };
        l
    }
    fn row(self) -> Layout {
        self.nested(false, 12, 0)
    }
    fn space(self, n: i32) {
        unsafe { qt_layout(self.0, std::ptr::null_mut(), n) }
    }
    fn card(self, name: &str, stretch: i32) -> Layout {
        self.add(widget(1, name, "", 0), stretch, 0)
            .layout(true, 14, [24, 19, 24, 19])
    }
}
const NAV: i32 = 1;
const CONNECT: i32 = 2;
const MUTE: i32 = 3;
const VOLUME: i32 = 4;
const OPEN: i32 = 5;
const SAMPLE: i32 = 6;
const RATE: i32 = 7;
const APPLY: i32 = 8;
const THEME: i32 = 9;
const LOGIN: i32 = 10;
const BT: i32 = 11;
const LOG: i32 = 12;
const UNINSTALL: i32 = 13;
const UPDATE: i32 = 14;
const SETTINGS: i32 = 15;
const QUIT: i32 = 16;
const AUTO_UPDATE: i32 = 17;
const SOUND: i32 = 18;
const CALLS: i32 = 19;
const END_SHARING: i32 = 20;
const PROTECTION: i32 = 21;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Control {
    Bluetooth,
    Resume,
    Disconnect,
    Cancel,
    Busy,
}
fn playback_control(s: &Connection) -> (Control, &'static str) {
    if s.disconnect.is_some() {
        (Control::Busy, "正在断开…")
    } else if s.online == Some(true) {
        (Control::Disconnect, "断开耳机")
    } else if s.dialing {
        (Control::Cancel, "取消连接")
    } else if s.busy {
        (Control::Busy, "正在取消…")
    } else {
        (Control::Bluetooth, "连接耳机")
    }
}

// Only the worker can distinguish a pending dial from an active media stream.
fn usb_control(s: &Connection, streaming: bool) -> (Control, &'static str) {
    if s.restore_requested || s.calls == Calls::Switching {
        return (Control::Busy, "正在恢复…");
    }
    match (s.requested, s.busy, streaming) {
        (true, _, true) if SHARED_USB => (Control::Disconnect, "断开"),
        (true, _, true) => (Control::Disconnect, "停止镜像"),
        (true, _, false) => (Control::Cancel, "取消连接"),
        (false, true, _) if s.resident => (Control::Busy, "正在断开…"),
        (false, true, _) => (Control::Busy, "正在恢复…"),
        (false, false, _) if s.resident => (Control::Resume, "连接"),
        (false, false, _) if SHARED_USB => (Control::Bluetooth, "连接"),
        (false, false, _) => (Control::Bluetooth, "连接耳机"),
    }
}

fn sharing_idle(s: &Connection) -> bool {
    usb_control(s, false).0 == Control::Resume
}

fn installed_usb() -> bool {
    std::env::current_exe()
        .is_ok_and(|exe| exe.with_file_name("usb").join("winclip-usb.exe").is_file())
}

fn usb_notice(installed: bool) -> String {
    let access = if installed {
        "切换与恢复适配器会使用安装时授权的任务。"
    } else {
        "便携版会在连接和恢复时各请求一次管理员授权。"
    };
    let notice = "WinClip 将独占这块蓝牙适配器，连接到它的键鼠和其他设备都会断开。请先准备其他输入设备。\n\n耳机会收到 Windows 默认输出的声音，原扬声器也可能同时播放。请先调低音量。";
    format!("{notice}\n\n{access}要继续连接吗？")
}

fn confirm_usb() -> bool {
    use windows_sys::{Win32::UI::WindowsAndMessaging::*, core::w};
    let message: Vec<_> = usb_notice(installed_usb())
        .encode_utf16()
        .chain([0])
        .collect();
    let title = w!("WinClip 镜像版");
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            message.as_ptr(),
            title,
            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TASKMODAL | MB_SETFOREGROUND,
        ) == IDYES
    }
}

#[cfg(feature = "user-mode")]
#[test]
fn usb_notice_matches_the_active_audio_route() {
    for installed in [true, false] {
        let notice = usb_notice(installed);
        assert_eq!(notice.contains("便携版"), !installed);
        assert!(notice.contains("独占") && notice.contains("默认输出"));
    }
}

#[test]
fn usb_controls_wait_for_the_worker_to_release_the_adapter() {
    let mut state = Connection::new();
    assert!(usb_control(&state, false).0 == Control::Bluetooth);
    state.request(true);
    assert!(usb_control(&state, false).0 == Control::Cancel);
    state.busy = true;
    assert!(usb_control(&state, true).0 == Control::Disconnect);
    state.request(false);
    assert!(usb_control(&state, true).0 == Control::Busy);
    assert!(usb_control(&state, false).0 == Control::Busy);
    state.busy = false;
    assert!(usb_control(&state, false).0 == Control::Bluetooth);
}

#[cfg(feature = "shared-usb")]
#[test]
fn shared_idle_keeps_the_engine_until_an_explicit_handoff() {
    let mut s = Connection::new();
    assert_eq!(usb_stopped(&s, true).0, Action::Configure);
    assert_eq!(usb_stopped(&s, false).1, "等待 Windows 连接耳机");
    assert_eq!(usb_control(&s, false).1, "连接");
    s.request(true);
    assert_eq!(usb_control(&s, true).1, "断开");
    s.request(false);
    assert_eq!(usb_stopped(&s, false).1, "等待 Windows 连接耳机");
    s.resident = true;
    s.busy = true;
    assert_eq!(usb_stopped(&s, true), (Action::Toggle, "正在断开…"));
    assert!(!sharing_idle(&s));
    s.busy = false;
    assert_eq!(usb_stopped(&s, true), (Action::Toggle, "L2HC 已断开"));
    assert_eq!(usb_control(&s, false).1, "连接");
    s.idle = Idle::Failed;
    assert_eq!(usb_stopped(&s, true).0, Action::Toggle);
    assert!(sharing_idle(&s));
    s.hand_off();
    assert!(!sharing_idle(&s));
    assert_eq!(usb_stopped(&s, true).1, "正在恢复通话设备…");
    let mut s = Connection::new();
    s.resident = true;
    s.request_restore();
    assert!(!sharing_idle(&s));
    assert_eq!(usb_stopped(&s, true).1, "正在恢复蓝牙…");
}

#[test]
fn offline_button_connects_instead_of_opening_settings() {
    let mut state = Connection::new();
    state.observe(Some(false));
    assert_eq!(playback_control(&state).1, "连接耳机");
    state.observe(Some(true));
    state.busy = true;
    assert_eq!(playback_control(&state).1, "断开耳机");
}
struct Volume {
    holder: Widget,
    mute: Widget,
    bar: Widget,
    value: Option<Widget>,
}
impl Volume {
    fn new(parent: Layout, show_value: bool) -> Self {
        let holder = parent.add(widget(0, "volume", "", 0), 0, 0);
        let row = holder.layout(false, 10, [5, 5, 16, 5]);
        let label = if USER_MODE && !SHARED_USB {
            "L2HC 发送增益"
        } else {
            "L2HC 耳机音量"
        };
        Self {
            holder,
            mute: row.add(widget(16, "sound", "", MUTE), 0, 0),
            bar: row.add(widget(7, "slider", label, VOLUME), 1, 0),
            value: show_value.then(|| row.add(widget(13, "level", "—", 0), 0, 0)),
        }
    }
    fn sync(&self, vol: Option<(i32, bool)>) {
        self.holder.enable(vol.is_some());
        if self.bar.get("sliderDown") != 0 {
            return;
        }
        let (v, m) = vol.unwrap_or_default();
        self.bar.set("value", v);
        if let Some(value) = self.value {
            value.text(&vol.map_or("—".into(), |_| format!("{v}%")));
        }
        self.mute.text(if m { "取消静音" } else { "静音" });
    }
}

struct TrayMenu {
    window: Widget,
    device: Widget,
    volume: Volume,
    bluetooth: Widget,
    end_sharing: Option<Widget>,
    startup: Widget,
}
impl TrayMenu {
    fn new() -> Self {
        let window = widget(18, "trayMenu", "WinClip 菜单", 0);
        let col = window.layout(true, 0, [9, 8, 9, 9]);
        let row = |name, label, event| col.add(widget(17, name, label, event), 0, 0);
        let device = row("menuDevice", "", OPEN);
        col.space(5);
        let volume = Volume::new(col, false);
        let bluetooth = row("bluetooth", "", CONNECT);
        let end_sharing = SHARED_USB.then(|| row("bluetooth", "结束共享", END_SHARING));
        col.space(6);
        row("quality", "音质与设置", SETTINGS);
        let startup = row("startup", "登录时启动", LOGIN);
        if USER_MODE {
            startup.set("visible", 0);
        }
        col.space(5);
        col.add(widget(1, "divider", "", 0), 0, 0);
        col.space(5);
        row("log", "打开日志", LOG);
        row("quit", "退出服务", QUIT);
        Self {
            window,
            device,
            volume,
            bluetooth,
            end_sharing,
            startup,
        }
    }
    fn sync(&self, data: &Snapshot, status: &str, action: &str) {
        unsafe { qt_menu_model(self.device.0, c(data.model).as_ptr()) }
        self.device
            .text(&status.replace("L2HC 已启用   ·   ", "L2HC · "));
        self.device
            .set("connected", (data.streaming && !paused()) as i32);
        self.volume.sync(data.volume);
        self.volume
            .holder
            .set("visible", data.volume.is_some() as i32);
        self.bluetooth.text(action);
        self.startup.set("checked", data.login as i32);
    }
}
#[derive(Default)]
struct BatteryCache {
    last: Cell<Option<BatteryReading>>,
}
#[derive(Clone, Copy)]
struct BatteryReading {
    peer: (u64, u64),
    streaming: bool,
    started: Instant,
    next_poll: Instant,
    level: Option<(Instant, u8)>,
}
impl BatteryCache {
    fn sample(
        &self,
        now: Instant,
        peer: (u64, u64),
        streaming: bool,
        read: impl FnOnce(u64) -> Option<u8>,
    ) -> Option<u8> {
        if !streaming && peer.0 == 0 {
            self.last.set(None);
            return None;
        }
        let previous = self
            .last
            .get()
            .filter(|v| v.peer == peer && (!v.streaming || streaming));
        if let Some(v) = previous
            && now < v.next_poll
            && (v.streaming == streaming || v.level.is_some())
        {
            self.last.set(Some(BatteryReading { streaming, ..v }));
            return v.level.map(|(_, level)| level);
        }
        // The hands-free battery property can arrive after the media stream.
        // Retry a miss quickly and bridge brief gaps only for this peer.
        let started = previous.map_or(now, |v| v.started);
        let fresh = read(peer.0);
        let interval = if fresh.is_some() {
            Duration::from_secs(5)
        } else if now.duration_since(started) < Duration::from_secs(5) {
            Duration::from_millis(250)
        } else {
            Duration::from_secs(1)
        };
        let level = fresh.map(|v| (now, v)).or_else(|| {
            previous?
                .level
                .filter(|(at, _)| now.duration_since(*at) < Duration::from_secs(15))
        });
        self.last.set(Some(BatteryReading {
            peer,
            streaming,
            started,
            next_poll: now + interval,
            level,
        }));
        level.map(|(_, level)| level)
    }
}

#[test]
fn battery_arrives_after_connect() {
    let cache = BatteryCache::default();
    let start = Instant::now();
    let poll = |ms, peer, streaming, value| {
        cache.sample(
            start + Duration::from_millis(ms),
            (peer, 1),
            streaming,
            |_| value,
        )
    };
    assert_eq!(poll(0, 0, false, None), None);
    assert_eq!(poll(100, 1, false, None), None);
    assert_eq!(poll(200, 1, true, Some(100)), Some(100));
    assert_eq!(poll(300, 1, true, Some(90)), Some(100));
    assert_eq!(poll(5200, 1, true, Some(90)), Some(90));
    assert_eq!(poll(5400, 2, true, None), None);
    assert_eq!(poll(5650, 2, true, Some(100)), Some(100));
    assert_eq!(poll(10000, 2, true, Some(100)), Some(100));
    assert_eq!(poll(10100, 0, false, Some(100)), None);
    assert_eq!(poll(10200, 2, true, None), None);
    assert_eq!(poll(11200, 2, true, Some(0)), Some(0));
}

#[test]
fn prefetch_battery_during_handshake_only_for_this_session() {
    let cache = BatteryCache::default();
    let t = Instant::now();
    assert_eq!(cache.sample(t, (1, 1), false, |_| Some(80)), Some(80));
    assert_eq!(
        cache.sample(t, (1, 1), true, |_| panic!("read twice")),
        Some(80)
    );
    assert_eq!(cache.sample(t, (1, 2), false, |_| None), None);
    assert_eq!(cache.sample(t, (1, 2), true, |_| Some(95)), Some(95));
    assert_eq!(cache.sample(t, (0, 0), false, |_| panic!("paused")), None);
}

#[test]
fn battery_gap_expires_and_never_crosses_peers() {
    let cache = BatteryCache::default();
    let start = Instant::now();
    let poll = |sec, peer, value| {
        cache.sample(start + Duration::from_secs(sec), (peer, 1), true, |_| value)
    };
    assert_eq!(poll(0, 1, None), None);
    assert_eq!(poll(1, 1, Some(100)), Some(100));
    assert_eq!(poll(6, 1, None), Some(100));
    assert_eq!(poll(7, 1, Some(0)), Some(0));
    assert_eq!(poll(12, 1, None), Some(0));
    assert_eq!(poll(22, 1, None), None);
    assert_eq!(poll(23, 1, Some(75)), Some(75));
    assert_eq!(poll(24, 0, None), None);
}

struct Dashboard {
    menu: TrayMenu,
    titles: [Widget; 2],
    main: Widget,
    quick: Widget,
    nav: Widget,
    pages: Widget,
    state: Widget,
    battery: [Widget; 2],
    profile: Widget,
    connect: Widget,
    calls: Option<Widget>,
    end_sharing: Option<Widget>,
    action: Cell<Action>,
    control: Cell<Control>,
    volume: Volume,
    session_hint: Widget,
    monitor: Widget,
    rate: Widget,
    chart: Widget,
    metrics: [Widget; 6],
    sample: Widget,
    bitrate: Widget,
    note: Widget,
    apply: Widget,
    appearance: Widget,
    protection: Option<Widget>,
    login: Option<Widget>,
    updates: Option<Widget>,
    output: Widget,
    device_note: Widget,
    quick_power: [Widget; 2],
    quick_state: Widget,
    quick_volume: Volume,
    quick_connect: Widget,
    dark: Cell<Option<bool>>,
    power: BatteryCache,
    shared_power: RefCell<SharedBattery>,
}
impl Dashboard {
    fn new() -> Self {
        let main = widget(11, "base", "WinClip", 0);
        let quick = widget(12, "quick", "WinClip 快捷控制", 0);
        let root = main.layout(true, 13, [22, 12, 22, 20]);
        let header = root.nested(false, 9, 0);
        header.space(5);
        header.add(widget(10, "", "", 0), 0, 0);
        let brand = header.nested(true, 0, 0);
        brand.label("WinClip", "brand");
        brand.label(
            if SHARED_USB {
                "L2HC"
            } else if USER_MODE {
                "L2HC · 镜像播放"
            } else {
                "L2HC 协议补丁"
            },
            "tagline",
        );
        header.space(0);
        let nav = header.button("音质与设置", "flat", NAV);
        let pages = root.add(widget(4, "", "", 0), 0, 0);
        let page = pages.page(16);
        let hero = page.card("hero", 0);
        let row = hero.row();
        let left = row.nested(true, 7, 1);
        let title = left.label("", "title");
        let info = left.nested(false, 7, 0);
        info.label("", "dot");
        let state = info.label("", "status");
        info.space(5);
        let battery = [info.label("", "batteryIcon"), info.label("", "power")];
        info.space(0);
        let profile = left.label("", "profile");
        left.space(4);
        let controls = left.nested(false, 8, 0);
        let connect = controls.button("", "connect", CONNECT);
        controls.space(0);
        row.add(widget(5, "", "", 0), 0, 0);
        let volume = Volume::new(hero, true);
        let monitor = page.add(widget(19, "monitor", "", 0), 1, 0);
        let panel = monitor.layout(true, 14, [24, 19, 24, 19]);
        let top = panel.nested(false, 7, 0);
        top.label("", "wave");
        top.label("实时码率", "heading");
        let session_hint = top.label("", "muted");
        top.space(0);
        let rate = top.label("", "rate");
        let chart = panel.add(widget(6, "", "", 0), 1, 0);
        panel.add(widget(1, "divider", "", 0), 0, 0);
        let stats = panel.nested(false, 8, 0);
        let metrics = [
            "960 占比",
            "均值 kbps",
            "降档 / 回升",
            "待发 / 峰值",
            "调度迟到",
            if SHARED_USB {
                "回采丢帧 / 发送跳帧"
            } else {
                "回采丢帧"
            },
        ]
        .map(|s| {
            let col = stats.nested(true, 2, 1);
            let v = col.label("—", "number");
            col.label(s, "muted");
            v
        });
        let page = pages.page(16);
        let panel = page.card("panel", 0);
        panel.label("播放音质", "heading");
        let row = panel.row();
        row.label("采样率", "");
        let sample = row.add(widget(8, "", "采样率", SAMPLE), 1, 0);
        sample.options("96 kHz|48 kHz", 0);
        row.label("码率", "");
        let bitrate = row.add(widget(8, "", "码率", RATE), 2, 0);
        let note = panel.label("", "muted");
        let apply = panel.add(widget(3, "primary", "应用音质", APPLY), 0, 1);
        let panel = page.card("panel", 0);
        let row = panel.row();
        row.label(
            if SHARED_USB {
                "外观与音量"
            } else {
                "外观"
            },
            "heading",
        );
        row.space(0);
        let appearance = row.add(widget(8, "", "外观", THEME), 0, 0);
        appearance.options("跟随系统|浅色|深色", tray::THEME.load(SeqCst) as i32);
        let protection = SHARED_USB.then(|| {
            let row = panel.row();
            let toggle = row.add(widget(9, "", "听力保护", PROTECTION), 0, 0);
            toggle.set("checked", HEARING_PROTECTION.load(SeqCst) as i32);
            row.space(0);
            row.label("开启后，系统音量的 100% 映射为耳机绝对音量的 50%", "muted");
            toggle
        });
        let (login, updates) = if USER_MODE {
            (None, None)
        } else {
            let row = panel.row();
            let login = row.add(widget(9, "", "登录 Windows 后在后台启动", LOGIN), 0, 0);
            row.space(0);
            let updates = row.add(widget(9, "", "自动检查更新", AUTO_UPDATE), 0, 0);
            updates.set("checked", update::enabled() as i32);
            (Some(login), Some(updates))
        };
        let panel = page.card("panel", 0);
        let header = panel.row();
        header.label(
            if SHARED_USB {
                "蓝牙共享与独立输出"
            } else if USER_MODE {
                "蓝牙与声音镜像"
            } else {
                "设备与驱动"
            },
            "heading",
        );
        header.space(0);
        header.label(concat!("v", env!("CARGO_PKG_VERSION")), "muted");
        if !USER_MODE {
            header.button("检查更新", "", UPDATE);
        }
        let output = panel.label("", "muted");
        let device_note = panel.add(widget(14, "muted", "", 0), 0, 0);
        let row = panel.row();
        row.button("蓝牙设置", "", BT);
        if SHARED_USB {
            row.button("声音设置", "", SOUND);
        } else {
            row.button("打开日志", "", LOG);
        }
        row.space(0);
        let calls = SHARED_USB.then(|| row.button("切换到通话", "", CALLS));
        let end_sharing = SHARED_USB.then(|| row.button("结束共享", "", END_SHARING));
        if !SHARED_USB {
            row.button("退出服务", "", QUIT);
        }
        if !USER_MODE {
            row.button("卸载 WinClip", "uninstall", UNINSTALL);
        }
        page.space(0);
        let col = quick.layout(true, 13, [15, 15, 15, 12]);
        let row = col.row();
        row.add(widget(15, "earbuds", "", 0), 0, 0);
        let device = row.nested(true, 2, 1);
        let quick_title = device.label("", "device");
        let status = device.nested(false, 6, 0);
        status.label("", "dot");
        let quick_state = status.label("", "connection");
        status.space(0);
        let power = row.nested(false, 5, 0);
        let quick_power = [power.label("", "batteryIcon"), power.label("", "power")];
        let quick_volume = Volume::new(col, true);
        col.add(widget(1, "divider", "", 0), 0, 0);
        let row = col.row();
        let quick_connect = row.button("", "toggle", CONNECT);
        row.space(0);
        row.button("打开主界面", "open", OPEN);
        // Keep the 6:5 dashboard layout in DPI-independent Qt units.
        unsafe { qt_fixed_size(main.0, 780, 650) }
        let view = Self {
            menu: TrayMenu::new(),
            titles: [title, quick_title],
            main,
            quick,
            nav,
            pages,
            state,
            battery,
            profile,
            connect,
            calls,
            end_sharing,
            action: Cell::new(Action::Configure),
            control: Cell::new(Control::Busy),
            volume,
            session_hint,
            monitor,
            rate,
            chart,
            metrics,
            sample,
            bitrate,
            note,
            apply,
            appearance,
            protection,
            login,
            updates,
            output,
            device_note,
            quick_power,
            quick_state,
            quick_volume,
            quick_connect,
            dark: Cell::new(None),
            power: BatteryCache::default(),
            shared_power: RefCell::default(),
        };
        view.theme();
        view
    }
    fn theme(&self) {
        let dark = match self.appearance.get("currentIndex") {
            1 => false,
            2 => true,
            _ => unsafe { qt_dark() },
        };
        if self.dark.replace(Some(dark)) != Some(dark) {
            let colors = if dark {
                include_str!("../dark.qss")
            } else {
                include_str!("../light.qss")
            };
            let style = c(&format!("{}\n{colors}", include_str!("../controls.qss")));
            for w in [self.main, self.quick, self.menu.window] {
                w.set("night", dark as i32);
                unsafe { qt_style(w.0, style.as_ptr()) }
            }
        }
    }
    fn selected(&self) -> usize {
        if self.sample.get("currentIndex") == 1 {
            48
        } else {
            [0, 960, 640, 320][self.bitrate.get("currentIndex").clamp(0, 3) as usize]
        }
    }
    fn populate(&self, index: i32) {
        if self.sample.get("currentIndex") == 1 {
            self.bitrate.options(
                if SHARED_USB {
                    "320 kbps"
                } else {
                    "固定 320 kbps"
                },
                0,
            )
        } else if SHARED_USB {
            self.bitrate
                .options("自适应|960 kbps|640 kbps|320 kbps", index)
        } else {
            self.bitrate.options(
                "自适应 · 优先 960 kbps|固定 960 kbps|固定 640 kbps|固定 320 kbps",
                index,
            )
        }
        self.explain()
    }
    fn explain(&self) {
        let m = self.selected();
        let tip = match m {
            0 if SHARED_USB => "根据连接状况自动切换 960 / 640 / 320 kbps。",
            0 => "自动在 960 与 640 kbps 之间切换。",
            48 => "48 kHz 仅开放 320 kbps 固定档。",
            960 if SHARED_USB => "耳机通话时降至 320 kbps，结束后连接稳定即恢复 960 kbps。",
            960 => "以 640 kbps 起播，连接稳定后锁定 960 kbps。",
            _ => "固定档位不自动降档。",
        };
        let reconnect = if !USER_MODE {
            "播放中应用音质会短暂重连。"
        } else if (m == 48) == (MODE.load(SeqCst) == 48) {
            "仅切换码率时无需重连。"
        } else if SHARED_USB {
            "请先暂停，重连后确认输出再播放。"
        } else if installed_usb() {
            "切换采样率会短暂重连。"
        } else {
            "切换采样率会重连，请再次授权。"
        };
        self.note.text(&format!("{tip}  {reconnect}"));
        self.apply.enable(m != MODE.load(SeqCst));
    }
    fn page(&self, settings: bool) {
        self.pages.set("currentIndex", settings as i32);
        self.nav.text(if settings {
            "返回设备"
        } else {
            "音质与设置"
        });
        if settings {
            let mode = MODE.load(SeqCst);
            self.sample.set("currentIndex", (mode == 48) as i32);
            self.populate(match mode {
                960 => 1,
                640 => 2,
                320 => 3,
                _ => 0,
            });
        }
    }

    fn render(&self, data: &Snapshot) {
        self.theme();
        for title in self.titles {
            title.text(data.model);
        }
        self.action.set(data.action);
        let paused = paused();
        // A late click on Cancel must not start a fresh stream.
        let (control, label) = if USER_MODE {
            usb_control(&connection(), data.streaming)
        } else {
            playback_control(&connection())
        };
        self.control.set(control);
        let s = match data.action {
            _ if USER_MODE => &data.status,
            Action::Connecting if paused => &data.status,
            Action::Connecting if audio::repair::stalled() => "暂未连接，请检查音质与设置",
            Action::Connecting => "正在准备音频输出…",
            Action::Enable => "L2HC 音频输出已禁用",
            Action::Configure if !data.installed => "未启用 L2HC 驱动",
            _ => &data.status,
        };
        self.state.text(s.split("   ·").next().unwrap_or(s));
        let compact_status = match s {
            "暂未连接，请检查音质与设置" => "暂未连接",
            "L2HC 音频输出已禁用" => "音频输出已禁用",
            _ => s,
        };
        self.quick_state
            .text(&compact_status.replace("   ·   ", "  ·  "));
        let connected = data.streaming && !paused;
        let shared_idle = control == Control::Resume;
        for button in [self.end_sharing, self.menu.end_sharing]
            .into_iter()
            .flatten()
        {
            button.set("visible", i32::from(shared_idle));
        }
        if let Some(button) = self.calls {
            button.set("visible", i32::from(connected || shared_idle));
        }
        let power = data
            .power
            .filter(|_| connected && (SHARED_USB || !USER_MODE));
        let percent = power.map_or_else(String::new, |v| format!("{v}%"));
        for [icon, label] in [self.battery, self.quick_power] {
            label.text(&percent);
            icon.set("visible", power.is_some() as i32);
            label.set("visible", power.is_some() as i32);
        }
        let (level, muted) = data.volume.unwrap_or_default();
        let ready = matches!(data.action, Action::Toggle | Action::Connecting);
        for w in [self.main, self.quick, self.menu.window] {
            unsafe {
                qt_controls(
                    w.0,
                    self.dark.get() == Some(true),
                    connected,
                    power.map_or(-1, i32::from),
                    muted,
                    level,
                    paused,
                    ready,
                );
            }
        }
        if SHARED_USB && connected && VOLUME_WAIT.load(SeqCst) {
            self.profile.text("听力保护已静音，等待耳机确认音量");
        } else if SHARED_USB && connection().calls == Calls::Windows {
            self.profile
                .text(&format!("在通话应用中选择 {} 耳机和麦克风", data.model));
        } else if shared_idle {
            let state = connection();
            let failed = state.online == Some(true) && state.idle == Idle::Failed;
            drop(state);
            self.profile.text(if failed {
                "Windows 蓝牙已连接，请重试 L2HC"
            } else {
                "蓝牙共享中，等待耳机重新连接"
            });
        } else if SHARED_USB && !connected && connection().resident {
            let online = connection().online == Some(true);
            self.profile.text(if online {
                "Windows 蓝牙已连接，正在启动 L2HC"
            } else {
                "正在等待 Windows 蓝牙连接"
            });
        } else if SHARED_USB && !connected && data.action == Action::Toggle && !connection().busy {
            self.profile.text("切换蓝牙共享时，其他蓝牙设备会短暂断开");
        } else {
            self.profile.text(&profile());
        }
        let action = match data.action {
            Action::Enable => "打开声音设置",
            Action::Configure if SHARED_USB => "恢复蓝牙",
            Action::Configure if USER_MODE => "查看恢复方法",
            Action::Configure => "配置设备",
            _ => label,
        };
        self.menu.sync(data, compact_status, action);
        self.menu.bluetooth.enable(if USER_MODE {
            control != Control::Busy
        } else {
            connection().disconnect.is_none()
        });
        for b in [self.connect, self.quick_connect] {
            b.text(action);
            b.enable(!ready || control != Control::Busy);
        }
        self.volume.sync(data.volume);
        self.quick_volume.sync(data.volume);
        if self.pages.get("currentIndex") == 1 && USER_MODE {
            if data.action == Action::Configure {
                self.output.text("蓝牙适配器尚未恢复");
                self.device_note.text(if SHARED_USB {
                    "请确认没有其他播放器占用适配器，返回设备页点击「恢复蓝牙」。若失败，请退出 WinClip，在程序目录运行 .\\WinClip.exe --restore。"
                } else {
                    "请先退出 WinClip，确认没有其他播放器占用适配器。在程序目录运行 .\\WinClip.exe --restore。"
                });
            } else if SHARED_USB {
                if connected {
                    self.output
                        .text(&format!("独立输出   {}", audio::output_name()));
                } else if shared_idle {
                    self.output.text("等待 L2HC 连接");
                } else {
                    self.output.text(compact_status);
                }
                self.device_note
                    .text("通话时自动降低音乐码率，优先保障通话稳定。");
            } else {
                self.output
                    .text(&format!("镜像来源   {}", audio::output_name()));
                self.device_note.text("WinClip 独占蓝牙适配器，其他蓝牙设备会断开。停止镜像时将恢复原厂驱动。\n滑块仅调节发往耳机的音量，原输出设备可能同时播放。");
            }
        } else if self.pages.get("currentIndex") == 1 {
            if data.volume.is_some() {
                self.output
                    .text(&format!("音频输出   {}", audio::output_name()));
            } else if data.action == Action::Connecting {
                self.output.text(compact_status);
            } else {
                self.output.text("L2HC 虚拟耳机未就绪");
            }
            self.device_note.text(
                if data.action == Action::Connecting && audio::repair::stalled() {
                    "请检查 Windows 声音设置。若找不到耳机输出，请重新运行 WinClip 安装程序。"
                } else if data.action == Action::Enable {
                    "请在 Windows 声音设置中启用 L2HC 播放输出。"
                } else if data.installed {
                    "耳机连接后自动启用 L2HC。退出服务后恢复 Windows 原厂驱动。"
                } else {
                    "请在 Windows 中配对 FreeClip 2，再运行安装程序。"
                },
            );
            if let Some(login) = self.login {
                login.set("checked", data.login as i32);
            }
        }
        let last = data.history.last();
        let live = connected
            && last.is_some_and(|v| data.now.duration_since(v.stamp) < Duration::from_secs(3));
        unsafe { qt_monitor(self.monitor.0, live) }
        self.session_hint.text(if last.is_some() && !live {
            "上次会话"
        } else {
            ""
        });
        let rate = last.map_or(0, |v| v.rate);
        self.rate.text(&if live {
            format!("{rate} <span style='font-size:16px'>kbps</span>")
        } else {
            "—".into()
        });
        let points: Vec<_> = data
            .history
            .iter()
            .map(|v| Point {
                age: data.now.duration_since(v.stamp).as_secs_f64(),
                rate: v.rate as f64,
            })
            .filter(|p| p.age <= 120.)
            .collect();
        unsafe {
            qt_chart(
                self.chart.0,
                points.as_ptr(),
                points.len() as i32,
                rate as i32,
                live,
                self.dark.get() == Some(true),
            )
        }
        let metrics =
            last.map_or_else(|| std::array::from_fn(|_| "—".to_string()), Sample::metrics);
        for (w, s) in self.metrics.iter().zip(metrics) {
            w.text(&s)
        }
    }
    fn refresh(&self) {
        // Keep synchronous device discovery and chart updates out of the
        // Windows move/size loop. The next tray tick reads the latest history.
        if self.main.get("inSizeMove") != 0 {
            return;
        }
        if [self.main, self.quick, self.menu.window]
            .iter()
            .all(|w| w.get("visible") == 0)
        {
            if SHARED_USB {
                self.shared_power.borrow_mut().clear();
            }
            return;
        }
        self.sync();
    }
    fn battery_visible(&self) -> bool {
        self.quick.get("visible") != 0
            || (self.main.get("visible") != 0
                && self.main.get("minimized") == 0
                && self.pages.get("currentIndex") == 0)
    }
    fn sync(&self) {
        let (model, paused, peer) = {
            let state = connection();
            let peer = state.headset.map(|h| (h.address, state.generation));
            (state.model(), !state.requested, peer)
        };
        let streaming = STREAMING.load(SeqCst) && !paused;
        let volume = audio::volume().ok();
        let history = HISTORY.lock().unwrap().clone();
        if USER_MODE {
            let (action, status) = usb_status();
            let now = Instant::now();
            let active = peer.filter(|_| SHARED_USB && streaming && self.battery_visible());
            let power = self.shared_power.borrow_mut().poll(now, active);
            self.render(&Snapshot {
                model,
                status,
                action,
                volume,
                installed: false,
                login: false,
                power,
                streaming,
                history,
                now,
            });
            return;
        }
        let peer = if paused { (0, 0) } else { radio::peer() };
        // The Windows hands-free node can keep its last value even in the case.
        // Only prefetch while Bluetooth is up. Once streaming, the media link
        // itself is sufficient evidence even if Windows lags behind.
        let power = self
            .power
            .sample(Instant::now(), peer, streaming, |address| {
                if streaming || radio::connected(address) == Some(true) {
                    radio::battery(address)
                } else {
                    None
                }
            });
        let installed = radio::device().is_ok();
        self.render(&Snapshot {
            model,
            status: status(),
            action: audio::repair::action(installed, volume.is_some()),
            volume,
            installed,
            login: tray::login(None).unwrap_or(false),
            power,
            streaming,
            history,
            now: Instant::now(),
        });
    }
    fn show(&self, quick: bool) {
        unsafe {
            qt_show(self.menu.window.0, 0);
            if quick {
                qt_show(self.quick.0, 2)
            } else {
                qt_show(self.quick.0, 0);
                qt_show(self.main.0, 1)
            }
        }
        self.refresh()
    }
    fn event(&self, event: i32, value: i32) -> Result<()> {
        match event {
            NAV => self.page(self.pages.get("currentIndex") == 0),
            CONNECT => {
                unsafe { qt_show(self.quick.0, 0) };
                match self.action.get() {
                    Action::Enable => tray::open("ms-settings:sound")?,
                    Action::Configure if SHARED_USB => {
                        if home().join("restore.json").exists() {
                            let mut state = connection();
                            if !state.resident {
                                state.request_restore();
                            }
                        }
                    }
                    Action::Configure => {
                        self.show(false);
                        self.page(true)
                    }
                    Action::Toggle | Action::Connecting => match self.control.get() {
                        Control::Resume => {
                            // A stale click must never silently take over the radio again.
                            let mut state = connection();
                            if sharing_idle(&state) {
                                state.request(true);
                                state.dialing = true;
                            }
                        }
                        Control::Bluetooth if SHARED_USB => {
                            let mut state = connection();
                            if !state.busy
                                && !state.requested
                                && !state.resident
                                && !home().join("restore.json").exists()
                            {
                                // Don't let OEM restoration undo a cancel or failed attempt.
                                state.online = Some(true);
                                state.request(true);
                            }
                        }
                        Control::Bluetooth if USER_MODE => {
                            if confirm_usb() {
                                connection().request(true);
                            }
                        }
                        Control::Disconnect | Control::Cancel if USER_MODE => {
                            connection().request(false);
                        }
                        Control::Bluetooth => connection().request(true),
                        Control::Disconnect => radio::request_disconnect()?,
                        Control::Cancel => {
                            let mut state = connection();
                            if state.dialing {
                                state.request(false);
                            }
                        }
                        Control::Busy => {}
                    },
                }
            }
            MUTE => audio::toggle_mute()?,
            VOLUME => {
                audio::set_level(value)?;
                for v in [&self.volume, &self.quick_volume] {
                    if let Some(label) = v.value {
                        label.text(&format!("{value}%"))
                    }
                }
                return Ok(());
            }
            OPEN => self.show(false),
            SAMPLE => self.populate(0),
            RATE => self.explain(),
            APPLY => {
                let mode = self.selected();
                std::fs::create_dir_all(home())?;
                std::fs::write(home().join("rust-mode"), mode.to_string())?;
                MODE.store(mode, SeqCst);
                self.page(false)
            }
            THEME => {
                std::fs::create_dir_all(home())?;
                std::fs::write(home().join("rust-theme"), value.to_string())?;
                tray::THEME.store(value as usize, SeqCst);
                self.theme()
            }
            PROTECTION if SHARED_USB => {
                let enabled = value != 0;
                let result = std::fs::create_dir_all(home()).and_then(|_| {
                    std::fs::write(
                        home().join("rust-hearing-protection"),
                        if enabled { "on" } else { "off" },
                    )
                });
                if enabled || result.is_ok() {
                    HEARING_PROTECTION.store(enabled, SeqCst);
                }
                if let Some(toggle) = self.protection {
                    toggle.set("checked", HEARING_PROTECTION.load(SeqCst) as i32);
                }
                result?;
            }
            LOGIN if !USER_MODE => {
                tray::login(Some(value != 0))?;
            }
            BT => tray::open("ms-settings:bluetooth")?,
            SOUND if SHARED_USB => tray::open("ms-settings:sound")?,
            END_SHARING if SHARED_USB => {
                let mut state = connection();
                if sharing_idle(&state) {
                    state.request_restore();
                }
            }
            CALLS if SHARED_USB => {
                connection().hand_off();
                self.page(false);
            }
            LOG => tray::open(&home().join("rust.log").to_string_lossy())?,
            UNINSTALL if !USER_MODE => tray::open_uninstaller()?,
            UPDATE if !USER_MODE => update::check(true),
            AUTO_UPDATE if !USER_MODE => {
                let result = update::set_enabled(value != 0);
                if let Some(updates) = self.updates {
                    updates.set("checked", update::enabled() as i32);
                }
                result?;
            }
            SETTINGS => {
                self.show(false);
                self.page(true);
            }
            QUIT => quit(),
            _ => {}
        }
        self.refresh();
        Ok(())
    }
}
#[derive(Clone)]
pub struct Sample {
    pub stamp: Instant,
    pub frames: u64,
    pub rate: i16,
    pub high: i32,
    pub low_frames: u64,
    pub down: u32,
    pub up: u32,
    pub pending: usize,
    pub peak: usize,
    pub late: u64,
    pub drops: u64,
    pub skipped: usize,
}
impl Sample {
    fn metrics(&self) -> [String; 6] {
        let share = self.high as f64 / self.frames as f64;
        let avg = 640. + 320. * (share - self.low_frames as f64 / self.frames as f64);
        [
            format!("{:.1}%", share * 100.),
            format!("{avg:.1}"),
            format!("{} / {}", self.down, self.up),
            format!("{} / {}", self.pending, self.peak),
            self.late.to_string(),
            if SHARED_USB {
                format!("{} / {}", self.drops, self.skipped)
            } else {
                self.drops.to_string()
            },
        ]
    }
}
#[derive(Clone)]
struct Snapshot {
    model: &'static str,
    now: Instant,
    status: String,
    action: Action,
    history: Vec<Sample>,
    streaming: bool,
    power: Option<u8>,
    volume: Option<(i32, bool)>,
    installed: bool,
    login: bool,
}
pub fn profile() -> String {
    let m = MODE.load(SeqCst);
    let rate = if m == 48 { 48 } else { 96 };
    let detail = match m {
        0 => "自适应".into(),
        48 if SHARED_USB => "320 kbps".into(),
        48 => "固定 320 kbps".into(),
        _ if SHARED_USB => format!("{m} kbps"),
        _ => format!("固定 {m} kbps"),
    };
    format!("{rate} kHz   /   24 bit   ·   {detail}")
}
fn stream_status() -> Option<String> {
    if !STREAMING.load(SeqCst) {
        return None;
    }
    let history = HISTORY.lock().unwrap();
    let v = history.last()?;
    Some(if v.stamp.elapsed().as_secs() >= 3 {
        "等待音频流恢复".into()
    } else {
        format!("L2HC 已启用   ·   {} kbps", v.rate)
    })
}

fn usb_status() -> (Action, String) {
    let s = connection();
    if s.requested {
        drop(s);
        return (
            Action::Toggle,
            stream_status().unwrap_or_else(|| "正在连接耳机…".into()),
        );
    }
    // The recovery record belongs to the engine until it has released WinUSB.
    let recovery = !s.resident && !s.busy && home().join("restore.json").exists();
    let (action, status) = usb_stopped(&s, recovery);
    (action, status.into())
}

fn usb_stopped(s: &Connection, recovery: bool) -> (Action, &'static str) {
    let status = if s.calls == Calls::Switching {
        "正在恢复通话设备…"
    } else if s.restore_requested {
        "正在恢复蓝牙…"
    } else if s.resident && s.busy {
        "正在断开…"
    } else if s.busy {
        "正在恢复蓝牙…"
    } else if s.resident {
        if s.idle == Idle::Failed {
            "L2HC 连接失败"
        } else {
            "L2HC 已断开"
        }
    } else if recovery {
        return (
            Action::Configure,
            if SHARED_USB {
                "上次连接中断，请恢复蓝牙"
            } else {
                "待恢复蓝牙，请查看设置"
            },
        );
    } else if s.calls == Calls::Windows {
        "已切换到 Windows 通话"
    } else if s.calls == Calls::Disabled {
        "Windows 已禁用耳机麦克风"
    } else if s.calls == Calls::Unavailable {
        "通话设备未就绪，请检查蓝牙"
    } else if s.idle == Idle::Failed {
        "连接失败，请查看日志"
    } else if SHARED_USB {
        if s.online == Some(true) {
            "已暂停自动连接，等待下次重连"
        } else {
            "等待 Windows 连接耳机"
        }
    } else {
        "等待手动连接"
    };
    (Action::Toggle, status)
}

pub fn status() -> String {
    if USER_MODE {
        return usb_status().1;
    }
    {
        let state = connection();
        if state.disconnect.is_some() {
            return "正在断开蓝牙…".into();
        }
        if !state.requested {
            return if state.busy {
                "正在取消连接…"
            } else if state.online == Some(false) && state.idle == Idle::Failed {
                "连接失败，请重试"
            } else if state.online == Some(false) {
                "等待耳机连接"
            } else {
                match state.idle {
                    Idle::Failed => "L2HC 启动失败",
                    Idle::Waiting if state.online == Some(true) => "蓝牙已连接",
                    Idle::Waiting => "等待耳机连接",
                }
            }
            .into();
        }
    }
    if let Some(s) = stream_status() {
        return s;
    }
    if connection().dialing {
        return "正在连接耳机…".into();
    }
    let s = STATUS.lock().unwrap();
    if s.contains("interfaces: 0") {
        "未启用 L2HC 驱动"
    } else if audio::repair::stalled() {
        "暂未连接"
    } else if s.starts_with("播放失败") {
        "启动失败，请查看日志"
    } else {
        "正在启动 L2HC…"
    }
    .into()
}
thread_local! {static UI:OnceCell<Dashboard>=const{OnceCell::new()};}
#[unsafe(no_mangle)]
extern "C" fn dashboard_event(id: i32, value: i32) {
    UI.with(|ui| {
        if let Some(view) = ui.get()
            && let Err(e) = view.event(id, value)
        {
            tray::warning(&e.to_string())
        }
    });
}
pub fn show(quick: bool) {
    UI.with(|ui| ui.get_or_init(Dashboard::new).show(quick))
}
pub fn show_menu() {
    UI.with(|ui| {
        let view = ui.get_or_init(Dashboard::new);
        unsafe { qt_show(view.quick.0, 0) };
        view.sync();
        unsafe { qt_show(view.menu.window.0, 2) };
    })
}
pub fn tick() {
    UI.with(|ui| {
        if let Some(view) = ui.get() {
            view.refresh()
        }
    })
}
pub fn init() {
    #[cfg(test)]
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../desktop/winclip.ico");
    #[cfg(not(test))]
    let path = std::env::current_exe()
        .unwrap()
        .with_file_name("winclip.ico");
    unsafe { qt_init(c(&path.to_string_lossy()).as_ptr()) }
}
pub fn exec() {
    unsafe {
        qt_exec();
    }
}
pub fn quit() {
    unsafe { qt_quit() }
}
pub fn shutdown() {
    UI.with(|ui| {
        if let Some(view) = ui.get() {
            unsafe {
                qt_delete(view.menu.window.0);
                qt_delete(view.quick.0);
                qt_delete(view.main.0)
            }
        }
    });
    unsafe { qt_destroy() }
}

// Run independently of the installed tray. Exercise real Qt widgets using
// deterministic data, with no capture, driver, or preference changes.
#[test]
#[ignore = "requires Qt platform plugin and a Windows desktop"]
fn render_dashboard() {
    init();
    let d = Dashboard::new();
    unsafe {
        qt_hidden(d.main.0);
        qt_hidden(d.quick.0);
        qt_hidden(d.menu.window.0);
        qt_show(d.main.0, 1);
        for (axis, size) in [("Width", 780), ("Height", 650)] {
            assert_eq!(d.main.get(&format!("minimum{axis}")), size);
            assert_eq!(d.main.get(&format!("maximum{axis}")), size);
        }
    }
    let now = Instant::now();
    let history = (0..=400)
        .map(|i| Sample {
            stamp: now - Duration::from_millis((400 - i) * 250),
            frames: (i + 1) * 25,
            rate: if i < 40 || (160..220).contains(&i) {
                640
            } else {
                960
            },
            high: 7519,
            low_frames: 0,
            down: 1,
            up: 1,
            peak: 12,
            pending: 2,
            late: 0,
            drops: 0,
            skipped: 0,
        })
        .collect();
    let mut model = Snapshot {
        model: "FreeClip 2",
        now,
        action: Action::Toggle,
        history,
        streaming: true,
        volume: Some((56, false)),
        installed: true,
        login: false,
        power: Some(80),
        status: "L2HC 已启用   ·   960 kbps".into(),
    };
    for (index, theme) in [(1, "light"), (2, "dark")] {
        let theme = if SHARED_USB {
            format!("shared-{theme}")
        } else if USER_MODE {
            format!("usermode-{theme}")
        } else {
            theme.to_string()
        };
        connection().observe(Some(true));
        connection().resident = SHARED_USB;
        assert!(connection().requested);
        d.appearance.set("currentIndex", index);
        for (page, w) in [("home", d.main), ("settings", d.main), ("quick", d.quick)] {
            if page == "quick" {
                unsafe { qt_show(d.quick.0, 2) }
            } else {
                d.page(page == "settings")
            }
            d.render(&model);
            if page != "settings" {
                let parts = if page == "quick" {
                    d.quick_power
                } else {
                    d.battery
                };
                for part in parts {
                    assert_eq!(
                        part.get("visible") != 0,
                        SHARED_USB || !USER_MODE,
                        "{theme}-{page}"
                    );
                }
            }
            let file = format!("../../build/rust-{theme}-{page}.png");
            assert!(unsafe { qt_capture(w.0, c(&file).as_ptr()) });
            if page != "settings" {
                assert!(unsafe { qt_test_glass(w.0) }, "{file}");
            } else {
                for (name, field) in [
                    ("sample", d.sample),
                    ("rate", d.bitrate),
                    ("appearance", d.appearance),
                ] {
                    let file = format!("../../build/rust-{theme}-{name}.png");
                    assert!(
                        unsafe { qt_capture_choices(field.0, c(&file).as_ptr()) },
                        "{file}"
                    );
                }
            }
        }
        assert_eq!(d.quick.get("width"), 360);
        assert!(d.quick_volume.bar.get("width") >= 200);
        assert_eq!(
            d.quick_volume.mute.get("height"),
            d.quick_volume.mute.get("width")
        );
        assert_eq!(d.quick_volume.bar.get("value"), 56);
        assert!(d.quick_volume.holder.get("enabled") != 0);
        if SHARED_USB {
            d.page(false);
            for (streaming, power, visible) in [
                (true, None, 0),
                (true, Some(0), 1),
                (false, Some(95), 0),
                (true, Some(100), 1),
            ] {
                d.render(&Snapshot {
                    streaming,
                    power,
                    ..model.clone()
                });
                for part in d.battery.into_iter().chain(d.quick_power) {
                    assert_eq!(part.get("visible"), visible);
                }
                assert_eq!(d.quick.get("width"), 360);
            }
            d.render(&model);
        }
        let menu = d.menu.window.0;
        unsafe {
            qt_show(d.quick.0, 0);
            qt_show(menu, 2);
        }
        let capture_menu = |name: &str| {
            let file = format!("../../build/rust-{theme}-{name}.png");
            assert!(unsafe { qt_capture(menu, c(&file).as_ptr()) });
        };
        capture_menu("menu");
        if USER_MODE {
            d.render(&Snapshot {
                model: "FreeClip 1",
                ..model.clone()
            });
            capture_menu("menu-first-gen");
            d.page(false);
            let file = format!("../../build/rust-{theme}-first-gen.png");
            assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
            d.render(&model);
        }
        assert_eq!(d.menu.device.get("height"), 56);
        assert!(unsafe { qt_test_glass(menu) });
        assert_eq!(d.menu.volume.bar.get("value"), 56);
        assert!(d.menu.volume.value.is_none());
        assert!(d.control.get() == Control::Disconnect);
        assert_eq!(d.menu.startup.get("checked"), 0);
        assert_eq!(d.menu.bluetooth.get("visible"), 1);
        if USER_MODE {
            assert_eq!(d.menu.startup.get("visible"), 0);
            d.page(true);
            assert!(d.login.is_none() && d.updates.is_none());
            assert_eq!(d.protection.is_some(), SHARED_USB);
            if let Some(toggle) = d.protection {
                assert_eq!(toggle.get("checked"), 1);
            }
            d.page(false);
            connection().busy = true;
            d.event(CONNECT, 0).unwrap();
            assert!(paused());
            let restoring = Snapshot {
                status: status(),
                streaming: false,
                ..model.clone()
            };
            assert_eq!(
                restoring.status,
                if SHARED_USB {
                    "正在断开…"
                } else {
                    "正在恢复蓝牙…"
                }
            );
            d.render(&restoring);
            for b in [d.connect, d.quick_connect, d.menu.bluetooth] {
                assert_eq!(b.get("enabled"), 0);
            }
            if SHARED_USB {
                connection().busy = false;
                let idle = Snapshot {
                    status: status(),
                    ..restoring
                };
                d.render(&idle);
                assert!(d.control.get() == Control::Resume);
                assert_eq!(d.menu.end_sharing.unwrap().get("visible"), 1);
                d.page(false);
                for button in [d.calls, d.end_sharing] {
                    assert_eq!(button.unwrap().get("visible"), 0);
                }
                d.page(true);
                for button in [d.calls, d.end_sharing] {
                    assert_eq!(button.unwrap().get("visible"), 1);
                }
                d.page(false);
                let file = format!("../../build/rust-{theme}-idle.png");
                assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
                d.event(CONNECT, 0).unwrap();
                assert!(!paused());
                connection().request(false);
                d.render(&idle);
                connection().resident = false;
                d.event(CONNECT, 0).unwrap();
                assert!(paused());
            }
            *connection() = Connection::new();
            unsafe { qt_show(menu, 0) };
            continue;
        }
        assert!(unsafe { qt_test_menu(menu) });
        d.page(false);
        let mode = MODE.swap(960, SeqCst);
        let warming = Snapshot {
            now: model.history[19].stamp,
            history: model.history[..20]
                .iter()
                .map(|s| Sample {
                    high: 0,
                    down: 0,
                    up: 0,
                    pending: 1,
                    peak: 1,
                    ..s.clone()
                })
                .collect(),
            status: "L2HC 已启用   ·   640 kbps".into(),
            ..model
        };
        d.render(&warming);
        let file = format!("../../build/rust-{theme}-warmup.png");
        assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
        MODE.store(mode, SeqCst);
        unsafe {
            qt_show(menu, 0);
            qt_show(d.quick.0, 2);
        }
        model.power = None;
        d.render(&model);
        for part in d.battery.into_iter().chain(d.quick_power) {
            assert_eq!(part.get("visible"), 0);
        }
        model.power = Some(0);
        d.render(&model);
        for part in d.battery.into_iter().chain(d.quick_power) {
            assert_eq!(part.get("visible"), 1);
        }
        let file = format!("../../build/rust-{theme}-empty-battery.png");
        assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
        connection().observe(Some(false));
        model.power = Some(10);
        model.volume = Some((56, true));
        model.streaming = false;
        model.status = status();
        assert_eq!(model.status, "等待耳机连接");
        d.render(&model);
        for part in d.battery.into_iter().chain(d.quick_power) {
            assert_eq!(part.get("visible"), 0);
        }
        unsafe {
            qt_show(d.quick.0, 0);
            qt_show(menu, 2);
        }
        capture_menu("menu-muted");
        assert_eq!(d.menu.volume.bar.get("muted"), 1);
        assert_eq!(d.menu.volume.bar.get("value"), 56);
        let file = format!("../../build/rust-{theme}-waiting.png");
        assert!(unsafe { qt_capture(d.quick.0, c(&file).as_ptr()) });
        let file = format!("../../build/rust-{theme}-previous.png");
        assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
        assert!(unsafe { qt_test_monitor(d.monitor.0, false) });
        connection().observe(Some(false));
        let disconnected = Snapshot {
            history: Vec::new(),
            power: None,
            volume: Some((50, false)),
            status: status(),
            ..model
        };
        d.render(&disconnected);
        assert!(d.control.get() == Control::Bluetooth);
        assert_eq!(d.menu.bluetooth.get("visible"), 1);
        let file = format!("../../build/rust-{theme}-disconnected.png");
        assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
        assert!(unsafe { qt_test_monitor(d.monitor.0, false) });
        d.event(CONNECT, 0).unwrap();
        assert!(connection().dialing);
        d.render(&disconnected);
        assert!(d.control.get() == Control::Cancel);
        d.event(CONNECT, 0).unwrap();
        assert!(!connection().dialing);
        assert!(paused());
        let offline = Snapshot {
            volume: None,
            installed: false,
            streaming: false,
            power: None,
            history: Vec::new(),
            status: "未启用 L2HC 驱动".into(),
            action: Action::Configure,
            ..model
        };
        d.render(&offline);
        for (page, w) in [("offline", d.main), ("unavailable", d.quick)] {
            let file = format!("../../build/rust-{theme}-{page}.png");
            assert!(unsafe { qt_capture(w.0, c(&file).as_ptr()) });
        }
        for volume in [&d.volume, &d.quick_volume] {
            assert_eq!(volume.holder.get("enabled"), 0);
        }
        connection().observe(Some(true));
        connection().request(true);
        let missing = Snapshot {
            installed: true,
            action: Action::Connecting,
            ..offline
        };
        d.render(&missing);
        assert!(unsafe { qt_test_monitor(d.monitor.0, false) });
        assert_eq!(d.action.get(), Action::Connecting);
        unsafe { qt_show(menu, 2) }
        capture_menu("menu-repair");
        assert_eq!(d.menu.volume.holder.get("visible"), 0);
        assert_eq!(d.menu.bluetooth.get("visible"), 1);
        unsafe { qt_show(menu, 0) }
        for (page, w) in [("repair", d.main), ("repair-quick", d.quick)] {
            let file = format!("../../build/rust-{theme}-{page}.png");
            assert!(unsafe { qt_capture(w.0, c(&file).as_ptr()) });
        }
        assert!(d.control.get() == Control::Disconnect);
        model.power = Some(80);
        model.volume = Some((56, false));
        model.streaming = true;
        model.status = "L2HC 已启用   ·   960 kbps".into();
        d.render(&model);
        assert!(unsafe { qt_test_monitor(d.monitor.0, true) });
        let file = format!("../../build/rust-{theme}-resumed.png");
        assert!(unsafe { qt_capture(d.main.0, c(&file).as_ptr()) });
        unsafe { qt_show(d.quick.0, 0) }
    }
    d.render(&model);
    d.page(true);
    d.bitrate.set("currentIndex", 1);
    d.explain();
    assert_eq!(d.selected(), 960);
    let file = c(if SHARED_USB {
        "../../build/rust-shared-fixed960-settings.png"
    } else if USER_MODE {
        "../../build/rust-usermode-fixed960-settings.png"
    } else {
        "../../build/rust-fixed960-settings.png"
    });
    assert!(unsafe { qt_capture(d.main.0, file.as_ptr()) });
    if SHARED_USB {
        let previous = MODE.swap(960, SeqCst);
        connection().observe(Some(true));
        connection().resident = true;
        d.page(false);
        d.render(&model);
        assert_eq!(profile(), "96 kHz   /   24 bit   ·   960 kbps");
        let file = c("../../build/rust-shared-fixed960-home.png");
        assert!(unsafe { qt_capture(d.main.0, file.as_ptr()) });
        *connection() = Connection::new();
        MODE.store(previous, SeqCst);
        d.page(true);
    }
    d.sample.set("currentIndex", 1);
    d.populate(0);
    assert_eq!(d.selected(), 48);
    assert_eq!(d.bitrate.get("count"), 1);
    assert_eq!(d.apply.get("enabled"), 1);
    assert_eq!(d.volume.bar.get("value"), 56);
    unsafe {
        qt_delete(d.menu.window.0);
        qt_delete(d.quick.0);
        qt_delete(d.main.0);
    }
    shutdown();
}

// Time the synchronous work competing with input on the Qt thread.
// WA_DontShowOnScreen keeps the test window away from the user's desktop.
#[test]
#[ignore = "requires Windows audio service and Qt; run in release mode"]
fn drag_refresh_budget() {
    init();
    connection().request(true);
    STREAMING.store(true, SeqCst);
    let d = Dashboard::new();
    let now = Instant::now();
    *HISTORY.lock().unwrap() = (0..480)
        .map(|i| Sample {
            stamp: now - Duration::from_millis((480 - i) * 250),
            frames: 25 * (i + 1),
            rate: 960,
            high: (25 * i) as i32,
            low_frames: 0,
            down: 0,
            up: 0,
            pending: 1,
            peak: 5,
            late: 0,
            drops: 0,
            skipped: 0,
        })
        .collect();
    unsafe {
        qt_hidden(d.main.0);
        qt_show(d.main.0, 1);
    }
    d.refresh();
    let measure = |title: &str| {
        let mut timings = [0; 60];
        for time in &mut timings {
            let start = Instant::now();
            d.refresh();
            *time = start.elapsed().as_nanos();
        }
        timings.sort_unstable();
        println!(
            "{title} synchronous refresh ns: median={} p95={} max={}",
            timings[30], timings[56], timings[59]
        );
    };
    measure("main");
    unsafe { qt_test_drag(d.main.0, true) }
    // Force a battery poll to be due and check when it actually runs.
    d.power.last.set(None);
    measure("drag");
    let deferred = d.power.last.get().is_none();
    unsafe { qt_test_drag(d.main.0, false) }
    d.refresh();
    let resumed = d.power.last.get().is_some();
    STREAMING.store(false, SeqCst);
    unsafe {
        qt_delete(d.menu.window.0);
        qt_delete(d.quick.0);
        qt_delete(d.main.0);
    }
    shutdown();
    assert!(deferred, "device poll ran inside native move loop");
    assert_eq!(resumed, !USER_MODE, "unexpected battery polling after move");
}
