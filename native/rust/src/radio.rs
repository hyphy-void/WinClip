use anyhow::{Result, ensure};
use std::{
    fs::File,
    io,
    os::windows::{
        ffi::OsStringExt,
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    ptr::null,
};
use windows_sys::{
    Win32::{
        Devices::DeviceAndDriverInstallation::*,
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
// Keep only the last address for the playback worker's short retry wait.
thread_local! {
    static LAST_PEER: std::cell::Cell<u64> = const { std::cell::Cell::new(0) };
}
pub fn last_peer() -> u64 {
    LAST_PEER.get()
}
pub fn connected(address: u64) -> Option<bool> {
    use windows_sys::Win32::Devices::Bluetooth::{BLUETOOTH_DEVICE_INFO, BluetoothGetDeviceInfo};
    if address == 0 {
        return None;
    }
    let mut info = BLUETOOTH_DEVICE_INFO {
        dwSize: size_of::<BLUETOOTH_DEVICE_INFO>() as u32,
        ..Default::default()
    };
    info.Address.Anonymous.ullLong = address;
    let rc = unsafe { BluetoothGetDeviceInfo(std::ptr::null_mut(), &mut info) };
    (rc == ERROR_SUCCESS).then_some(info.fConnected != 0)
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
pub fn name() -> Option<String> {
    let node = peer_node(peer().0, r"BTHENUM\DEV_", r"\")?;
    let key = DEVPROPKEY {
        fmtid: GUID::from_u128(0xa45c254e_df1c_4efd_8020_67d146a850e0),
        pid: 14,
    };
    let mut buf = [0u16; 256];
    let (mut size, mut ty) = (std::mem::size_of_val(&buf) as u32, 0);
    unsafe {
        if CM_Get_DevNode_PropertyW(node, &key, &mut ty, buf.as_mut_ptr().cast(), &mut size, 0) != 0
            || ty != windows_sys::Win32::Devices::Properties::DEVPROP_TYPE_STRING
        {
            return None;
        }
    }
    let s = String::from_utf16_lossy(&buf[..buf.iter().position(|c| *c == 0)?]);
    let name = s.trim();
    (!name.is_empty()).then(|| name.to_owned())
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
        LAST_PEER.set(address);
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
