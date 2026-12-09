//! mlplus.dll — Native 32-bit Kitserver 13 module for Master League+ (PES 2013 v1.04).
//!
//! Loaded by Kitserver's kload.dll (`dll = mlplus` in kitserver/config.txt).
//! Reads `kitserver/mlplus_match.txt` written by Master League+ before launching pes2013.exe:
//!   home=<team_id>
//!   away=<team_id>
//!   user_side=home|away|none
//!   auto_nav=0|1
//!
//! If `mlplus_match.txt` does not exist, mlplus.dll stays completely idle so PES 2013 boots normally.
//! When present, it consumes the trigger file, pins Home/Away team IDs into PES 2013 v1.04's live
//! exhibition config structs (*(0x019E8240)+0x1E/+0x20 and *(0x019E8244)+0x1E/+0x20), and optionally
//! auto-advances menus via hardware scan-code SendInput until 0x015DFF8C == home_id (Pre-Match screen).

#![allow(non_snake_case, non_camel_case_types)]

use std::ffi::c_void;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::ptr;
use std::thread;
use std::time::{Duration, Instant};

// Verified PES 2013 v1.04 (RELOADED / CPL) static addresses
const ADDR_CONFIRMED_HOME_ID: usize = 0x015DFF8C; // u32: 0xFFFF in menus, becomes home_id on Pre-Match
const ADDR_MATCH_CFG_PTR_1: usize = 0x019E8240;   // ptr -> struct { +0x1E u16 home, +0x20 u16 away }
const ADDR_MATCH_CFG_PTR_2: usize = 0x019E8244;   // ptr -> mirror struct

const DLL_PROCESS_ATTACH: u32 = 1;
const INPUT_KEYBOARD: u32 = 1;
const KEYEVENTF_SCANCODE: u32 = 0x0008;
const KEYEVENTF_KEYUP: u32 = 0x0002;
const KEYEVENTF_EXTENDEDKEY: u32 = 0x0001;

const SC_ENTER: u16 = 0x1C;
const SC_LEFT: u16 = 0x4B;
const SC_RIGHT: u16 = 0x4D;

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

#[link(name = "kernel32")]
extern "system" {
    fn DisableThreadLibraryCalls(hModule: *mut c_void) -> i32;
    fn GetModuleFileNameW(hModule: *mut c_void, lpFilename: *mut u16, nSize: u32) -> u32;
    fn GetCurrentProcessId() -> u32;
    fn IsBadReadPtr(lp: *const c_void, ucb: usize) -> i32;
    fn IsBadWritePtr(lp: *mut c_void, ucb: usize) -> i32;
}

#[link(name = "user32")]
extern "system" {
    fn GetForegroundWindow() -> *mut c_void;
    fn GetWindowThreadProcessId(hWnd: *mut c_void, lpdwProcessId: *mut u32) -> u32;
    fn SendInput(cInputs: u32, pInputs: *const INPUT, cbSize: i32) -> u32;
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
    let mut auto_nav = false;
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
    thread::sleep(Duration::from_millis(65));
    unsafe {
        SendInput(1, &up, std::mem::size_of::<INPUT>() as i32);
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
            "Direct Match activo: home={} away={} user_side={} auto_nav={}",
            req.home_id, req.away_id, req.user_side, req.auto_nav
        ),
    );

    let start = Instant::now();
    let timeout = Duration::from_secs(60);
    let mut teams_injected = false;
    let mut nav_step: u32 = 0;
    let mut last_key = Instant::now();

    while start.elapsed() < timeout {
        thread::sleep(Duration::from_millis(250));

        // 1. Keep Home & Away pinned in both exhibition config structs until Pre-Match is confirmed
        let confirmed = unsafe { safe_read_u32(ADDR_CONFIRMED_HOME_ID).unwrap_or(0xFFFF) };
        if confirmed == req.home_id as u32 {
            log_line(&dir, "Pre-Match detectado (0x015DFF8C == home_id). Direct Match completado.");
            break;
        }

        if unsafe { write_exhibition_teams(req.home_id, req.away_id) } && !teams_injected {
            teams_injected = true;
            log_line(
                &dir,
                &format!("Equipos inyectados en memoria: {} vs {}", req.home_id, req.away_id),
            );
        }

        // 2. Optional automatic menu navigation (keyboard) until Pre-Match is reached
        if req.auto_nav && teams_injected && is_our_window_foreground() {
            // Wait ~3.5s after structs appear for logos/title/top-menu readiness, then step smoothly
            if start.elapsed() < Duration::from_secs(5) {
                continue;
            }
            if last_key.elapsed() < Duration::from_millis(1250) {
                continue;
            }
            match nav_step {
                0 | 1 | 2 => {
                    // Title logos / Press Any Button / Main Menu (Exhibition is item #1)
                    send_scancode(SC_ENTER, false);
                }
                3 => {
                    // Side Select screen: move keyboard cursor left (Home) or right (Away) then confirm
                    if req.user_side == "away" {
                        send_scancode(SC_RIGHT, true);
                    } else {
                        send_scancode(SC_LEFT, true);
                    }
                    thread::sleep(Duration::from_millis(180));
                    send_scancode(SC_ENTER, false);
                }
                4..=8 => {
                    // Team Select (already pre-selected!) -> confirm Home & Away into Pre-Match
                    send_scancode(SC_ENTER, false);
                }
                _ => {
                    log_line(&dir, "Auto-navegación finalizada (máximo de pasos alcanzado).");
                    break;
                }
            }
            nav_step += 1;
            last_key = Instant::now();
        }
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
