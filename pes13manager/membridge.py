"""Clean-session manager & Win32 memory bridge for PES 2013 (v1.04, 32-bit x86).

Handles:
1. Safe automatic restore of EDIT.bin whenever pes2013.exe closes, Master League+ closes,
   or after an unexpected crash (crash-recovery on next launch).
2. ReadProcessMemory / VirtualQueryEx scanner and live match-result reader for pes2013.exe.
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .db import DATA_DIR, ensure_dirs
from .pes13_io import clear_kitserver_match_trigger, is_pes2013_running, option_bin_path_for

SESSION_META_PATH = os.path.join(DATA_DIR, "active_session.json")
LAST_MATCH_PATH = os.path.join(DATA_DIR, "last_match.json")  # survives closing the app

# ------------------------------------------------------------------ Clean Session Auto-Restore

_session_lock = threading.Lock()
_watcher_thread: Optional[threading.Thread] = None
_on_session_restored_cb: Optional[Callable[[Dict[str, Any]], None]] = None
_last_captured_match: Optional[Dict[str, Any]] = None

# ------------------------------------------------------------------ Verified PES 2013 v1.04 (RELOADED / CPL) static RAM offsets
# Mapped live on 2026-12-08 against D:\PES Chilean Premier League\pes2013.exe (v1.04)
ADDR_HOME_TEAM_ID = 0x015DFF8C     # u32: Home club ID (matches EDIT.bin team_id)
ADDR_AWAY_TEAM_ID = 0x015DFF90     # u32: Away club ID
ADDR_HOME_STATS = 0x01A25220       # Team match stats block (stride 0x33C to Away)
ADDR_AWAY_STATS = 0x01A2555C
TEAM_STATS_STRIDE = 0x33C
OFF_TEAM_GOALS_4H = 0x00           # 4 x u16: [1H, 2H, ET1, ET2] goals
OFF_TEAM_GOALS_TOTAL = 0x08        # u16 (total goals)
OFF_TEAM_SHOTS = 0x0E              # u16 (total shots)
OFF_TEAM_SOT = 0x12                # u16 (shots on target)
OFF_TEAM_FOULS = 0x14              # u16 (fouls)
OFF_TEAM_OFFSIDES = 0x16           # u16 (offsides)
OFF_TEAM_YELLOWS = 0x1C            # u8 (yellow cards)
OFF_TEAM_REDS = 0x1D               # u8 (red cards)
OFF_TEAM_POSS_TICKS = 0x20         # u32 (possession ticks)
OFF_PLAYER_ARRAY = 0x24            # 18 player slots, stride 0x2C (44 B), indexed by squad slot 0..17
PLAYER_STAT_STRIDE = 0x2C
OFF_PL_GOALS_4H = 0x00             # 4 x u16: [1H, 2H, ET1, ET2] goals
OFF_PL_GOALS_TOTAL = 0x08          # u16
OFF_PL_ASSISTS = 0x0C              # u16
OFF_PL_SHOTS = 0x0E                # u16
OFF_PL_SOT = 0x12                  # u16
OFF_PL_FOULS = 0x14                # u16
OFF_PL_YELLOWS = 0x1C              # u8 (mirrors team header +0x1C)
OFF_PL_REDS = 0x1D                 # u8 (mirrors team header +0x1D)
ADDR_RECENT_GOAL_MINS = 0x016F0BF0 # 4 x u8 (newest-first, 0xFF = empty)
ADDR_RECENT_GOAL_PIDS = 0x016F0BF4 # up to 4 x u16 (newest-first player IDs)
ADDR_HOME_SLOT_MAP = 0x01A25E30    # 18 x u8: matchday slot 0..17 -> EDIT.bin squad_slot 0..31 (0xFF = unused)
ADDR_AWAY_SLOT_MAP = 0x01A25E42    # 18 x u8: matchday slot 0..17 -> EDIT.bin squad_slot 0..31 (0xFF = unused)
ADDR_MATCH_CFG_PTR_1 = 0x019E8240  # ptr -> struct { +0x1E u16 home, +0x20 u16 away }
ADDR_MATCH_CFG_PTR_2 = 0x019E8244  # ptr -> mirror struct


def session_backup_path(edit_path: str) -> str:
    return edit_path + ".mlplus-session-bak"


def load_active_session() -> Optional[Dict[str, Any]]:
    if not os.path.isfile(SESSION_META_PATH):
        return None
    try:
        with open(SESSION_META_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def begin_clean_session(
    edit_path: str,
    career_id: str,
    fixture_id: Optional[int] = None,
    auto_restore: bool = True,
    game_dir: str = "",
) -> Dict[str, Any]:
    """Snapshots the user's real EDIT.bin (and OPTION.bin if present) before Master League+ writes career changes.

    If a session is already active for the same EDIT.bin, preserves the existing pre-session snapshots
    so the original user saves are never overwritten by an intermediate career sync.
    """
    ensure_dirs()
    with _session_lock:
        existing = load_active_session()
        bak_path = session_backup_path(edit_path)
        if not existing or existing.get("edit_path") != edit_path or not os.path.isfile(bak_path):
            if os.path.isfile(edit_path):
                shutil.copy2(edit_path, bak_path)

        opt_path = option_bin_path_for(edit_path)
        opt_bak = opt_path + ".mlplus-session-bak" if opt_path else ""
        if opt_path and os.path.isfile(opt_path):
            if not existing or existing.get("option_path") != opt_path or not os.path.isfile(opt_bak):
                shutil.copy2(opt_path, opt_bak)
        else:
            opt_path, opt_bak = "", ""

        info = {
            "edit_path": edit_path,
            "backup_path": bak_path,
            "option_path": opt_path,
            "option_backup_path": opt_bak,
            "game_dir": game_dir or (existing.get("game_dir", "") if existing else ""),
            "career_id": career_id,
            "fixture_id": fixture_id,
            "auto_restore": bool(auto_restore),
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "pes_seen_running": is_pes2013_running(),
        }
        with open(SESSION_META_PATH, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2, ensure_ascii=False)
        _ensure_watcher_started()
        return info


# True once EDIT.bin has been restored at least once while this app instance was running
restored_this_run = False
last_restore_error = ""


def restore_session(reason: str = "manual") -> Tuple[bool, str]:
    """Restores EDIT.bin & OPTION.bin from the active session snapshots and cleans up trigger files."""
    global restored_this_run, last_restore_error
    with _session_lock:
        info = load_active_session()
        if not info:
            return False, "No hay sesión temporal activa que restaurar."
        edit_path = info.get("edit_path", "")
        bak_path = info.get("backup_path", "")
        opt_path = info.get("option_path", "")
        opt_bak = info.get("option_backup_path", "")
        game_dir = info.get("game_dir", "")
        restored = False
        msg = ""
        if bak_path and os.path.isfile(bak_path) and edit_path:
            try:
                shutil.copy2(bak_path, edit_path)
                os.remove(bak_path)
                restored = True
                restored_this_run = True
                last_restore_error = ""
                msg = f"EDIT.bin restaurado automáticamente ({reason})."
            except Exception as e:
                last_restore_error = f"No se pudo restaurar EDIT.bin: {e}"
                return False, last_restore_error
        else:
            msg = "Respaldo de sesión no encontrado; sesión limpiada."

        if opt_bak and os.path.isfile(opt_bak) and opt_path:
            try:
                shutil.copy2(opt_bak, opt_path)
                os.remove(opt_bak)
                msg = f"EDIT.bin y OPTION.bin restaurados automáticamente ({reason})."
            except OSError:
                pass

        if game_dir:
            clear_kitserver_match_trigger(game_dir)

        try:
            if os.path.isfile(SESSION_META_PATH):
                os.remove(SESSION_META_PATH)
        except OSError:
            pass

        if restored and _on_session_restored_cb:
            try:
                _on_session_restored_cb({**info, "reason": reason, "restored_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            except Exception:
                pass
        return restored, msg


def recover_stale_session_on_startup() -> Optional[str]:
    """If Master League+ or the PC closed unexpectedly while EDIT.bin was swapped, restore it immediately."""
    info = load_active_session()
    if not info:
        return None
    if not info.get("auto_restore", True):
        return None
    if is_pes2013_running():
        _ensure_watcher_started()
        return None
    ok, msg = restore_session(reason="recuperación al iniciar")
    return msg if ok else None


def _keep_captured_match(snap: Dict[str, Any]) -> None:
    global _last_captured_match
    _last_captured_match = snap
    try:
        ensure_dirs()
        with open(LAST_MATCH_PATH, "w", encoding="utf-8") as f:
            json.dump(snap, f)
    except OSError:
        pass


def _watch_pes_loop() -> None:
    global _last_captured_match
    while True:
        time.sleep(2.0)
        running = is_pes2013_running()
        if running:
            snap = read_live_match_raw()
            if snap and snap.get("in_match"):
                _keep_captured_match(snap)

        info = load_active_session()
        if not info or not info.get("auto_restore", True):
            continue
        if running and not info.get("pes_seen_running"):
            with _session_lock:
                cur = load_active_session()
                if cur:
                    cur["pes_seen_running"] = True
                    with open(SESSION_META_PATH, "w", encoding="utf-8") as f:
                        json.dump(cur, f, indent=2, ensure_ascii=False)
        elif not running and info.get("pes_seen_running"):
            # PES 2013 just closed -> wait 1s for file handles to release, then restore EDIT.bin!
            time.sleep(1.0)
            if not is_pes2013_running():
                restore_session(reason="cierre de pes2013.exe")


def _ensure_watcher_started() -> None:
    global _watcher_thread
    if _watcher_thread is not None and _watcher_thread.is_alive():
        return
    _watcher_thread = threading.Thread(target=_watch_pes_loop, name="mlplus-session-watcher", daemon=True)
    _watcher_thread.start()


def restore_on_app_exit() -> None:
    info = load_active_session()
    if info and info.get("auto_restore", True):
        restore_session(reason="cierre de Master League+")


def restore_on_window_close() -> None:
    """Restore on exit and tell the user with a Windows dialog what happened to EDIT.bin."""
    restore_on_app_exit()
    if last_restore_error:
        text, icon = last_restore_error + "\nTu respaldo sigue guardado junto a EDIT.bin.", 0x30
    elif restored_this_run:
        text, icon = "Se restauró tu EDIT.bin original.", 0x40
    else:
        return
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, "Master League+", icon | 0x40000 | 0x10000)


atexit.register(restore_on_app_exit)


# ------------------------------------------------------------------ Win32 Memory Access (Read/Scan pes2013.exe)

PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
PROCESS_QUERY_INFORMATION = 0x0400

TH32CS_SNAPPROCESS = 0x00000002
MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("PartitionId", wt.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL
_k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.ReadProcessMemory.restype = wt.BOOL
_k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.WriteProcessMemory.restype = wt.BOOL
_k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
_k32.VirtualQueryEx.restype = ctypes.c_size_t
_k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32FirstW.restype = wt.BOOL
_k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32NextW.restype = wt.BOOL


def find_pes2013_pid() -> Optional[int]:
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return None
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not _k32.Process32FirstW(snap, ctypes.byref(pe)):
            return None
        while True:
            if pe.szExeFile.lower() == "pes2013.exe":
                return int(pe.th32ProcessID)
            if not _k32.Process32NextW(snap, ctypes.byref(pe)):
                break
        return None
    finally:
        _k32.CloseHandle(snap)


class Pes13Memory:
    """Safe read-only (or optional read/write) handle to a running pes2013.exe (32-bit) process."""

    def __init__(self, pid: int, writable: bool = False):
        self.pid = pid
        access = PROCESS_VM_READ | PROCESS_QUERY_INFORMATION
        if writable:
            access |= PROCESS_VM_WRITE | PROCESS_VM_OPERATION
        self.handle = _k32.OpenProcess(access, False, pid)
        if not self.handle:
            raise OSError(f"No se pudo abrir pes2013.exe (PID {pid}), error Win32={ctypes.get_last_error()}")

    def close(self) -> None:
        if self.handle:
            _k32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "Pes13Memory":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def read_bytes(self, addr: int, size: int) -> Optional[bytes]:
        buf = ctypes.create_string_buffer(size)
        nread = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(nread))
        if not ok or nread.value == 0:
            return None
        return buf.raw[:nread.value]

    def read_u16(self, addr: int) -> Optional[int]:
        b = self.read_bytes(addr, 2)
        return struct.unpack("<H", b)[0] if b and len(b) == 2 else None

    def read_u32(self, addr: int) -> Optional[int]:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def write_bytes(self, addr: int, data: bytes) -> bool:
        written = ctypes.c_size_t(0)
        buf = ctypes.create_string_buffer(data, len(data))
        return bool(_k32.WriteProcessMemory(self.handle, ctypes.c_void_p(addr), buf, len(data), ctypes.byref(written)))

    def iter_readable_regions(self, min_addr: int = 0x00400000, max_addr: int = 0x7FFF0000):
        mbi = MEMORY_BASIC_INFORMATION()
        addr = min_addr
        while addr < max_addr:
            res = _k32.VirtualQueryEx(self.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not res:
                break
            base = mbi.BaseAddress or addr
            size = mbi.RegionSize
            if size == 0:
                break
            if (
                mbi.State == MEM_COMMIT
                and not (mbi.Protect & PAGE_NOACCESS)
                and not (mbi.Protect & PAGE_GUARD)
                and size <= 64 * 1024 * 1024
            ):
                yield base, size
            addr = base + size

    def scan_pattern(self, pattern: bytes, min_addr: int = 0x00400000, max_addr: int = 0x7FFF0000, limit: int = 50) -> List[int]:
        hits: List[int] = []
        for base, size in self.iter_readable_regions(min_addr, max_addr):
            data = self.read_bytes(base, size)
            if not data:
                continue
            pos = 0
            while True:
                idx = data.find(pattern, pos)
                if idx == -1:
                    break
                hits.append(base + idx)
                if len(hits) >= limit:
                    return hits
                pos = idx + 1
        return hits


def read_live_match_raw() -> Optional[Dict[str, Any]]:
    """Reads live match teams, score, shots, possession, and per-slot goals/assists from pes2013.exe v1.04 RAM."""
    pid = find_pes2013_pid()
    if not pid:
        return None
    try:
        with Pes13Memory(pid, writable=False) as mem:
            h_tid = mem.read_u32(ADDR_HOME_TEAM_ID) or 0
            a_tid = mem.read_u32(ADDR_AWAY_TEAM_ID) or 0
            h_hdr = mem.read_bytes(ADDR_HOME_STATS, 0x24)
            a_hdr = mem.read_bytes(ADDR_AWAY_STATS, 0x24)
            if not h_hdr or not a_hdr or len(h_hdr) < 0x24 or len(a_hdr) < 0x24:
                return None

            h_g_parts = struct.unpack_from("<4H", h_hdr, OFF_TEAM_GOALS_4H)
            a_g_parts = struct.unpack_from("<4H", a_hdr, OFF_TEAM_GOALS_4H)
            if any(x > 30 for x in h_g_parts) or any(x > 30 for x in a_g_parts):
                return None
            h_goals = sum(h_g_parts)
            a_goals = sum(a_g_parts)
            h_sot = struct.unpack_from("<H", h_hdr, OFF_TEAM_SOT)[0]
            a_sot = struct.unpack_from("<H", a_hdr, OFF_TEAM_SOT)[0]
            h_shots = struct.unpack_from("<H", h_hdr, OFF_TEAM_SHOTS)[0]
            a_shots = struct.unpack_from("<H", a_hdr, OFF_TEAM_SHOTS)[0]
            h_poss_t = struct.unpack_from("<I", h_hdr, OFF_TEAM_POSS_TICKS)[0]
            a_poss_t = struct.unpack_from("<I", a_hdr, OFF_TEAM_POSS_TICKS)[0]

            if h_goals > 30 or a_goals > 30:
                return None

            tot_t = h_poss_t + a_poss_t
            in_match = (h_tid > 0 and a_tid > 0 and (tot_t > 0 or h_goals > 0 or a_goals > 0 or h_shots > 0 or a_shots > 0))
            h_poss = int(round(100.0 * h_poss_t / tot_t)) if tot_t > 0 else 50

            # Matchday slot (0..17) -> actual squad_slot (0..31) mapping (handles subs & pre-match swaps!)
            h_slot_map = mem.read_bytes(ADDR_HOME_SLOT_MAP, 18) or bytes(range(18))
            a_slot_map = mem.read_bytes(ADDR_AWAY_SLOT_MAP, 18) or bytes(range(18))

            # Per-slot goals (sum of 1H+2H+ET1+ET2), assists, shots, u8 yellow & u8 red cards (slots 0..17)
            home_slots = []
            away_slots = []
            for side_base, slot_map, target_list in (
                (ADDR_HOME_STATS, h_slot_map, home_slots),
                (ADDR_AWAY_STATS, a_slot_map, away_slots),
            ):
                for slot in range(18):
                    rec = mem.read_bytes(side_base + OFF_PLAYER_ARRAY + slot * PLAYER_STAT_STRIDE, 0x20)
                    if not rec or len(rec) < 0x1E:
                        continue
                    g_parts = struct.unpack_from("<4H", rec, OFF_PL_GOALS_4H)
                    g = sum(g_parts) if all(x < 20 for x in g_parts) else 0
                    ast = struct.unpack_from("<H", rec, OFF_PL_ASSISTS)[0]
                    sh = struct.unpack_from("<H", rec, OFF_PL_SHOTS)[0]
                    yel = rec[OFF_PL_YELLOWS]
                    red = rec[OFF_PL_REDS]
                    if (0 < g < 20) or (0 < ast < 20) or (0 < yel < 5) or (0 < red < 3):
                        mapped = slot_map[slot] if slot < len(slot_map) else slot
                        squad_slot = int(mapped) if mapped < 32 else slot
                        target_list.append({
                            "match_slot": slot,
                            "slot": squad_slot,
                            "goals": g if g < 20 else 0,
                            "assists": ast if ast < 20 else 0,
                            "shots": sh if sh < 50 else 0,
                            "yellows": int(yel) if yel < 5 else 0,
                            "reds": int(red) if red < 3 else 0,
                        })

            # Recent goal minutes & player IDs (0x016F0BF0)
            recent_goals = []
            mins_b = mem.read_bytes(ADDR_RECENT_GOAL_MINS, 4) or b""
            pids_b = mem.read_bytes(ADDR_RECENT_GOAL_PIDS, 8) or b""
            if len(mins_b) == 4 and len(pids_b) == 8:
                pids = struct.unpack("<4H", pids_b)
                for m_val, pid_val in zip(mins_b, pids):
                    if m_val != 0xFF and 1 <= m_val <= 130 and pid_val > 0:
                        recent_goals.append({"minute": int(m_val), "player_id": int(pid_val)})

            return {
                "live": True,
                "in_match": in_match,
                "home_team_id": h_tid,
                "away_team_id": a_tid,
                "home_goals": int(h_goals),
                "away_goals": int(a_goals),
                "home_shots": int(h_shots),
                "away_shots": int(a_shots),
                "home_sot": int(h_sot),
                "away_sot": int(a_sot),
                "home_possession": h_poss,
                "home_slots": home_slots,
                "away_slots": away_slots,
                "recent_goals": recent_goals,
                "captured_at": time.strftime("%H:%M:%S"),
            }
    except Exception:
        return None


def get_live_or_captured_match() -> Optional[Dict[str, Any]]:
    """Returns live match data if pes2013.exe is in a match, otherwise the last captured match snapshot."""
    global _last_captured_match
    live = read_live_match_raw()
    if live and live.get("in_match"):
        _keep_captured_match(live)
        return live
    if not _last_captured_match and os.path.isfile(LAST_MATCH_PATH):
        try:
            with open(LAST_MATCH_PATH, "r", encoding="utf-8") as f:
                _last_captured_match = json.load(f)
        except (OSError, ValueError):
            pass
    if _last_captured_match:
        return {**_last_captured_match, "live": False}
    return None


def clear_captured_match() -> None:
    global _last_captured_match
    _last_captured_match = None
    try:
        os.remove(LAST_MATCH_PATH)
    except OSError:
        pass


# ------------------------------------------------------------------ Option A: External Direct Match (for users WITHOUT Kitserver)

_u32 = ctypes.WinDLL("user32", use_last_error=True)


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


def _send_scancode_ext(scan: int, extended: bool = False) -> None:
    ext = 0x0001 if extended else 0
    inp_down = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=scan, dwFlags=0x0008 | ext, time=0, dwExtraInfo=0)))
    inp_up = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=scan, dwFlags=0x0008 | 0x0002 | ext, time=0, dwExtraInfo=0)))
    _u32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(_INPUT))
    time.sleep(0.11)
    _u32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(_INPUT))


def _is_pid_foreground(pid: int) -> bool:
    hwnd = _u32.GetForegroundWindow()
    if not hwnd:
        return False
    fg_pid = wt.DWORD(0)
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(fg_pid))
    return int(fg_pid.value) == pid


ADDR_MODE_GROUP = 0x016F07E8     # u32: 0=Title, 1=MainMenu, 2=Options, 3=Exhibition
ADDR_SCREEN_ID = 0x016F07F0      # u32: 0=Title, 2=MainMenu, 11=SideSelect, 18=TeamSelect/PreMatch
ADDR_PREMATCH_FLAG_1 = 0x019ED880  # u32: 0 until Pre-Match menu loads, then 1
ADDR_PREMATCH_FLAG_2 = 0x019ED90C  # u32: 0 until Pre-Match menu loads, then 1


_KEYBOARD_GUID = bytes.fromhex("612b1d6fa0d5cf11bfc7444553540000")


def read_menu_keys(settings_path: str) -> Dict[str, int]:
    """Reads the keyboard bindings from PES 2013's settings.dat (DirectInput DIK codes).

    After the SysKeyboard GUID come 4-byte entries [0, dik_code, axis, action]. Actions 0..9 are
    triangle, circle, CROSS (menu confirm), square, ..., 8/9 = start/select. Enter is NOT confirm.
    """
    keys = {"cross": 0x2D, "circle": 0x20, "start": 0x2F, "select": 0x30}  # defaults: X, D, V, B
    try:
        with open(settings_path, "rb") as f:
            data = f.read()
    except OSError:
        return keys
    base = data.find(_KEYBOARD_GUID)
    if base < 0:
        return keys
    for name, action in (("circle", 1), ("cross", 2), ("start", 8), ("select", 9)):
        entry = data[base + 16 + 4 * action: base + 20 + 4 * action]
        if len(entry) == 4 and entry[3] == action and 0 < entry[1] < 0xFF:
            keys[name] = entry[1]
    return keys


def read_pad_buttons(settings_path: str) -> Dict[str, int]:
    """DirectInput button numbers of the player's gamepad, from settings.dat.

    The gamepad block follows the keyboard one (16-byte GUID + 24 entries of 4 bytes).
    """
    buttons = {"cross": 1, "circle": 0}
    try:
        with open(settings_path, "rb") as f:
            data = f.read()
    except OSError:
        return buttons
    base = data.find(_KEYBOARD_GUID)
    if base < 0:
        return buttons
    base += 112
    for name, action in (("circle", 1), ("cross", 2)):
        entry = data[base + 16 + 4 * action: base + 20 + 4 * action]
        if len(entry) == 4 and entry[3] == action and entry[1] < 32:
            buttons[name] = entry[1]
    return buttons


def _tap_dik(dik: int) -> None:
    _send_scancode_ext(dik & 0x7F, bool(dik & 0x80))


class _JOYINFOEX(ctypes.Structure):
    _fields_ = [(n, wt.DWORD) for n in (
        "dwSize", "dwFlags", "x", "y", "z", "r", "u", "v",
        "buttons", "buttonNumber", "pov", "res1", "res2")]


def is_gamepad_connected() -> bool:
    try:
        for i in range(16):
            info = _JOYINFOEX(dwSize=ctypes.sizeof(_JOYINFOEX), dwFlags=0xFF)
            if ctypes.windll.winmm.joyGetPosEx(i, ctypes.byref(info)) == 0:
                return True
    except Exception:
        pass
    return False


def start_external_direct_match(
    home_id: int,
    away_id: int,
    user_side: str = "home",
    auto_nav: bool = True,
    settings_path: str = "",
    log_path: str = "",
    pad_by_dll: bool = False,
) -> None:
    """Injects Home/Away into pes2013.exe v1.04 RAM
    via WriteProcessMemory and drives PES 2013's verified menu state machine until Pre-Match.
    """
    def _log(msg: str) -> None:
        if not log_path:
            return
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except OSError:
            pass

    def _runner() -> None:
        keys = read_menu_keys(settings_path)
        pad = is_gamepad_connected()
        _log(f"Salto directo {home_id} vs {away_id} lado={user_side} mando={pad} teclas={keys}")
        deadline = time.time() + 180.0
        pid = None
        while time.time() < deadline:
            pid = find_pes2013_pid()
            if pid:
                break
            time.sleep(0.35)
        if not pid:
            _log("No apareció pes2013.exe")
            return

        payload = struct.pack("<HH", int(home_id) & 0xFFFF, int(away_id) & 0xFFFF)
        injected = False
        start_t = time.time()
        last_state = (999, 999)
        state_entered = start_t
        last_key = 0.0
        title_taps = 0
        was_foreground = True
        last_flags = (0, 0)

        while time.time() < deadline:
            time.sleep(0.15)
            cur_pid = find_pes2013_pid()
            if cur_pid != pid:
                _log("pes2013.exe se cerró")
                return
            try:
                with Pes13Memory(pid, writable=True) as mem:
                    mode_group = mem.read_u32(ADDR_MODE_GROUP) or 0
                    screen_id = mem.read_u32(ADDR_SCREEN_ID) or 0
                    confirmed = mem.read_u32(ADDR_HOME_TEAM_ID) or 0xFFFF
                    pre1 = mem.read_u32(ADDR_PREMATCH_FLAG_1) or 0
                    pre2 = mem.read_u32(ADDR_PREMATCH_FLAG_2) or 0

                    if screen_id != 18:
                        for ptr_addr in (ADDR_MATCH_CFG_PTR_1, ADDR_MATCH_CFG_PTR_2):
                            obj = mem.read_u32(ptr_addr)
                            if obj and 0x00400000 <= obj < 0x7FFF0000:
                                if mem.write_bytes(obj + 0x1E, payload):
                                    injected = True

                    if mode_group == 3 and screen_id == 18:
                        # Stadium / ball screen: any further confirm would kick off the match
                        _log("Estado modo=3 pantalla=18: Pre-Partido alcanzado, no se aprieta nada más")
                        return
            except Exception as e:
                _log(f"No se pudo leer la memoria: {e}")
                time.sleep(1.0)
                continue

            if (pre1, pre2) != last_flags:
                last_flags = (pre1, pre2)
                _log(f"Banderas pre-partido={pre1},{pre2} local={confirmed} (modo={mode_group} pantalla={screen_id})")

            if not auto_nav:
                continue

            now = time.time()
            cur_state = (mode_group, screen_id)
            if cur_state != last_state:
                last_state = cur_state
                state_entered = now
                _log(f"Estado modo={mode_group} pantalla={screen_id}")

            foreground = _is_pid_foreground(pid)
            if foreground != was_foreground:
                was_foreground = foreground
                _log("PES en primer plano" if foreground else "PES sin foco: no se envían teclas")
            if not foreground:
                continue

            if mode_group == 0 or screen_id == 0:
                if injected and (now - start_t) >= 3.0 and (now - last_key) >= 0.85:
                    # the failed-online notice (mode 1, screen 0) is dismissed with circle / B
                    if mode_group == 1:
                        cycle = (keys["circle"], keys["cross"])
                    else:
                        cycle = (keys["cross"], keys["circle"], keys["start"], keys["cross"], keys["select"])
                    _tap_dik(cycle[title_taps % len(cycle)])
                    title_taps += 1
                    last_key = now
            elif mode_group == 1 and screen_id == 2:
                if (now - state_entered) >= 0.55 and (now - last_key) >= 0.90:
                    _tap_dik(keys["cross"])
                    last_key = now
            elif mode_group == 2 and screen_id == 3:
                # Exhibition mode selection, cursor on the friendly match
                if (now - state_entered) >= 0.60 and (now - last_key) >= 0.95:
                    _tap_dik(keys["cross"])
                    last_key = now
            elif mode_group == 3 and screen_id == 11:
                if pad:
                    continue  # side is picked on the gamepad (by mlplus.dll, or by the player)
                if (now - state_entered) >= 0.60 and (now - last_key) >= 1.10:
                    if user_side != "none":
                        _send_scancode_ext(0x4D if user_side == "away" else 0x4B, True)
                        time.sleep(0.24)
                    _tap_dik(keys["cross"])
                    last_key = time.time()
            elif mode_group == 3 and screen_id == 15 and pad_by_dll:
                continue  # mlplus.dll confirms with the gamepad; two senders could kick off the match
            elif mode_group in (1, 3):
                if (now - state_entered) >= 0.60 and (now - last_key) >= 0.95:
                    _tap_dik(keys["cross"])
                    last_key = now

        _log("Tiempo agotado sin llegar a Pre-Partido")

    threading.Thread(target=_runner, name="mlplus-ext-directmatch", daemon=True).start()
