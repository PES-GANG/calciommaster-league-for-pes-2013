//! mlplus.dll — Native 32-bit Kitserver 13 module for Master League+ (PES 2013 v1.04).
//!
//! Loaded by Kitserver's kload.dll (`dll = mlplus` in kitserver/config.txt).
//! Reads `kitserver/mlplus_match.txt` written by Master League+ before launching pes2013.exe:
//!   home=<team_id>
//!   away=<team_id>
//!   user_side=home|away|none
//!   auto_nav=0|1
//!
//! When `mlplus_match.txt` does not exist, mlplus.dll stays completely idle (zero hooks).
//! When present, it:
//!   1. Pins Home/Away team IDs into PES 2013 v1.04's live Exhibition config structs
//!      (*(0x019E8240)+0x1E/+0x20 and *(0x019E8244)+0x1E/+0x20).
//!   2. Hooks `XINPUT9_1_0.dll!XInputGetState` in pes2013.exe's PE Import Address Table
//!      so XInput gamepad users navigate natively (even if the window loses focus), with
//!      automatic hardware scan-code SendInput fallback for keyboard-only players.
//!   3. Reads PES 2013 v1.04's verified live menu state machine:
//!        - 0x016F07E8 / 0x016F07F0: (0,0)=Boot/Title, (1,2)=Main Menu, (3,11)=Side Select, (3,18)=Team Select / Pre-Match
//!        - 0x015DFF8C: confirmed Home Team ID (0xFFFF before Team Select)
//!        - 0x019ED880 / 0x019ED90C: becomes non-zero on entering Pre-Match menu (Partido / Estrategia / Uniforme / Estadio)
//!   4. Unhooks XInput cleanly the instant Pre-Match is reached (or on timeout / manual abort).

#![allow(non_snake_case, non_camel_case_types)]

use std::ffi::{c_char, c_void, CStr};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

// Verified PES 2013 v1.04 (RELOADED / CPL) static addresses
const IMAGE_BASE: usize = 0x00400000;
const ADDR_CONFIRMED_HOME_ID: usize = 0x015DFF8C; // u32: 0xFFFF in menus, home_id on Team Select / Pre-Match
const ADDR_MODE_GROUP: usize = 0x016F07E8;        // u32: 0=Title, 1=MainMenu, 2=Options, 3=Exhibition
const ADDR_SCREEN_ID: usize = 0x016F07F0;         // u32: 0=Title, 2=MainMenu, 11=SideSelect, 18=TeamSelect/PreMatch
const ADDR_MATCH_CFG_PTR_1: usize = 0x019E8240;   // ptr -> struct { +0x1E u16 home, +0x20 u16 away }
const ADDR_MATCH_CFG_PTR_2: usize = 0x019E8244;   // ptr -> mirror struct
const ADDR_PREMATCH_FLAG_1: usize = 0x019ED880;   // u32: 0 until Pre-Match screen loads, then 1
const ADDR_PREMATCH_FLAG_2: usize = 0x019ED90C;   // u32: 0 until Pre-Match screen loads, then 1

const DLL_PROCESS_ATTACH: u32 = 1;
const PAGE_READWRITE: u32 = 0x04;
const ERROR_SUCCESS: u32 = 0;

// XInput button bitmasks
const XINPUT_DPAD_LEFT: u16 = 0x0004;
const XINPUT_DPAD_RIGHT: u16 = 0x0008;
const XINPUT_START: u16 = 0x0010;
const XINPUT_A: u16 = 0x1000;

// Keyboard hardware scan codes (fallback when no XInput controller is connected)
const INPUT_KEYBOARD: u32 = 1;
const KEYEVENTF_SCANCODE: u32 = 0x0008;
const KEYEVENTF_KEYUP: u32 = 0x0002;
const KEYEVENTF_EXTENDEDKEY: u32 = 0x0001;
const SC_ENTER: u16 = 0x1C;
const SC_LEFT: u16 = 0x4B;
const SC_RIGHT: u16 = 0x4D;

#[repr(C)]
#[derive(Clone, Copy)]
struct XINPUT_GAMEPAD {
    wButtons: u16,
    bLeftTrigger: u8,
    bRightTrigger: u8,
    sThumbLX: i16,
    sThumbLY: i16,
    sThumbRX: i16,
    sThumbRY: i16,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct XINPUT_STATE {
    dwPacketNumber: u32,
    Gamepad: XINPUT_GAMEPAD,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct KEYBDINPUT {
    wVk: u16,
    wScan: u16,
    dwFlags: u32,
    time: u32,
    dwExtraInfo: usize,
}

#[repr(C)]
union INPUT_UNION {
    ki: KEYBDINPUT,
    _pad: [u8; 28],
}

#[repr(C)]
struct INPUT {
    r#type: u32,
    u: INPUT_UNION,
}

type FnXInputGetState = unsafe extern "system" fn(u32, *mut XINPUT_STATE) -> u32;

static ORIG_XINPUT_GET_STATE: AtomicUsize = AtomicUsize::new(0);
static IAT_XINPUT_SLOT: AtomicUsize = AtomicUsize::new(0);
static VIRTUAL_PAD_MASK: AtomicU32 = AtomicU32::new(0);
static PAD_SEQ: AtomicU32 = AtomicU32::new(1);
static XINPUT_SEEN_CONNECTED: AtomicBool = AtomicBool::new(false);

#[link(name = "kernel32")]
extern "system" {
    fn DisableThreadLibraryCalls(hModule: *mut c_void) -> i32;
    fn GetModuleFileNameW(hModule: *mut c_void, lpFilename: *mut u16, nSize: u32) -> u32;
    fn GetCurrentProcessId() -> u32;
    fn IsBadReadPtr(lp: *const c_void, ucb: usize) -> i32;
    fn IsBadWritePtr(lp: *mut c_void, ucb: usize) -> i32;
    fn VirtualProtect(lpAddress: *mut c_void, dwSize: usize, flNewProtect: u32, lpflOldProtect: *mut u32) -> i32;
}

#[link(name = "user32")]
extern "system" {
    fn GetForegroundWindow() -> *mut c_void;
    fn GetWindowThreadProcessId(hWnd: *mut c_void, lpdwProcessId: *mut u32) -> u32;
    fn SendInput(cInputs: u32, pInputs: *const INPUT, cbSize: i32) -> u32;
}

unsafe extern "system" fn hook_xinput_get_state(dwUserIndex: u32, pState: *mut XINPUT_STATE) -> u32 {
    let orig_addr = ORIG_XINPUT_GET_STATE.load(Ordering::Acquire);
    if orig_addr == 0 {
        return 1167; // ERROR_DEVICE_NOT_CONNECTED
    }
    let orig: FnXInputGetState = std::mem::transmute(orig_addr);
    let ret = orig(dwUserIndex, pState);
    if dwUserIndex == 0 && ret == ERROR_SUCCESS && !pState.is_null() {
        XINPUT_SEEN_CONNECTED.store(true, Ordering::Relaxed);
        let mask = VIRTUAL_PAD_MASK.load(Ordering::Relaxed) as u16;
        if mask != 0 {
            (*pState).Gamepad.wButtons |= mask;
            let seq = PAD_SEQ.load(Ordering::Relaxed);
            (*pState).dwPacketNumber = (*pState).dwPacketNumber.wrapping_add(seq);
        }
    }
    ret
}

unsafe fn find_xinput_iat_slot() -> Option<(usize, usize)> {
    // Walk PE Import Directory at IMAGE_BASE (0x00400000) to find XINPUT9_1_0.dll!XInputGetState
    let dos_magic = safe_read_u16(IMAGE_BASE)?;
    if dos_magic != 0x5A4D {
        return None;
    }
    let pe_off = safe_read_u32(IMAGE_BASE + 0x3C)? as usize;
    let pe_sig = safe_read_u32(IMAGE_BASE + pe_off)?;
    if pe_sig != 0x00004550 {
        return None;
    }
    let imp_rva = safe_read_u32(IMAGE_BASE + pe_off + 24 + 96 + 8)? as usize;
    if imp_rva == 0 {
        return None;
    }
    let mut desc = IMAGE_BASE + imp_rva;
    for _ in 0..128 {
        let oft = safe_read_u32(desc)? as usize;
        let name_rva = safe_read_u32(desc + 12)? as usize;
        let ft = safe_read_u32(desc + 16)? as usize;
        if name_rva == 0 && ft == 0 {
            break;
        }
        if name_rva != 0 && IsBadReadPtr((IMAGE_BASE + name_rva) as *const c_void, 16) == 0 {
            if let Ok(dll_name) = CStr::from_ptr((IMAGE_BASE + name_rva) as *const c_char).to_str() {
                if dll_name.to_ascii_lowercase().starts_with("xinput") {
                    let lookup_base = IMAGE_BASE + if oft != 0 { oft } else { ft };
                    let iat_base = IMAGE_BASE + ft;
                    for j in 0..32 {
                        let tv = safe_read_u32(lookup_base + j * 4)? as usize;
                        let iv = safe_read_u32(iat_base + j * 4)? as usize;
                        if tv == 0 || iv == 0 {
                            break;
                        }
                        if (tv & 0x8000_0000) == 0 {
                            let fn_ptr = (IMAGE_BASE + tv + 2) as *const c_char;
                            if IsBadReadPtr(fn_ptr as *const c_void, 16) == 0 {
                                if let Ok(fname) = CStr::from_ptr(fn_ptr).to_str() {
                                    if fname == "XInputGetState" {
                                        return Some((iat_base + j * 4, iv));
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        desc += 20;
    }
    None
}

unsafe fn install_xinput_hook() -> Option<usize> {
    let (slot, orig) = find_xinput_iat_slot()?;
    let mut old_prot: u32 = 0;
    if VirtualProtect(slot as *mut c_void, 4, PAGE_READWRITE, &mut old_prot) == 0 {
        return None;
    }
    ORIG_XINPUT_GET_STATE.store(orig, Ordering::Release);
    IAT_XINPUT_SLOT.store(slot, Ordering::Release);
    ptr::write_volatile(slot as *mut usize, hook_xinput_get_state as usize);
    let mut dummy: u32 = 0;
    VirtualProtect(slot as *mut c_void, 4, old_prot, &mut dummy);
    Some(slot)
}

unsafe fn remove_xinput_hook() {
    VIRTUAL_PAD_MASK.store(0, Ordering::Release);
    let slot = IAT_XINPUT_SLOT.swap(0, Ordering::AcqRel);
    let orig = ORIG_XINPUT_GET_STATE.load(Ordering::Acquire);
    if slot != 0 && orig != 0 {
        let mut old_prot: u32 = 0;
        if VirtualProtect(slot as *mut c_void, 4, PAGE_READWRITE, &mut old_prot) != 0 {
            ptr::write_volatile(slot as *mut usize, orig);
            let mut dummy: u32 = 0;
            VirtualProtect(slot as *mut c_void, 4, old_prot, &mut dummy);
        }
    }
}

struct MatchRequest {
    home_id: u16,
    away_id: u16,
    user_side: String, // "home", "away", "none"
    auto_nav: bool,
}

fn module_dir(hinst: *mut c_void) -> PathBuf {
    let mut buf = [0u16; 1024];
    let len = unsafe { GetModuleFileNameW(hinst, buf.as_mut_ptr(), buf.len() as u32) } as usize;
    if len == 0 {
        return PathBuf::from(".");
    }
    let s = String::from_utf16_lossy(&buf[..len]);
    PathBuf::from(s)
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| PathBuf::from("."))
}

fn log_line(dir: &PathBuf, msg: &str) {
    let log_dir = dir.join("log");
    let _ = fs::create_dir_all(&log_dir);
    let path = log_dir.join("mlplus.log");
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "[ML+] {}", msg);
    }
}

fn parse_match_file(content: &str) -> Option<MatchRequest> {
    let mut home: u16 = 0;
    let mut away: u16 = 0;
    let mut user_side = String::from("home");
    let mut auto_nav = true;
    for line in content.lines() {
        let s = line.trim();
        if s.is_empty() || s.starts_with('#') {
            continue;
        }
        if let Some((k, v)) = s.split_once('=') {
            let key = k.trim().to_ascii_lowercase();
            let val = v.trim();
            match key.as_str() {
                "home" => home = val.parse().unwrap_or(0),
                "away" => away = val.parse().unwrap_or(0),
                "user_side" => user_side = val.to_ascii_lowercase(),
                "auto_nav" => auto_nav = val == "1" || val.eq_ignore_ascii_case("true"),
                _ => {}
            }
        }
    }
    if home > 0 && away > 0 {
        Some(MatchRequest {
            home_id: home,
            away_id: away,
            user_side,
            auto_nav,
        })
    } else {
        None
    }
}

unsafe fn safe_read_u16(addr: usize) -> Option<u16> {
    let p = addr as *const c_void;
    if p.is_null() || IsBadReadPtr(p, 2) != 0 {
        return None;
    }
    Some(ptr::read_volatile(addr as *const u16))
}

unsafe fn safe_read_u32(addr: usize) -> Option<u32> {
    let p = addr as *const c_void;
    if p.is_null() || IsBadReadPtr(p, 4) != 0 {
        return None;
    }
    Some(ptr::read_volatile(addr as *const u32))
}

unsafe fn write_exhibition_teams(home_id: u16, away_id: u16) -> bool {
    let mut wrote = false;
    for ptr_addr in [ADDR_MATCH_CFG_PTR_1, ADDR_MATCH_CFG_PTR_2] {
        if let Some(obj) = safe_read_u32(ptr_addr) {
            if obj >= 0x00400000 && obj < 0x7FFF0000 {
                let target = (obj as usize) + 0x1E;
                if IsBadWritePtr(target as *mut c_void, 4) == 0 {
                    ptr::write_volatile(target as *mut u16, home_id);
                    ptr::write_volatile((target + 2) as *mut u16, away_id);
                    wrote = true;
                }
            }
        }
    }
    wrote
}

fn is_our_window_foreground() -> bool {
    unsafe {
        let hwnd = GetForegroundWindow();
        if hwnd.is_null() {
            return false;
        }
        let mut fg_pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut fg_pid);
        fg_pid == GetCurrentProcessId()
    }
}

fn send_scancode(scan: u16, extended: bool) {
    if !is_our_window_foreground() {
        return;
    }
    let ext = if extended { KEYEVENTF_EXTENDEDKEY } else { 0 };
    let down = INPUT {
        r#type: INPUT_KEYBOARD,
        u: INPUT_UNION {
            ki: KEYBDINPUT {
                wVk: 0,
                wScan: scan,
                dwFlags: KEYEVENTF_SCANCODE | ext,
                time: 0,
                dwExtraInfo: 0,
            },
        },
    };
    let up = INPUT {
        r#type: INPUT_KEYBOARD,
        u: INPUT_UNION {
            ki: KEYBDINPUT {
                wVk: 0,
                wScan: scan,
                dwFlags: KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | ext,
                time: 0,
                dwExtraInfo: 0,
            },
        },
    };
    unsafe {
        SendInput(1, &down, std::mem::size_of::<INPUT>() as i32);
    }
    thread::sleep(Duration::from_millis(80));
    unsafe {
        SendInput(1, &up, std::mem::size_of::<INPUT>() as i32);
    }
}

fn tap_pad_button(mask: u16) {
    PAD_SEQ.fetch_add(1, Ordering::Relaxed);
    VIRTUAL_PAD_MASK.store(mask as u32, Ordering::Release);
    thread::sleep(Duration::from_millis(120));
    PAD_SEQ.fetch_add(1, Ordering::Relaxed);
    VIRTUAL_PAD_MASK.store(0, Ordering::Release);
}

fn tap_confirm(use_xinput: bool, include_start: bool) {
    if use_xinput {
        tap_pad_button(if include_start { XINPUT_A | XINPUT_START } else { XINPUT_A });
    } else {
        send_scancode(SC_ENTER, false);
    }
}

fn tap_side_dir(use_xinput: bool, away: bool) {
    if use_xinput {
        tap_pad_button(if away { XINPUT_DPAD_RIGHT } else { XINPUT_DPAD_LEFT });
    } else {
        send_scancode(if away { SC_RIGHT } else { SC_LEFT }, true);
    }
}

fn worker(dir: PathBuf) {
    let trigger = dir.join("mlplus_match.txt");
    let content = match fs::read_to_string(&trigger) {
        Ok(c) => c,
        Err(_) => return, // Normal boot: stay completely idle
    };
    let req = match parse_match_file(&content) {
        Some(r) => r,
        None => return,
    };

    // Single-shot: consume trigger file immediately so next manual game boot is normal
    let _ = fs::remove_file(&trigger);
    log_line(
        &dir,
        &format!(
            "Direct Match v2 activo: home={} away={} user_side={} auto_nav={}",
            req.home_id, req.away_id, req.user_side, req.auto_nav
        ),
    );

    let start = Instant::now();
    let timeout = Duration::from_secs(75);
    let mut teams_injected = false;
    let mut hook_installed = false;
    let mut last_state: (u32, u32) = (999, 999);
    let mut state_entered = Instant::now();
    let mut last_action = Instant::now() - Duration::from_secs(5);
    let mut team_taps: u32 = 0;

    while start.elapsed() < timeout {
        thread::sleep(Duration::from_millis(120));

        // 1. Install XInput IAT hook once imports are resolved (only when auto_nav is ON)
        if req.auto_nav && !hook_installed {
            if let Some(slot) = unsafe { install_xinput_hook() } {
                hook_installed = true;
                log_line(&dir, &format!("Hook XInputGetState instalado en IAT 0x{:08X}", slot));
            }
        }

        let mode_group = unsafe { safe_read_u32(ADDR_MODE_GROUP).unwrap_or(0) };
        let screen_id = unsafe { safe_read_u32(ADDR_SCREEN_ID).unwrap_or(0) };
        let conf_home = unsafe { safe_read_u32(ADDR_CONFIRMED_HOME_ID).unwrap_or(0xFFFF) };
        let pre_flag1 = unsafe { safe_read_u32(ADDR_PREMATCH_FLAG_1).unwrap_or(0) };
        let pre_flag2 = unsafe { safe_read_u32(ADDR_PREMATCH_FLAG_2).unwrap_or(0) };

        // 2. Keep Home & Away pinned in both exhibition config structs until Team Select opens
        if screen_id != 18 {
            if unsafe { write_exhibition_teams(req.home_id, req.away_id) } && !teams_injected {
                teams_injected = true;
                log_line(
                    &dir,
                    &format!("Equipos inyectados en memoria: {} vs {}", req.home_id, req.away_id),
                );
            }
        }

        // 3. Check STOP condition: Pre-Match menu reached!
        if mode_group == 3 && screen_id == 18 && conf_home == req.home_id as u32 && (pre_flag1 != 0 || pre_flag2 != 0) {
            log_line(
                &dir,
                &format!(
                    "Pre-Partido alcanzado (home={} pre1={} pre2={}). Direct Match completado.",
                    conf_home, pre_flag1, pre_flag2
                ),
            );
            break;
        }

        // If auto_nav is OFF, wait until teams are confirmed on Pre-Match or timeout
        if !req.auto_nav {
            continue;
        }

        // Track state transitions for clean settle delays
        let cur_state = (mode_group, screen_id);
        if cur_state != last_state {
            last_state = cur_state;
            state_entered = Instant::now();
            log_line(
                &dir,
                &format!(
                    "Estado -> mode={} screen={} conf_home={} xinput={}",
                    mode_group,
                    screen_id,
                    conf_home,
                    XINPUT_SEEN_CONNECTED.load(Ordering::Relaxed)
                ),
            );
        }

        // Abort safely if user manually went into Options (mode_group == 2)
        if mode_group == 2 {
            log_line(&dir, "Modo Opciones detectado; pausando auto-navegación.");
            break;
        }

        let use_xinput = XINPUT_SEEN_CONNECTED.load(Ordering::Relaxed);

        // State machine actions
        match (mode_group, screen_id) {
            // Boot / Logos / Title ("Pulsa cualquier botón")
            (0, _) | (_, 0) => {
                if !teams_injected || start.elapsed() < Duration::from_secs(3) {
                    continue;
                }
                if last_action.elapsed() >= Duration::from_millis(850) {
                    tap_confirm(use_xinput, true);
                    last_action = Instant::now();
                }
            }
            // Main Menu (TOP_MENU): Partido / Exhibición is item #1
            (1, 2) => {
                if state_entered.elapsed() < Duration::from_millis(550) {
                    continue;
                }
                if last_action.elapsed() >= Duration::from_millis(900) {
                    tap_confirm(use_xinput, false);
                    last_action = Instant::now();
                }
            }
            // Exhibition -> Side Select (Selección de bandos)
            (3, 11) => {
                if state_entered.elapsed() < Duration::from_millis(600) {
                    continue;
                }
                if last_action.elapsed() >= Duration::from_millis(1100) {
                    if req.user_side != "none" {
                        tap_side_dir(use_xinput, req.user_side == "away");
                        thread::sleep(Duration::from_millis(240));
                    }
                    tap_confirm(use_xinput, false);
                    last_action = Instant::now();
                }
            }
            // Exhibition -> Team Select (both clubs already pre-selected!) -> tap A until Pre-Match flag turns on
            (3, 18) => {
                if state_entered.elapsed() < Duration::from_millis(550) {
                    continue;
                }
                if team_taps >= 12 {
                    log_line(&dir, "Límite de toques en Selección de equipos alcanzado; deteniendo.");
                    break;
                }
                if last_action.elapsed() >= Duration::from_millis(700) {
                    tap_confirm(use_xinput, false);
                    team_taps += 1;
                    last_action = Instant::now();
                }
            }
            // Any intermediate menu inside Main Menu / Exhibition (e.g., Match submenu)
            (1, _) | (3, _) => {
                if state_entered.elapsed() < Duration::from_millis(600) {
                    continue;
                }
                if last_action.elapsed() >= Duration::from_millis(950) {
                    tap_confirm(use_xinput, false);
                    last_action = Instant::now();
                }
            }
            _ => {}
        }
    }

    if hook_installed {
        unsafe {
            remove_xinput_hook();
        }
        log_line(&dir, "Hook XInputGetState restaurado limpiamente.");
    }
}

#[no_mangle]
pub extern "system" fn DllMain(
    hinst: *mut c_void,
    reason: u32,
    _reserved: *mut c_void,
) -> i32 {
    if reason == DLL_PROCESS_ATTACH {
        unsafe {
            DisableThreadLibraryCalls(hinst);
        }
        let dir = module_dir(hinst);
        let _ = thread::spawn(move || worker(dir));
    }
    1
}
