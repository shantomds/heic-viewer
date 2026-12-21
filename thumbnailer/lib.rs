//! File Explorer thumbnail provider for HEIC/HEIF photos and HEVC videos.
//!
//! Explorer loads this DLL, hands it a file path (IInitializeWithFile) and asks for a
//! thumbnail (IThumbnailProvider). The picture itself is made by
//! `..\app\HEIC Viewer\HEIC Viewer.exe --serve`, one warm process reused for every file
//! (protocol: see thumbs.py); this DLL turns its reply into an HBITMAP.
//! No dependencies: the COM objects are hand-written vtables.
#![allow(non_snake_case, clippy::missing_safety_doc)]

use std::ffi::c_void;
use std::mem::offset_of;
use std::os::windows::ffi::OsStringExt;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::io::{Read, Write};
use std::os::windows::io::AsRawHandle;
use std::sync::atomic::{AtomicI32, AtomicU32, AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

type HRESULT = i32;
const S_OK: HRESULT = 0;
const S_FALSE: HRESULT = 1;
const E_NOINTERFACE: HRESULT = 0x8000_4002u32 as i32;
const E_POINTER: HRESULT = 0x8000_4003u32 as i32;
const E_FAIL: HRESULT = 0x8000_4005u32 as i32;
const E_UNEXPECTED: HRESULT = 0x8000_FFFFu32 as i32;
const CLASS_E_NOAGGREGATION: HRESULT = 0x8004_0110u32 as i32;
const CLASS_E_CLASSNOTAVAILABLE: HRESULT = 0x8004_0111u32 as i32;

#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct GUID {
    d1: u32,
    d2: u16,
    d3: u16,
    d4: [u8; 8],
}

const IID_IUNKNOWN: GUID = GUID { d1: 0x00000000, d2: 0, d3: 0, d4: [0xC0, 0, 0, 0, 0, 0, 0, 0x46] };
const IID_ICLASSFACTORY: GUID = GUID { d1: 0x00000001, d2: 0, d3: 0, d4: [0xC0, 0, 0, 0, 0, 0, 0, 0x46] };
const IID_ITHUMBNAILPROVIDER: GUID =
    GUID { d1: 0xe357fccd, d2: 0xa995, d3: 0x4576, d4: [0xb0, 0x1f, 0x23, 0x46, 0x30, 0x15, 0x4e, 0x96] };
const IID_IINITIALIZEWITHFILE: GUID =
    GUID { d1: 0xb7d14566, d2: 0x0509, d3: 0x4cce, d4: [0xa7, 0x1f, 0x0a, 0x55, 0x42, 0x33, 0xbd, 0x9b] };
/// {7B3E6A52-4C1D-4E8A-9F2B-6D5C3A1E8F47} - must match register_thumbnails.ps1
const CLSID_HEIC_THUMB: GUID =
    GUID { d1: 0x7B3E6A52, d2: 0x4C1D, d3: 0x4E8A, d4: [0x9F, 0x2B, 0x6D, 0x5C, 0x3A, 0x1E, 0x8F, 0x47] };

#[link(name = "kernel32")]
extern "system" {
    fn GetModuleFileNameW(hmodule: *mut c_void, buf: *mut u16, size: u32) -> u32;
    fn PeekNamedPipe(pipe: *mut c_void, buf: *mut c_void, size: u32, read: *mut u32, avail: *mut u32,
                     left: *mut u32) -> i32;
}
#[link(name = "gdi32")]
extern "system" {
    fn CreateDIBSection(hdc: *mut c_void, bmi: *const BitmapInfo, usage: u32, bits: *mut *mut c_void,
                        section: *mut c_void, offset: u32) -> *mut c_void;
}

#[repr(C)]
struct BitmapInfo {
    biSize: u32,
    biWidth: i32,
    biHeight: i32,
    biPlanes: u16,
    biBitCount: u16,
    biCompression: u32,
    biSizeImage: u32,
    biXPelsPerMeter: i32,
    biYPelsPerMeter: i32,
    biClrUsed: u32,
    biClrImportant: u32,
    colors: [u32; 1],
}

static HMODULE: AtomicUsize = AtomicUsize::new(0);
static LIVE: AtomicI32 = AtomicI32::new(0); // live objects + server locks

/// Appends a line to %TEMP%\heic_thumb.log (kept under ~1 MB).
fn log(msg: &str) {
    let p = std::env::temp_dir().join("heic_thumb.log");
    if std::fs::metadata(&p).map(|m| m.len() > 1_000_000).unwrap_or(false) {
        let _ = std::fs::remove_file(&p);
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&p) {
        let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
        let _ = writeln!(f, "{t} pid={} {msg}", std::process::id());
    }
}

// ---------------- vtables ----------------
#[repr(C)]
struct UnknownVtbl {
    query_interface: unsafe extern "system" fn(*mut c_void, *const GUID, *mut *mut c_void) -> HRESULT,
    add_ref: unsafe extern "system" fn(*mut c_void) -> u32,
    release: unsafe extern "system" fn(*mut c_void) -> u32,
}
#[repr(C)]
struct FactoryVtbl {
    unk: UnknownVtbl,
    create_instance: unsafe extern "system" fn(*mut c_void, *mut c_void, *const GUID, *mut *mut c_void) -> HRESULT,
    lock_server: unsafe extern "system" fn(*mut c_void, i32) -> HRESULT,
}
#[repr(C)]
struct ThumbVtbl {
    unk: UnknownVtbl,
    get_thumbnail: unsafe extern "system" fn(*mut c_void, u32, *mut *mut c_void, *mut u32) -> HRESULT,
}
#[repr(C)]
struct InitVtbl {
    unk: UnknownVtbl,
    initialize: unsafe extern "system" fn(*mut c_void, *const u16, u32) -> HRESULT,
}

// ---------------- class factory (static singleton) ----------------
#[repr(C)]
struct Factory {
    vtbl: &'static FactoryVtbl,
}
static FACTORY_VTBL: FactoryVtbl = FactoryVtbl {
    unk: UnknownVtbl { query_interface: factory_qi, add_ref: factory_add_ref, release: factory_release },
    create_instance: factory_create_instance,
    lock_server: factory_lock_server,
};
static FACTORY: Factory = Factory { vtbl: &FACTORY_VTBL };

unsafe extern "system" fn factory_qi(this: *mut c_void, riid: *const GUID, ppv: *mut *mut c_void) -> HRESULT {
    if ppv.is_null() || riid.is_null() {
        return E_POINTER;
    }
    if *riid == IID_IUNKNOWN || *riid == IID_ICLASSFACTORY {
        *ppv = this;
        return S_OK;
    }
    *ppv = std::ptr::null_mut();
    E_NOINTERFACE
}
unsafe extern "system" fn factory_add_ref(_: *mut c_void) -> u32 {
    2
}
unsafe extern "system" fn factory_release(_: *mut c_void) -> u32 {
    1
}
unsafe extern "system" fn factory_lock_server(_: *mut c_void, lock: i32) -> HRESULT {
    if lock != 0 {
        LIVE.fetch_add(1, Ordering::SeqCst);
    } else {
        LIVE.fetch_sub(1, Ordering::SeqCst);
    }
    S_OK
}
unsafe extern "system" fn factory_create_instance(_: *mut c_void, outer: *mut c_void, riid: *const GUID,
                                                  ppv: *mut *mut c_void) -> HRESULT {
    if ppv.is_null() {
        return E_POINTER;
    }
    *ppv = std::ptr::null_mut();
    if !outer.is_null() {
        return CLASS_E_NOAGGREGATION;
    }
    let obj = Box::into_raw(Box::new(Provider {
        thumb: &THUMB_VTBL,
        init: &INIT_VTBL,
        refs: AtomicU32::new(1),
        path: Mutex::new(None),
    }));
    LIVE.fetch_add(1, Ordering::SeqCst);
    let hr = provider_qi(obj as *mut c_void, riid, ppv);
    provider_release(obj as *mut c_void);
    hr
}

// ---------------- thumbnail provider object ----------------
#[repr(C)]
struct Provider {
    thumb: &'static ThumbVtbl, // IUnknown + IThumbnailProvider live at offset 0
    init: &'static InitVtbl,   // IInitializeWithFile
    refs: AtomicU32,
    path: Mutex<Option<PathBuf>>,
}
static THUMB_VTBL: ThumbVtbl = ThumbVtbl {
    unk: UnknownVtbl { query_interface: provider_qi, add_ref: provider_add_ref, release: provider_release },
    get_thumbnail,
};
static INIT_VTBL: InitVtbl = InitVtbl {
    unk: UnknownVtbl { query_interface: init_qi, add_ref: init_add_ref, release: init_release },
    initialize,
};

unsafe fn from_init(this: *mut c_void) -> *mut c_void {
    (this as *mut u8).sub(offset_of!(Provider, init)) as *mut c_void
}

unsafe extern "system" fn provider_qi(this: *mut c_void, riid: *const GUID, ppv: *mut *mut c_void) -> HRESULT {
    if ppv.is_null() || riid.is_null() {
        return E_POINTER;
    }
    let p = this as *mut Provider;
    let r = *riid;
    *ppv = if r == IID_IUNKNOWN || r == IID_ITHUMBNAILPROVIDER {
        this
    } else if r == IID_IINITIALIZEWITHFILE {
        std::ptr::addr_of_mut!((*p).init) as *mut c_void
    } else {
        std::ptr::null_mut()
    };
    if (*ppv).is_null() {
        return E_NOINTERFACE;
    }
    (*p).refs.fetch_add(1, Ordering::SeqCst);
    S_OK
}
unsafe extern "system" fn provider_add_ref(this: *mut c_void) -> u32 {
    (*(this as *mut Provider)).refs.fetch_add(1, Ordering::SeqCst) + 1
}
unsafe extern "system" fn provider_release(this: *mut c_void) -> u32 {
    let p = this as *mut Provider;
    let n = (*p).refs.fetch_sub(1, Ordering::SeqCst) - 1;
    if n == 0 {
        drop(Box::from_raw(p));
        LIVE.fetch_sub(1, Ordering::SeqCst);
    }
    n
}
unsafe extern "system" fn init_qi(this: *mut c_void, riid: *const GUID, ppv: *mut *mut c_void) -> HRESULT {
    provider_qi(from_init(this), riid, ppv)
}
unsafe extern "system" fn init_add_ref(this: *mut c_void) -> u32 {
    provider_add_ref(from_init(this))
}
unsafe extern "system" fn init_release(this: *mut c_void) -> u32 {
    provider_release(from_init(this))
}

unsafe extern "system" fn initialize(this: *mut c_void, path: *const u16, _mode: u32) -> HRESULT {
    if path.is_null() {
        return E_POINTER;
    }
    let p = from_init(this) as *mut Provider;
    let mut len = 0;
    while *path.add(len) != 0 {
        len += 1;
    }
    let s = std::ffi::OsString::from_wide(std::slice::from_raw_parts(path, len));
    match (*p).path.lock() {
        Ok(mut g) if g.is_none() => {
            *g = Some(PathBuf::from(s));
            S_OK
        }
        _ => E_UNEXPECTED,
    }
}

unsafe extern "system" fn get_thumbnail(this: *mut c_void, cx: u32, phbmp: *mut *mut c_void,
                                        palpha: *mut u32) -> HRESULT {
    if phbmp.is_null() {
        return E_POINTER;
    }
    *phbmp = std::ptr::null_mut();
    let p = this as *mut Provider;
    let path = match (*p).path.lock() {
        Ok(g) => g.clone(),
        Err(_) => None,
    };
    let Some(path) = path else { return E_UNEXPECTED };
    // never let a panic unwind into Explorer
    let result = std::panic::catch_unwind(move || render(&path, cx.clamp(16, 2560)));
    let Ok(Some((w, h, pixels))) = result else {
        log("GetThumbnail failed");
        return E_FAIL;
    };

    let bmi = BitmapInfo {
        biSize: (std::mem::size_of::<BitmapInfo>() - 4) as u32,
        biWidth: w as i32,
        biHeight: -(h as i32), // top-down
        biPlanes: 1,
        biBitCount: 32,
        biCompression: 0, // BI_RGB
        biSizeImage: 0,
        biXPelsPerMeter: 0,
        biYPelsPerMeter: 0,
        biClrUsed: 0,
        biClrImportant: 0,
        colors: [0],
    };
    let mut bits: *mut c_void = std::ptr::null_mut();
    let hbmp = CreateDIBSection(std::ptr::null_mut(), &bmi, 0, &mut bits, std::ptr::null_mut(), 0);
    if hbmp.is_null() || bits.is_null() {
        return E_FAIL;
    }
    std::ptr::copy_nonoverlapping(pixels.as_ptr(), bits as *mut u8, pixels.len());
    *phbmp = hbmp;
    if !palpha.is_null() {
        *palpha = 1; // WTSAT_RGB
    }
    S_OK
}

fn helper_exe() -> Option<PathBuf> {
    let mut buf = [0u16; 1024];
    let n = unsafe { GetModuleFileNameW(HMODULE.load(Ordering::SeqCst) as *mut c_void, buf.as_mut_ptr(), 1024) };
    if n == 0 || n >= 1024 {
        return None;
    }
    let dll = PathBuf::from(std::ffi::OsString::from_wide(&buf[..n as usize]));
    // installed layout: the DLL sits next to HEIC Viewer.exe
    let dir = dll.parent()?;
    let exe = dir.join("HEIC Viewer.exe");
    if exe.exists() {
        return Some(exe);
    }
    // development layout: <root>\thumbnailer\heic_thumb.dll -> <root>\app\HEIC Viewer\HEIC Viewer.exe
    let exe = dir.parent()?.join("app").join("HEIC Viewer").join("HEIC Viewer.exe");
    exe.exists().then_some(exe)
}

/// The running helper process. It stays alive between files and exits by itself when idle.
struct Helper {
    child: Child,
    stdin: ChildStdin,
    stdout: ChildStdout,
}
static HELPER: Mutex<Option<Helper>> = Mutex::new(None);

impl Helper {
    fn start() -> Option<Helper> {
        let Some(exe) = helper_exe() else {
            log("helper exe not found");
            return None;
        };
        let spawned = Command::new(&exe)
            .arg("--serve")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(0x0800_0000 | 0x0000_4000) // CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
            .spawn();
        match spawned {
            Ok(mut child) => {
                let (stdin, stdout) = (child.stdin.take()?, child.stdout.take()?);
                Some(Helper { child, stdin, stdout })
            }
            Err(e) => {
                log(&format!("spawn failed: {e}"));
                None
            }
        }
    }

    /// Reads exactly `buf.len()` bytes, giving up at `deadline`. Polls rather than using a
    /// reader thread, because a thread must not outlive this DLL inside Explorer.
    fn read_exact(&mut self, buf: &mut [u8], deadline: Instant) -> Result<(), &'static str> {
        let mut done = 0;
        while done < buf.len() {
            let mut avail = 0u32;
            let ok = unsafe {
                PeekNamedPipe(self.stdout.as_raw_handle() as *mut c_void, std::ptr::null_mut(), 0,
                              std::ptr::null_mut(), &mut avail, std::ptr::null_mut())
            };
            if ok == 0 {
                return Err("helper closed");
            }
            if avail == 0 {
                if Instant::now() > deadline {
                    return Err("timeout");
                }
                std::thread::sleep(Duration::from_millis(1));
                continue;
            }
            let n = (avail as usize).min(buf.len() - done);
            match self.stdout.read(&mut buf[done..done + n]) {
                Ok(n) if n > 0 => done += n,
                _ => return Err("helper closed"),
            }
        }
        Ok(())
    }

    fn request(&mut self, line: &[u8]) -> Result<Option<(u32, u32, Vec<u8>)>, &'static str> {
        self.stdin.write_all(line).and_then(|_| self.stdin.flush()).map_err(|_| "helper closed")?;
        let deadline = Instant::now() + Duration::from_secs(30);
        let mut head = [0u8; 8];
        self.read_exact(&mut head, deadline)?;
        let w = u32::from_le_bytes([head[0], head[1], head[2], head[3]]);
        let h = u32::from_le_bytes([head[4], head[5], head[6], head[7]]);
        if w == 0 && h == 0 {
            return Ok(None); // the helper could not read this file
        }
        if w == 0 || h == 0 || w > 4096 || h > 4096 {
            return Err("bad reply");
        }
        let mut pixels = vec![0u8; (w * h * 4) as usize];
        self.read_exact(&mut pixels, deadline)?;
        Ok(Some((w, h, pixels)))
    }
}

/// Asks the helper for a thumbnail: (width, height, BGRA pixels).
fn render(path: &PathBuf, size: u32) -> Option<(u32, u32, Vec<u8>)> {
    let line = format!("{size}\t{}\n", path.to_str()?);
    let mut guard = HELPER.lock().unwrap_or_else(|e| e.into_inner());
    // second try: the helper may have just exited because it was idle
    for _ in 0..2 {
        if guard.is_none() {
            *guard = Some(Helper::start()?);
        }
        match guard.as_mut()?.request(line.as_bytes()) {
            Ok(r) => return r,
            Err(e) => {
                if let Some(mut h) = guard.take() {
                    let _ = h.child.kill();
                    let _ = h.child.wait();
                }
                if e != "helper closed" {
                    log(&format!("{e}: {path:?}"));
                    return None;
                }
            }
        }
    }
    None
}

// ---------------- DLL exports ----------------
#[no_mangle]
pub extern "system" fn DllMain(hinst: *mut c_void, reason: u32, _: *mut c_void) -> i32 {
    if reason == 1 {
        HMODULE.store(hinst as usize, Ordering::SeqCst);
    }
    1
}

#[no_mangle]
pub unsafe extern "system" fn DllGetClassObject(clsid: *const GUID, riid: *const GUID,
                                                ppv: *mut *mut c_void) -> HRESULT {
    if ppv.is_null() || clsid.is_null() {
        return E_POINTER;
    }
    *ppv = std::ptr::null_mut();
    if *clsid != CLSID_HEIC_THUMB {
        return CLASS_E_CLASSNOTAVAILABLE;
    }
    factory_qi(&FACTORY as *const Factory as *mut c_void, riid, ppv)
}

#[no_mangle]
pub extern "system" fn DllCanUnloadNow() -> HRESULT {
    if LIVE.load(Ordering::SeqCst) == 0 { S_OK } else { S_FALSE }
}
