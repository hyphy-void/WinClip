use anyhow::{Result, ensure};
use std::{
    fs::File,
    io,
    os::windows::{
        ffi::{OsStrExt, OsStringExt},
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    ptr::null,
};
use windows_sys::{
    Wdk::Devices::Bluetooth::DEVPKEY_Bluetooth_DeviceAddress,
    Win32::{
        Devices::DeviceAndDriverInstallation::*,
        Devices::Properties::{
            DEVPKEY_Device_FriendlyName, DEVPKEY_Device_InstanceId, DEVPROP_TYPE_STRING,
        },
        Foundation::*,
        Networking::WinSock::*,
        Storage::FileSystem::FILE_FLAG_OVERLAPPED,
        System::{Com::BLOB, IO::*, Threading::CreateEventW},
    },
    core::GUID,
};

pub struct Radio(File);
// The same headset can disconnect and reconnect between two dashboard ticks.
static PEER: std::sync::Mutex<(u64, u64)> = std::sync::Mutex::new((0, 0));
pub fn connected(address: u64) -> Option<bool> {
    connected_on(std::ptr::null_mut(), address)
}
fn connected_on(radio: HANDLE, address: u64) -> Option<bool> {
    use windows_sys::Win32::Devices::Bluetooth::{BLUETOOTH_DEVICE_INFO, BluetoothGetDeviceInfo};
    if address == 0 {
        return None;
    }
    let mut info = BLUETOOTH_DEVICE_INFO {
        dwSize: size_of::<BLUETOOTH_DEVICE_INFO>() as u32,
        ..Default::default()
    };
    info.Address.Anonymous.ullLong = address;
    let rc = unsafe { BluetoothGetDeviceInfo(radio, &mut info) };
    (rc == ERROR_SUCCESS).then_some(info.fConnected != 0)
}

pub fn request_disconnect() -> Result<()> {
    let target =
        installed_peer().ok_or_else(|| anyhow::anyhow!("无法确认目标耳机，请打开蓝牙设置"))?;
    let mut state = crate::connection();
    ensure!(state.online == Some(true), "耳机当前未连接");
    state.request(false);
    state.disconnect = Some(target);
    Ok(())
}

// BluetoothFindFirstRadio returns a radio handle and a separately owned
// enumeration handle. Only send the address to its connected local radio.
fn connected_radio(address: u64) -> Result<OwnedHandle> {
    use windows_sys::Win32::Devices::Bluetooth::*;
    ensure!(installed_peer() == Some(address), "headset changed");
    let params = BLUETOOTH_FIND_RADIO_PARAMS {
        dwSize: size_of::<BLUETOOTH_FIND_RADIO_PARAMS>() as u32,
    };
    let mut handle = std::ptr::null_mut();
    unsafe {
        let find = BluetoothFindFirstRadio(&params, &mut handle);
        if find.is_null() {
            return Err(io::Error::last_os_error().into());
        }
        let result = loop {
            let radio = OwnedHandle::from_raw_handle(handle);
            if connected_on(radio.as_raw_handle(), address) == Some(true) {
                break Ok(radio);
            }
            if BluetoothFindNextRadio(find, &mut handle) == 0 {
                break Err(anyhow::anyhow!("no connected radio for this headset"));
            }
        };
        BluetoothFindRadioClose(find);
        result
    }
}

fn disconnect_device(address: u64) -> Result<()> {
    const IOCTL_BTH_DISCONNECT_DEVICE: u32 = 0x41000c; // bthioctl.h, BTH_CTL(3)
    let radio = connected_radio(address)?;
    let mut used = 0;
    unsafe {
        if DeviceIoControl(
            radio.as_raw_handle(),
            IOCTL_BTH_DISCONNECT_DEVICE,
            (&raw const address).cast(),
            size_of::<u64>() as u32,
            std::ptr::null_mut(),
            0,
            &mut used,
            std::ptr::null_mut(),
        ) == 0
        {
            return Err(io::Error::last_os_error().into());
        }
    }
    Ok(())
}

#[test]
#[ignore = "read-only follow check requiring an online L2hcBth headset"]
fn follow_connected_headset_without_opening_media() {
    use crate::{Connection, STOP, SeqCst, connection};
    let _guard = crate::SUPERVISOR_TEST.lock().unwrap();
    let address = installed_peer().unwrap();
    let radio = connected_radio(address).unwrap();
    assert_eq!(connected_on(radio.as_raw_handle(), address), Some(true));
    assert!(connected_radio(address ^ 1).is_err());
    *connection() = Connection::new();
    let thread = std::thread::spawn(monitor);
    for _ in 0..30 {
        if connection().requested {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    let started = connection().requested;
    std::thread::sleep(std::time::Duration::from_millis(700));
    STOP.store(true, SeqCst);
    thread.join().unwrap();
    STOP.store(false, SeqCst);
    assert!(started);
    assert!(!crate::paused());
    assert_eq!(peer(), (0, 0));
}

// Independent of the dashboard and of blocking handshakes. The file handle
// for L2hcBth is opened exclusively by the playback worker, never by this poll.
pub fn monitor() {
    use crate::{Duration, STOP, SeqCst, connection, sleep};
    let mut last = None;
    while !STOP.load(SeqCst) {
        let target = installed_peer();
        let online = target.or(last).and_then(connected);
        // A missing interface may still let us detect the old device going
        // offline, but must never trigger playback on a stale address.
        let action = {
            let mut state = connection();
            if target.is_some() && last.is_some() && target != last {
                state.observe(Some(false));
            }
            if target.is_some() || online == Some(false) {
                state.observe(online);
            }
            if target.is_some() {
                last = target;
            }
            state.disconnect.filter(|_| !state.busy)
        };
        if let Some(address) = action {
            let result = if connected(address) == Some(false) {
                Ok(())
            } else {
                disconnect_device(address)
            };
            let mut offline = connected(address) == Some(false);
            for _ in 0..30 {
                if offline || result.is_err() || STOP.load(SeqCst) {
                    break;
                }
                sleep(Duration::from_millis(100));
                offline = connected(address) == Some(false);
            }
            let mut state = connection();
            state.disconnect = None;
            if offline {
                state.observe(Some(false));
            } else {
                state.request(true); // Link stayed up, so restore audio.
                drop(state);
                crate::write_log(&format!("Bluetooth disconnect unconfirmed: {result:?}"));
            }
            crate::tray::refresh();
        }
        sleep(Duration::from_millis(300));
    }
}
impl Drop for Radio {
    fn drop(&mut self) {
        PEER.lock().unwrap().0 = 0;
    }
}
pub fn peer() -> (u64, u64) {
    *PEER.lock().unwrap()
}
fn peer_node(peer: u64, prefix: &str, suffix: &str) -> Option<u32> {
    if peer == 0 {
        return None;
    }
    let needle = format!("{peer:012X}{suffix}");
    let flags = CM_GETIDLIST_FILTER_PRESENT | CM_GETIDLIST_FILTER_ENUMERATOR;
    let filter = windows_sys::core::w!("BTHENUM");
    unsafe {
        let mut n = 0;
        if CM_Get_Device_ID_List_SizeW(&mut n, filter, flags) != 0 {
            return None;
        }
        let mut buf = vec![0; n as usize];
        if CM_Get_Device_ID_ListW(filter, buf.as_mut_ptr(), n, flags) != 0 {
            return None;
        }
        let mut matches = buf.split(|v| *v == 0).filter(|v| {
            let s = String::from_utf16_lossy(v).to_ascii_uppercase();
            s.starts_with(prefix) && s.contains(&needle)
        });
        let mut id = matches.next()?.to_vec();
        if matches.next().is_some() {
            return None;
        }
        id.push(0);
        let mut node = 0;
        if CM_Locate_DevNodeW(&mut node, id.as_ptr(), 0) != 0 {
            return None;
        }
        Some(node)
    }
}
fn node_string(node: u32, key: &DEVPROPKEY) -> Option<String> {
    let mut buf = [0u16; 256];
    let (mut size, mut ty) = (std::mem::size_of_val(&buf) as u32, 0);
    unsafe {
        if CM_Get_DevNode_PropertyW(node, key, &mut ty, buf.as_mut_ptr().cast(), &mut size, 0)
            != CR_SUCCESS
            || ty != DEVPROP_TYPE_STRING
        {
            return None;
        }
    }
    let s = String::from_utf16_lossy(&buf[..buf.iter().position(|c| *c == 0)?]);
    let name = s.trim();
    (!name.is_empty()).then(|| name.to_owned())
}

// Resolve only the unique L2hcBth interface. Opening Radio would take the
// exclusive handle and publish a live peer even when playback was cancelled.
pub fn installed_peer() -> Option<u64> {
    let path: Vec<_> = device().ok()?.encode_wide().chain([0]).collect();
    let mut id = [0u16; MAX_DEVICE_ID_LEN as usize];
    let (mut size, mut ty, mut node) = (size_of_val(&id) as u32, 0, 0);
    unsafe {
        if CM_Get_Device_Interface_PropertyW(
            path.as_ptr(),
            &DEVPKEY_Device_InstanceId,
            &mut ty,
            id.as_mut_ptr().cast(),
            &mut size,
            0,
        ) != CR_SUCCESS
            || ty != DEVPROP_TYPE_STRING
            || CM_Locate_DevNodeW(&mut node, id.as_ptr(), 0) != CR_SUCCESS
        {
            return None;
        }
    }
    let address = node_string(node, &DEVPKEY_Bluetooth_DeviceAddress)?;
    if address.len() != 12 || !address.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    u64::from_str_radix(&address, 16).ok()
}

pub fn name() -> Option<String> {
    let address = match peer().0 {
        0 => installed_peer()?,
        active => active,
    };
    peer_name(address)
}

fn peer_name(address: u64) -> Option<String> {
    let node = peer_node(address, r"BTHENUM\DEV_", r"\")?;
    node_string(node, &DEVPKEY_Device_FriendlyName)
}

// Shared USB has no L2hcBth interface. Resolve the same paired headset as
// the shared bridge, even while Windows is rebuilding its Bluetooth nodes.
pub fn freeclip_name() -> Option<String> {
    let selected = crate::connection().headset;
    let address = selected.or_else(|| freeclip().ok())?.address;
    peer_name(address).or_else(|| {
        let info = paired_info(address).ok()?;
        let end = info.szName.iter().position(|&c| c == 0)?;
        let name = String::from_utf16_lossy(&info.szName[..end]);
        let name = name.trim();
        (!name.is_empty()).then(|| name.to_owned())
    })
}
#[test]
#[ignore = "requires a configured L2hcBth headset with a Windows friendly name"]
fn disconnected_headset_name() {
    assert_eq!(peer(), (0, 0));
    assert!(name().is_some_and(|s| !s.is_empty()));
    assert_eq!(peer(), (0, 0));
}
// Query only the hands-free service belonging to the active KMDF peer.
pub fn battery(peer: u64) -> Option<u8> {
    let node = peer_node(peer, r"BTHENUM\{0000111E-", "_")?;
    unsafe {
        let key = DEVPROPKEY {
            fmtid: GUID::from_u128(0x104ea319_6ee2_4701_bd47_8ddbf425bbe5),
            pid: 2,
        };
        let (mut size, mut ty, mut value) = (1, 0, 0);
        (CM_Get_DevNode_PropertyW(node, &key, &mut ty, &mut value, &mut size, 0) == 0
            && size == 1
            && value <= 100)
            .then_some(value)
    }
}
pub fn device() -> Result<std::ffi::OsString> {
    unsafe {
        let guid = GUID::from_u128(0xf71e4674_837e_440c_8678_7771ab1787b3);
        let mut n = 0;
        ensure!(CM_Get_Device_Interface_List_SizeW(&mut n, &guid, null(), 0) == 0);
        let mut buf = vec![0; n as usize];
        ensure!(CM_Get_Device_Interface_ListW(&guid, null(), buf.as_mut_ptr(), n, 0) == 0);
        let paths: Vec<_> = buf.split(|x| *x == 0).filter(|s| !s.is_empty()).collect();
        ensure!(paths.len() == 1, "L2hcBth interfaces: {}", paths.len());
        Ok(std::ffi::OsString::from_wide(paths[0]))
    }
}
impl Radio {
    pub fn new() -> Result<Self> {
        let r = Self(
            File::options()
                .read(true)
                .write(true)
                .share_mode(0)
                .custom_flags(FILE_FLAG_OVERLAPPED)
                .open(device()?)?,
        );
        let address = u64::from_le_bytes(
            r.call(0, &[], 8)?
                .try_into()
                .map_err(|_| anyhow::anyhow!("invalid address"))?,
        );
        ensure!((1..1 << 48).contains(&address));
        let mut peer = PEER.lock().unwrap();
        *peer = (address, peer.1.wrapping_add(1));
        Ok(r)
    }
    pub fn call(&self, op: u32, data: &[u8], size: u32) -> io::Result<Vec<u8>> {
        unsafe {
            let event = CreateEventW(null(), 1, 0, null());
            if event.is_null() {
                return Err(io::Error::last_os_error());
            }
            let _event = OwnedHandle::from_raw_handle(event);
            let mut ov = OVERLAPPED {
                hEvent: event,
                ..Default::default()
            };
            let mut out = vec![0u8; size as usize];
            let mut used = 0;
            let h = self.0.as_raw_handle();
            if DeviceIoControl(
                h,
                0x22e000 + 4 * op,
                data.as_ptr().cast(),
                data.len() as _,
                if size == 0 {
                    std::ptr::null_mut()
                } else {
                    out.as_mut_ptr().cast()
                },
                size,
                &mut used,
                &mut ov,
            ) == 0
                && (GetLastError() != ERROR_IO_PENDING
                    || GetOverlappedResult(h, &ov, &mut used, 1) == 0)
            {
                return Err(io::Error::last_os_error());
            }
            if used > size {
                return Err(io::ErrorKind::InvalidData.into());
            }
            out.truncate(used as _);
            Ok(out)
        }
    }
    pub fn open(&self, slot: u8) -> Result<usize> {
        let bytes = self.call(2, &[slot], 2)?;
        ensure!(bytes.len() == 2);
        let mtu = u16::from_le_bytes([bytes[0], bytes[1]]) as usize;
        ensure!((48..=2048).contains(&mtu));
        Ok(mtu)
    }
}
#[repr(C, packed)]
struct Record {
    version: *mut u32,
    handle: *mut usize,
    reserved: [u32; 6],
    len: u32,
    data: [u8; 23],
}
pub fn advertised<T>(run: impl FnOnce() -> Result<T>) -> Result<T> {
    let mut version = 1;
    let mut handle = 0;
    let mut rec = Record {
        version: &mut version,
        handle: &mut handle,
        reserved: [0; 6],
        len: 23,
        data: [
            0x35, 21, 9, 0, 1, 53, 3, 25, 254, 53, 9, 0, 5, 53, 3, 25, 16, 2, 9, 255, 255, 8, 1,
        ],
    };
    let mut blob = BLOB {
        cbSize: size_of::<Record>() as _,
        pBlobData: (&raw mut rec).cast(),
    };
    let query = WSAQUERYSETW {
        dwSize: size_of::<WSAQUERYSETW>() as _,
        dwNameSpace: 16,
        lpBlob: &mut blob,
        ..Default::default()
    };
    unsafe {
        ensure!(WSAStartup(0x202, &mut WSADATA::default()) == 0);
        if WSASetServiceW(&query, 0, 0) != 0 {
            let err = WSAGetLastError();
            WSACleanup();
            anyhow::bail!("SDP {err}")
        }
        let result = run();
        let rc = WSASetServiceW(&query, 2, 0);
        WSACleanup();
        ensure!(rc == 0, "SDP cleanup");
        result
    }
}

pub fn stock_sink(peer: u64) -> bool {
    use windows_sys::Win32::Devices::Properties::DEVPKEY_Device_Service;
    peer_node(peer, r"BTHENUM\{0000110B-0000-1000-8000-00805F9B34FB}", "_")
        .and_then(|node| node_string(node, &DEVPKEY_Device_Service))
        .is_some_and(|service| service.eq_ignore_ascii_case("BthA2dp"))
}

// Resolve the target again after Windows retakes the USB radio. Device
// instance handles from a previous PnP enumeration cannot be cached.
pub fn call_nodes(peer: u64) -> (Option<u32>, Option<u32>) {
    (
        peer_node(peer, r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}", "_"),
        peer_node(peer, r"BTHENUM\{0000110B-0000-1000-8000-00805F9B34FB}", "_"),
    )
}

// With the shared controller Windows removes the MMDevice on disconnect,
// but the paired hands-free driver's Wave filter stays registered. Resolve
// it afresh below this peer's service, never by display name or default mic.
pub fn reconnect_hands_free(peer: u64) -> Result<()> {
    use windows::Win32::Media::KernelStreaming::*;
    const IOCTL_KS_PROPERTY: u32 = 0x002f0003;
    let service = call_nodes(peer)
        .0
        .ok_or_else(|| anyhow::anyhow!("未找到耳机免提服务"))?;
    let category = GUID::from_u128(KSCATEGORY_AUDIO.to_u128());
    let mut child = 0;
    let mut paths = Vec::new();
    unsafe {
        ensure!(
            CM_Get_Child(&mut child, service, 0) == CR_SUCCESS,
            "未找到免提音频设备"
        );
        loop {
            if let Some(id) = node_string(child, &DEVPKEY_Device_InstanceId)
                && id
                    .to_ascii_uppercase()
                    .starts_with(r"BTHHFENUM\BTHHFPAUDIO\")
            {
                let id: Vec<_> = id.encode_utf16().chain([0]).collect();
                let mut n = 0;
                ensure!(
                    CM_Get_Device_Interface_List_SizeW(&mut n, &category, id.as_ptr(), 0)
                        == CR_SUCCESS
                );
                let mut buf = vec![0; n as usize];
                ensure!(
                    CM_Get_Device_Interface_ListW(&category, id.as_ptr(), buf.as_mut_ptr(), n, 0)
                        == CR_SUCCESS
                );
                for path in buf.split(|&c| c == 0) {
                    if String::from_utf16_lossy(path)
                        .to_ascii_lowercase()
                        .ends_with(r"\wave")
                    {
                        paths.push(std::ffi::OsString::from_wide(path));
                    }
                }
            }
            let prev = child;
            if CM_Get_Sibling(&mut child, prev, 0) != CR_SUCCESS {
                break;
            }
        }
        ensure!(paths.len() == 1, "免提音频接口数量异常: {}", paths.len());
        let filter = File::options().read(true).write(true).open(&paths[0])?;
        let mut property = KSIDENTIFIER::default();
        property.Anonymous.Anonymous = KSIDENTIFIER_0_0 {
            Set: KSPROPSETID_BtAudio,
            Id: KSPROPERTY_ONESHOT_RECONNECT.0 as u32,
            Flags: KSPROPERTY_TYPE_GET,
        };
        let mut used = 0;
        if DeviceIoControl(
            filter.as_raw_handle(),
            IOCTL_KS_PROPERTY,
            (&raw const property).cast(),
            size_of_val(&property) as u32,
            std::ptr::null_mut(),
            0,
            &mut used,
            std::ptr::null_mut(),
        ) == 0
        {
            return Err(io::Error::last_os_error().into());
        }
    }
    Ok(())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FreeClip {
    pub address: u64,
    pub model: &'static str,
}

// Match the entire paired name, as in player/launch.py. The original
// FreeClip usually has no generation suffix. Never guess from a MAC prefix.
pub fn freeclip_model(name: &str) -> Option<&'static str> {
    let name = name.trim();
    if name.eq_ignore_ascii_case("HUAWEI FreeClip")
        || name.eq_ignore_ascii_case("HUAWEI FreeClip 1")
    {
        Some("FreeClip 1")
    } else if name.eq_ignore_ascii_case("HUAWEI FreeClip 2") {
        Some("FreeClip 2")
    } else {
        None
    }
}

#[test]
fn paired_freeclip_models() {
    assert_eq!(freeclip_model(" HUAWEI FreeClip "), Some("FreeClip 1"));
    assert_eq!(freeclip_model("Huawei FreeClip 1"), Some("FreeClip 1"));
    assert_eq!(freeclip_model("HUAWEI FREECLIP 2"), Some("FreeClip 2"));
    for name in [
        "HUAWEI FreeClip 20",
        "HUAWEI FreeClip 2 (L2HC)",
        "My FreeClip",
        "HUAWEI FreeBuds",
    ] {
        assert_eq!(freeclip_model(name), None);
    }
}

pub fn freeclip() -> Result<FreeClip> {
    use windows_sys::Win32::Devices::Bluetooth::*;
    let params = BLUETOOTH_DEVICE_SEARCH_PARAMS {
        dwSize: size_of::<BLUETOOTH_DEVICE_SEARCH_PARAMS>() as u32,
        fReturnAuthenticated: 1,
        fReturnConnected: 1,
        fReturnRemembered: 1,
        ..Default::default()
    };
    let mut info = BLUETOOTH_DEVICE_INFO {
        dwSize: size_of::<BLUETOOTH_DEVICE_INFO>() as u32,
        ..Default::default()
    };
    let mut peers = vec![];
    unsafe {
        let find = BluetoothFindFirstDevice(&params, &mut info);
        ensure!(!find.is_null(), "未找到 Windows 已配对的蓝牙设备");
        loop {
            let end = info
                .szName
                .iter()
                .position(|&c| c == 0)
                .unwrap_or(info.szName.len());
            if info.fAuthenticated != 0
                && let Some(model) = freeclip_model(&String::from_utf16_lossy(&info.szName[..end]))
            {
                peers.push(FreeClip {
                    address: info.Address.Anonymous.ullLong,
                    model,
                });
            }
            if BluetoothFindNextDevice(find, &mut info) == 0 {
                let code = GetLastError();
                BluetoothFindDeviceClose(find);
                ensure!(code == ERROR_NO_MORE_ITEMS, "蓝牙设备枚举失败 {code}");
                break;
            }
        }
    }
    peers.sort_unstable_by_key(|peer| peer.address);
    peers.dedup();
    ensure!(
        peers.len() == 1,
        "请在 Windows 中仅配对一副 FreeClip 或 FreeClip 2"
    );
    Ok(peers[0])
}

// Once disable succeeds we must finish enabling the same service even if the
// Bluetooth link drops or the player is already shutting down.
fn cycle_sink(mut set: impl FnMut(bool) -> u32, mut delay: impl FnMut()) -> Result<()> {
    let rc = set(false);
    ensure!(rc == ERROR_SUCCESS, "A2DP service disable {rc}");
    let mut rc = set(true);
    for _ in 0..2 {
        if rc == ERROR_SUCCESS {
            return Ok(());
        }
        delay();
        rc = set(true);
    }
    ensure!(rc == ERROR_SUCCESS, "A2DP service enable {rc}");
    Ok(())
}

const AUDIO_SINK: GUID = GUID::from_u128(0x0000110b_0000_1000_8000_00805f9b34fb);
fn paired_info(peer: u64) -> Result<windows_sys::Win32::Devices::Bluetooth::BLUETOOTH_DEVICE_INFO> {
    use windows_sys::Win32::Devices::Bluetooth::*;
    let mut info = BLUETOOTH_DEVICE_INFO {
        dwSize: size_of::<BLUETOOTH_DEVICE_INFO>() as u32,
        ..Default::default()
    };
    info.Address.Anonymous.ullLong = peer;
    ensure!(
        unsafe { BluetoothGetDeviceInfo(std::ptr::null_mut(), &mut info) } == ERROR_SUCCESS
            && info.fAuthenticated != 0,
        "Headset no longer paired"
    );
    Ok(info)
}

pub fn refresh_stock_sink(peer: u64) -> Result<()> {
    use windows_sys::Win32::Devices::Bluetooth::*;
    let info = paired_info(peer)?;
    ensure!(
        info.fConnected != 0 && stock_sink(peer),
        "Stock headset changed"
    );
    let marker = crate::home().join("pending-stock-sink");
    std::fs::write(&marker, format!("{peer:012X}"))?;
    let mut disabled = false;
    let result = cycle_sink(
        |enable| {
            let state = if enable {
                BLUETOOTH_SERVICE_ENABLE
            } else {
                BLUETOOTH_SERVICE_DISABLE
            };
            let rc = unsafe {
                BluetoothSetServiceState(std::ptr::null_mut(), &info, &AUDIO_SINK, state)
            };
            if rc == ERROR_SUCCESS {
                disabled = !enable;
            }
            rc
        },
        || std::thread::sleep(std::time::Duration::from_millis(300)),
    );
    if !disabled {
        let _ = std::fs::remove_file(marker);
    }
    result
}

// Recover an interrupted service refresh only for the configured headset.
pub fn complete_pending_sink(peer: u64) -> Result<()> {
    use windows_sys::Win32::Devices::Bluetooth::*;
    let marker = crate::home().join("pending-stock-sink");
    if std::fs::read_to_string(&marker).ok().as_deref() != Some(&format!("{peer:012X}")) {
        return Ok(());
    }
    if !stock_sink(peer) && installed_peer().is_none() {
        let info = paired_info(peer)?;
        let rc = unsafe {
            BluetoothSetServiceState(
                std::ptr::null_mut(),
                &info,
                &AUDIO_SINK,
                BLUETOOTH_SERVICE_ENABLE,
            )
        };
        ensure!(
            rc == ERROR_SUCCESS || stock_sink(peer),
            "A2DP service recovery {rc}"
        );
    }
    std::fs::remove_file(marker)?;
    Ok(())
}

#[test]
fn service_refresh_always_pairs_disable_with_enable() {
    let mut calls = vec![];
    let result = cycle_sink(
        |enable| {
            calls.push(enable);
            if calls.len() == 2 { 170 } else { 0 }
        },
        || {},
    );
    assert!(result.is_ok());
    assert_eq!(calls, [false, true, true]);
    calls.clear();
    assert!(
        cycle_sink(
            |enable| {
                calls.push(enable);
                5
            },
            || {}
        )
        .is_err()
    );
    assert_eq!(calls, [false]);
}
