"""PES 2013 binary I/O: EDIT.bin encryption/reading/writing, AFS emblems/logos, and safe game sync.

Based on the verified PES 2013 PC formats from pes-2013-conocimietnos and PES-13-OTPE.
"""

from __future__ import annotations

import binascii
import glob
import hashlib
import io
import ctypes
import os
import re
import shutil
import struct
import subprocess
import time
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

# ------------------------------------------------------------------ EDIT.bin constants

MAGIC = b"\x00\x00\x73\xf5"
SIZE = 7906768

P_OFF, P_REC, P_N = 808, 228, 12000
N_OFF, N_REC, N_N = 2736808, 1460, 610
S_OFF, S_REC, S_N = 3685968, 164, 480
K_OFF, K_REC, K_N = 3764688, 316, 480
T_OFF, T_REC, T_N = 3916368, 2756, 480
LANGS, LANG_LEN = 20, 72
SLOTS = 32
FORM_OFF = 1628
FORM_LEN = 196

EMB_OFF, EMB_W, EMB_N = 5380840, 128, 50
EMB_SIZE = EMB_W * EMB_W * 3
EMB_USED = EMB_OFF + 51 * EMB_SIZE
EMB_FLAG = 0x200000
NATIONAL_MAX_ID = 99

STRUCT_OFF = 5336492
COMP_OFF = 5331394
SPECIAL_TEAM_IDS = (199, 200)  # PES United / WE United

POS = ("GK", "CWP", "CB", "LB", "RB", "DMF", "CMF", "LMF", "RMF", "AMF", "LWF", "RWF", "SS", "CF")
POS_BYTE = (122, 123, 124, 135, 136, 126, 128, 137, 138, 130, 140, 142, 132, 133)

ABIL = (
    "Attack", "Defence", "Body balance", "Stamina", "Top speed", "DEF awareness", "Responsiveness",
    "Explosive power", "Dribble accuracy", "Dribble speed", "Short pass accuracy", "Short pass speed",
    "Long pass accuracy", "Long pass speed", "Shot accuracy", "Shot power", "Tactical awareness",
    "Free kick accuracy", "Swerve", "Header accuracy", "Jump", "Teamwork", "Technique", "ATK awareness",
    "Mentality", "Goalkeeping",
)
ABIL_ES = (
    "Ataque", "Defensa", "Equilibrio", "Resistencia", "Velocidad punta", "Conciencia DEF", "Reacción",
    "Potencia explosiva", "Precisión regate", "Velocidad regate", "Precisión pase corto", "Velocidad pase corto",
    "Precisión pase largo", "Velocidad pase largo", "Precisión tiro", "Potencia tiro", "Conciencia táctica",
    "Precisión tiro libre", "Efecto", "Cabeceo", "Salto", "Trabajo en equipo", "Técnica", "Conciencia ATQ",
    "Mentalidad", "Portería",
)
ABIL_BYTE = 122

FIELDS = {
    "foot": (120, 0, 1, 1),
    "reg_pos": (121, 4, 4, 1),
    "weak_use": (148, 3, 3, 1),
    "injury": (148, 6, 2, 1),
    "form": (149, 0, 3, 1),
    "weak_acc": (149, 3, 3, 1),
    "side": (149, 6, 2, 1),
    "weight": (164, 7, 7, 2),
    "hair_id": (168, 0, 11, 4),
    "face_id": (168, 16, 11, 4),
    "nationality": (216, 0, 12, 2),
    "age": (218, 0, 5, 1),
    "height": (224, 0, 8, 1),
}

# League table layout in EDIT.bin (name, first slot, size, competition record, dt04 logo entry)
_LEAGUES_DEF = (
    ("English League", 1, 20, 0, 45),
    ("Ligue 1", 21, 20, 2, 46),
    ("Serie A", 41, 20, 8, 47),
    ("Eredivisie", 61, 18, 6, 48),
    ("Liga BBVA", 79, 20, 10, 49),
    ("Liga Portuguesa", 99, 16, 12, 51),
    ("Liga do Brasil", 115, 20, 14, 52),
    ("PES League", 135, 18, 4, 50),
    ("WE League", 193, 18, 16, 71),
    ("Other European teams", 153, 24, -1, -1),
)

# Role code -> Position string (from doc 03)
ROLE_TO_POS = {
    0: "GK",
    1: "CB", 2: "CB", 3: "CB", 7: "CB",
    4: "CWP",
    8: "LB", 9: "RB",
    10: "DMF", 11: "DMF", 12: "DMF", 14: "DMF",
    17: "CMF", 18: "CMF", 19: "CMF", 20: "CMF", 21: "CMF",
    22: "LMF", 23: "RMF",
    24: "AMF", 25: "AMF", 26: "AMF", 28: "AMF",
    29: "LWF", 30: "RWF",
    31: "SS", 32: "SS", 33: "SS", 35: "SS",
    36: "CF", 37: "CF", 38: "CF", 40: "CF",
}

def role_for_position(pos_name: str, width: int) -> int:
    """Computes PES 2013 role code for a position name and pitch width (left/centre/right lane)."""
    lane = 0 if width < 45 else (1 if width <= 58 else 2)
    if pos_name == "GK":
        return 0
    if pos_name == "CWP":
        return 4
    if pos_name == "CB":
        return (1, 3, 7)[lane]
    if pos_name == "LB":
        return 8
    if pos_name == "RB":
        return 9
    if pos_name == "DMF":
        return 10 + 2 * lane
    if pos_name == "CMF":
        return 17 + 2 * lane
    if pos_name == "LMF":
        return 22
    if pos_name == "RMF":
        return 23
    if pos_name == "AMF":
        return 24 + 2 * lane
    if pos_name == "LWF":
        return 29
    if pos_name == "RWF":
        return 30
    if pos_name == "SS":
        return 31 + 2 * lane
    return 36 + 2 * lane  # CF


_LANE_CODES = {1, 3, 7, 10, 12, 14, 17, 19, 21, 24, 26, 28, 31, 33, 35, 36, 38, 40}


def update_role_lane(role_code: int, width: int) -> int:
    if role_code == 0 or role_code not in _LANE_CODES:
        return role_code
    pos = ROLE_TO_POS.get(role_code, "CMF")
    return role_for_position(pos, width)


def formation_shape(slots11: List[Tuple[int, ...]]) -> str:
    """Computes '4-4-2' style shape string from the 10 outfield role codes."""
    lines = [0, 0, 0, 0, 0]
    for s in slots11[1:11]:
        pos = ROLE_TO_POS.get(int(s[0]), "CMF")
        if pos in ("CWP", "CB", "LB", "RB"):
            lines[0] += 1
        elif pos == "DMF":
            lines[1] += 1
        elif pos in ("CMF", "LMF", "RMF"):
            lines[2] += 1
        elif pos == "AMF":
            lines[3] += 1
        else:
            lines[4] += 1
    parts = [str(x) for x in lines if x > 0]
    return "-".join(parts) if parts else "4-4-2"


POS_TO_DEFAULT_ROLE = {
    "GK": 0, "CWP": 4, "CB": 3, "LB": 8, "RB": 9,
    "DMF": 12, "CMF": 19, "LMF": 22, "RMF": 23,
    "AMF": 26, "LWF": 29, "RWF": 30, "SS": 33, "CF": 38,
}

# Standard formation presets: list of 11 (role_code, depth, width) for slots 0..10 (slot 0 is GK)
FORMATION_PRESETS: Dict[str, List[Tuple[int, int, int]]] = {
    "4-4-2": [
        (0, 4, 50),
        (8, 15, 14), (1, 13, 38), (7, 13, 62), (9, 15, 86),
        (22, 30, 14), (17, 26, 38), (21, 26, 62), (23, 30, 86),
        (36, 42, 38), (40, 42, 62),
    ],
    "4-3-3": [
        (0, 4, 50),
        (8, 15, 14), (1, 13, 38), (7, 13, 62), (9, 15, 86),
        (12, 23, 50), (17, 30, 32), (21, 30, 68),
        (29, 40, 16), (38, 43, 50), (30, 40, 84),
    ],
    "4-2-3-1": [
        (0, 4, 50),
        (8, 15, 14), (1, 13, 38), (7, 13, 62), (9, 15, 86),
        (10, 22, 38), (14, 22, 62),
        (22, 34, 16), (26, 34, 50), (23, 34, 84),
        (38, 43, 50),
    ],
    "3-5-2": [
        (0, 4, 50),
        (1, 13, 26), (3, 12, 50), (7, 13, 74),
        (22, 29, 12), (10, 23, 38), (14, 23, 62), (26, 33, 50), (23, 29, 88),
        (36, 42, 38), (40, 42, 62),
    ],
    "5-3-2": [
        (0, 4, 50),
        (8, 17, 12), (1, 12, 32), (3, 11, 50), (7, 12, 68), (9, 17, 88),
        (17, 27, 30), (12, 24, 50), (21, 27, 70),
        (36, 42, 38), (40, 42, 62),
    ],
    "4-1-2-1-2": [
        (0, 4, 50),
        (8, 15, 14), (1, 13, 38), (7, 13, 62), (9, 15, 86),
        (12, 22, 50), (22, 29, 20), (23, 29, 80), (26, 35, 50),
        (36, 42, 38), (40, 42, 62),
    ],
}


# ------------------------------------------------------------------ encryption

_A = _C = None


def _streams(n: int):
    global _A, _C
    if _A is None or len(_A) < n:
        a = np.full(n, 1103515245, dtype=np.uint32)
        a[0] = 1
        with np.errstate(over="ignore"):
            A = np.cumprod(a, dtype=np.uint32)
            C = np.zeros(n, dtype=np.uint32)
            C[1:] = np.cumsum(A[:-1], dtype=np.uint32) * np.uint32(12345)
        _A, _C = A, C
    return _A[:n], _C[:n]


def _xor(b: bytearray, start: int, end: int, key: int) -> None:
    n = end - start
    if n <= 0:
        return
    A, C = _streams(n)
    with np.errstate(over="ignore"):
        k = (A * np.uint32(key & 0xFFFFFFFF) + C).astype(np.uint32)
    sh = ((k >> 16) & 15).astype(np.int32)
    ks = (k.view(np.int32) >> sh) & 0xFF
    seg = np.frombuffer(b, dtype=np.uint8, count=n, offset=start).copy()
    seg ^= ks.astype(np.uint8)
    b[start:end] = seg.tobytes()


def crc16(b: bytearray, off: int, n: int) -> int:
    return (~binascii.crc_hqx(bytes(b[off:off + n]), 0)) & 0xFFFF


def decrypt(data: bytes) -> bytearray:
    b = bytearray(data)
    if b[:4] != MAGIC:
        raise ValueError("No es un archivo save de PES 2013 válido")
    k1 = struct.unpack_from("<H", b, 774)[0]
    _xor(b, 4, 774, k1)
    k2 = k1 ^ struct.unpack_from("<H", b, 772)[0]
    _xor(b, 776, len(b), k2)
    return b


def encrypt(plain: bytearray) -> bytearray:
    b = bytearray(plain)
    b[784:788] = b"\0\0\0\0"
    struct.pack_into("<I", b, 784, zlib.crc32(bytes(b[776:])) & 0xFFFFFFFF)
    struct.pack_into("<H", b, 772, crc16(b, 776, len(b) - 776))
    struct.pack_into("<H", b, 774, crc16(b, 0, 774))
    k1 = struct.unpack_from("<H", b, 774)[0]
    k2 = k1 ^ struct.unpack_from("<H", b, 772)[0]
    _xor(b, 776, len(b), k2)
    _xor(b, 4, 774, k1)
    return b


def cstr(b: bytearray, off: int, n: int) -> str:
    raw = bytes(b[off:off + n]).split(b"\0", 1)[0]
    return raw.decode("utf-8", "replace").strip()


def put_str(b: bytearray, off: int, n: int, s: str) -> None:
    raw = s.encode("utf-8")[:n - 1]
    while raw:
        try:
            raw.decode("utf-8")
            break
        except UnicodeDecodeError:
            raw = raw[:-1]
    b[off:off + n] = raw + b"\0" * (n - len(raw))


def rgb555_to_hex(val: int) -> str:
    r = ((val & 0x1F) * 255) // 31
    g = (((val >> 5) & 0x1F) * 255) // 31
    b = (((val >> 10) & 0x1F) * 255) // 31
    return f"#{r:02x}{g:02x}{b:02x}"


# ------------------------------------------------------------------ EditBin class

@dataclass
class PesTeam:
    id: int
    names: List[str]
    abbr: str
    n_idx: int
    s_idx: Optional[int] = None
    t_idx: Optional[int] = None
    emblem_ref: int = 0
    emblem_flag: bool = False
    color1: str = "#22c55e"
    color2: str = "#ffffff"

    def name(self) -> str:
        for i in (0, 1, 2, 3, 4):
            if i < len(self.names) and self.names[i]:
                return self.names[i]
        return f"Team {self.id}"

    def is_national(self) -> bool:
        return 0 < self.id <= NATIONAL_MAX_ID


@dataclass
class PesLeagueInfo:
    id: str
    name: str
    team_ids: List[int]
    record: int
    logo_entry: int


class EditBin:
    def __init__(self, path: Optional[str] = None, data: Optional[bytes] = None):
        self.path = path
        if data is None:
            if not path:
                raise ValueError("Se requiere ruta o datos de EDIT.bin")
            with open(path, "rb") as f:
                data = f.read()
        self.data = decrypt(data) if data[:4] == MAGIC and self._encrypted(data) else bytearray(data)
        if len(self.data) < T_OFF + T_REC * T_N:
            raise ValueError(f"EDIT.bin demasiado corto ({len(self.data)} bytes)")
        self.pidx: Dict[int, int] = {}
        self.teams: Dict[int, PesTeam] = {}
        self.index()

    @staticmethod
    def _encrypted(data: bytes) -> bool:
        return struct.unpack_from("<I", data, 780)[0] != len(data) - 808

    def index(self) -> None:
        d = self.data
        self.pidx = {}
        for i in range(P_N):
            pid = struct.unpack_from("<I", d, P_OFF + i * P_REC)[0]
            if pid:
                self.pidx[pid] = i
        self.teams = {}
        for i in range(N_N):
            o = N_OFF + i * N_REC
            tid = struct.unpack_from("<H", d, o + 1444)[0]
            if tid == 0 or tid in self.teams:
                continue
            names = [cstr(d, o + k * LANG_LEN, LANG_LEN) for k in range(LANGS)]
            abbr = cstr(d, o + 1440, 4) or (names[0][:3].upper() if names[0] else "CLB")
            emb_ref = struct.unpack_from("<H", d, o + 1446)[0]
            c1 = struct.unpack_from("<H", d, o + 1448)[0]
            c2 = struct.unpack_from("<H", d, o + 1450)[0]
            flags = struct.unpack_from("<I", d, o + 1456)[0]
            t = PesTeam(
                id=tid,
                names=names,
                abbr=abbr,
                n_idx=i,
                emblem_ref=emb_ref,
                emblem_flag=bool(flags & EMB_FLAG),
                color1=rgb555_to_hex(c1) if c1 else "#22c55e",
                color2=rgb555_to_hex(c2) if c2 else "#e2e8f0",
            )
            self.teams[tid] = t
        for i in range(S_N):
            tid = struct.unpack_from("<I", d, S_OFF + i * S_REC)[0]
            if tid in self.teams:
                self.teams[tid].s_idx = i
        for i in range(T_N):
            tid = struct.unpack_from("<H", d, T_OFF + i * T_REC)[0]
            if tid in self.teams:
                self.teams[tid].t_idx = i

    # -------------------------------------------------- players
    def padr(self, pid: int) -> int:
        return P_OFF + self.pidx[pid] * P_REC

    def get(self, pid: int, fld: str) -> int:
        byte, bit, width, nb = FIELDS[fld]
        a = self.padr(pid) + byte
        v = int.from_bytes(self.data[a:a + nb], "little")
        return (v >> bit) & ((1 << width) - 1)

    def set(self, pid: int, fld: str, value: int) -> None:
        byte, bit, width, nb = FIELDS[fld]
        a = self.padr(pid) + byte
        v = int.from_bytes(self.data[a:a + nb], "little")
        m = ((1 << width) - 1) << bit
        v = (v & ~m) | ((int(value) << bit) & m)
        self.data[a:a + nb] = v.to_bytes(nb, "little")

    def flag(self, pid: int, byte: int, bit: int) -> int:
        return (self.data[self.padr(pid) + byte] >> bit) & 1

    def ability(self, pid: int, k: int) -> int:
        return self.data[self.padr(pid) + ABIL_BYTE + k] & 0x7F

    def set_ability(self, pid: int, k: int, v: int) -> None:
        v = max(40, min(99, int(v)))
        a = self.padr(pid) + ABIL_BYTE + k
        self.data[a] = (self.data[a] & 0x80) | (v & 0x7F)

    def abilities(self, pid: int) -> List[int]:
        base = self.padr(pid) + ABIL_BYTE
        return [self.data[base + k] & 0x7F for k in range(26)]

    def player_name(self, pid: int) -> str:
        return cstr(self.data, self.padr(pid) + 50, 46)

    def shirt_name(self, pid: int) -> str:
        return cstr(self.data, self.padr(pid) + 96, 16)

    def reg_pos(self, pid: int) -> str:
        code = self.get(pid, "reg_pos")
        return POS[code] if 0 <= code < len(POS) else "CMF"

    def positions(self, pid: int) -> List[str]:
        return [POS[k] for k in range(len(POS)) if self.flag(pid, POS_BYTE[k], 7)]

    def overall(self, pid: int) -> int:
        """Position-weighted PES 2013 overall rating (closer to in-game OVR than raw average)."""
        ab = self.abilities(pid)
        pos = self.reg_pos(pid)
        # indices: 0=Atk,1=Def,2=Bal,3=Sta,4=Spd,6=Resp,7=Exp,8=DrA,9=DrS,10=SpA,11=SpS,
        #          12=LpA,13=LpS,14=ShA,15=ShP,17=FKA,18=Swr,19=Hdr,20=Jmp,21=Tmw,22=Tec,24=Mnt,25=GK
        if pos == "GK":
            w = [(25, 0.34), (1, 0.24), (6, 0.16), (2, 0.08), (20, 0.08), (24, 0.06), (21, 0.04)]
        elif pos in ("CB", "CWP"):
            w = [(1, 0.28), (2, 0.16), (6, 0.12), (19, 0.10), (20, 0.10), (4, 0.08), (24, 0.08), (21, 0.08)]
        elif pos in ("LB", "RB"):
            w = [(1, 0.18), (3, 0.14), (4, 0.14), (7, 0.10), (6, 0.10), (12, 0.10), (10, 0.08), (8, 0.08), (21, 0.08)]
        elif pos == "DMF":
            w = [(1, 0.18), (3, 0.13), (2, 0.12), (10, 0.12), (12, 0.10), (6, 0.10), (21, 0.10), (22, 0.08), (24, 0.07)]
        elif pos == "CMF":
            w = [(10, 0.16), (12, 0.12), (22, 0.13), (3, 0.12), (8, 0.10), (21, 0.11), (0, 0.09), (1, 0.09), (6, 0.08)]
        elif pos in ("LMF", "RMF"):
            w = [(4, 0.15), (7, 0.13), (8, 0.14), (9, 0.12), (10, 0.11), (12, 0.11), (3, 0.10), (22, 0.08), (0, 0.06)]
        elif pos == "AMF":
            w = [(0, 0.15), (10, 0.15), (22, 0.15), (8, 0.14), (12, 0.10), (14, 0.09), (6, 0.08), (7, 0.07), (21, 0.07)]
        elif pos in ("LWF", "RWF"):
            w = [(0, 0.15), (4, 0.15), (7, 0.14), (8, 0.14), (9, 0.12), (22, 0.10), (14, 0.10), (10, 0.05), (12, 0.05)]
        elif pos == "SS":
            w = [(0, 0.18), (14, 0.14), (8, 0.13), (22, 0.12), (6, 0.10), (7, 0.10), (4, 0.09), (10, 0.08), (15, 0.06)]
        else:  # CF
            w = [(0, 0.22), (14, 0.18), (6, 0.12), (2, 0.10), (15, 0.09), (19, 0.08), (4, 0.08), (7, 0.07), (22, 0.06)]
        score = sum(ab[idx] * wt for idx, wt in w)
        return max(40, min(99, int(round(score))))

    def player_age(self, pid: int) -> int:
        # PES 2013 stores age - 15 in 5 bits (range 15..46)
        raw = self.get(pid, "age")
        return max(15, min(46, raw + 15))

    def set_player_age(self, pid: int, age: int) -> None:
        self.set(pid, "age", max(0, min(31, int(age) - 15)))

    def player_height(self, pid: int) -> int:
        return self.get(pid, "height") + 100 if self.get(pid, "height") < 120 else self.get(pid, "height")

    # -------------------------------------------------- squads & tactics
    def sadr(self, team: PesTeam) -> int:
        return S_OFF + team.s_idx * S_REC

    def squad(self, team: PesTeam) -> List[Tuple[int, int]]:
        if team.s_idx is None:
            return []
        a = self.sadr(team)
        ids = struct.unpack_from("<32I", self.data, a + 4)
        nums = self.data[a + 132:a + 164]
        return [(ids[k], nums[k]) for k in range(SLOTS)]

    def set_squad(self, team: PesTeam, entries: List[Tuple[int, int]]) -> None:
        if team.s_idx is None:
            return
        a = self.sadr(team)
        padded = list(entries)[:SLOTS] + [(0, 0)] * max(0, SLOTS - len(entries))
        struct.pack_into("<32I", self.data, a + 4, *[e[0] for e in padded])
        self.data[a + 132:a + 164] = bytes(e[1] & 0xFF for e in padded)

    def tadr(self, team: PesTeam) -> int:
        return T_OFF + team.t_idx * T_REC

    def formation(self, team: PesTeam) -> List[Tuple[int, int, int, int, int, int]]:
        """Returns 11 (role, depth, width, arrows, emphasis, marking) tuples from formation copy 1."""
        if team.t_idx is None:
            return [(r, d, w, 0, 1, 255) for (r, d, w) in FORMATION_PRESETS["4-4-2"]]
        a = self.tadr(team) + FORM_OFF
        roles = list(self.data[a + 24:a + 35])
        arrows = list(self.data[a + 35:a + 46])
        emphasis = list(self.data[a + 46:a + 57])
        marking = list(self.data[a + 79:a + 90])
        coords = [(4, 50)]
        for i in range(10):
            depth = self.data[a + 4 + i * 2]
            width = self.data[a + 4 + i * 2 + 1]
            coords.append((depth, width))
        return [(roles[i], coords[i][0], coords[i][1], arrows[i], emphasis[i], marking[i]) for i in range(11)]

    def set_formation(self, team: PesTeam, slots11: List[Tuple[int, ...]]) -> None:
        """Writes 11 (role, depth, width[, arrows, emphasis, marking]) into all 4 formation copies."""
        if team.t_idx is None or len(slots11) < 11:
            return
        for copy_idx in range(4):
            a = self.tadr(team) + FORM_OFF + copy_idx * FORM_LEN
            for i in range(11):
                s = slots11[i]
                role, depth, width = int(s[0]), int(s[1]), int(s[2])
                self.data[a + 24 + i] = role & 0xFF
                if i >= 1:
                    self.data[a + 4 + (i - 1) * 2] = max(2, min(48, depth)) & 0xFF
                    self.data[a + 4 + (i - 1) * 2 + 1] = max(2, min(98, width)) & 0xFF
                if len(s) >= 4:
                    self.data[a + 35 + i] = int(s[3]) & 0xFF
                if len(s) >= 5:
                    self.data[a + 46 + i] = max(0, min(2, int(s[4]))) & 0xFF
                if len(s) >= 6:
                    self.data[a + 79 + i] = int(s[5]) & 0xFF

    def strategy(self, team: PesTeam) -> List[int]:
        if team.t_idx is None:
            return [60, 55, 50, 55, 55, 50, 50]
        a = self.tadr(team) + FORM_OFF + 180
        return list(self.data[a:a + 7])

    def set_strategy(self, team: PesTeam, values: List[int]) -> None:
        if team.t_idx is None or len(values) < 7:
            return
        for copy_idx in range(4):
            a = self.tadr(team) + FORM_OFF + copy_idx * FORM_LEN + 180
            self.data[a:a + 7] = bytes(max(0, min(100, int(v))) for v in values[:7])

    def takers(self, team: PesTeam) -> List[int]:
        if team.t_idx is None:
            return [0, 0, 0, 0, 0, 0, 0]
        a = self.tadr(team) + 1620
        return list(self.data[a:a + 7])

    def set_takers(self, team: PesTeam, values: List[int]) -> None:
        if team.t_idx is None or len(values) < 7:
            return
        a = self.tadr(team) + 1620
        self.data[a:a + 7] = bytes(max(0, min(31, int(v))) for v in values[:7])

    # -------------------------------------------------- edited emblems in EDIT.bin
    def edited_emblem_image(self, team: PesTeam) -> Optional[Image.Image]:
        if not (team.emblem_ref & 0x8000):
            return None
        slot = team.emblem_ref & 0x7FFF
        if slot >= EMB_N:
            return None
        off = EMB_OFF + slot * EMB_SIZE
        raw = self.data[off:off + EMB_SIZE]
        if len(raw) < EMB_SIZE or not any(raw):
            return None
        # 24-bit big-endian R6G6B6A6 per pixel
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(EMB_W * EMB_W, 3)
        packed = (
            (arr[:, 0].astype(np.uint32) << 16)
            | (arr[:, 1].astype(np.uint32) << 8)
            | arr[:, 2].astype(np.uint32)
        )
        r6 = (packed >> 18) & 0x3F
        g6 = (packed >> 12) & 0x3F
        b6 = (packed >> 6) & 0x3F
        a6 = packed & 0x3F
        rgba = np.empty((EMB_W * EMB_W, 4), dtype=np.uint8)
        rgba[:, 0] = (r6 << 2) | (r6 >> 4)
        rgba[:, 1] = (g6 << 2) | (g6 >> 4)
        rgba[:, 2] = (b6 << 2) | (b6 >> 4)
        rgba[:, 3] = (a6 << 2) | (a6 >> 4)
        return Image.fromarray(rgba.reshape(EMB_W, EMB_W, 4), mode="RGBA")

    # -------------------------------------------------- leagues
    def leagues(self) -> List[PesLeagueInfo]:
        d = self.data
        if len(d) < STRUCT_OFF + 211 * 2 or struct.unpack_from("<H", d, STRUCT_OFF)[0] != 1:
            return []
        out: List[PesLeagueInfo] = []
        for idx, (default_name, start, size, record, logo) in enumerate(_LEAGUES_DEF):
            raw_ids = struct.unpack_from(f"<{size}H", d, STRUCT_OFF + start * 2)
            ids = [i for i in raw_ids if i in self.teams and self.teams[i].s_idx is not None and i not in SPECIAL_TEAM_IDS]
            # Preserve unique order
            seen = set()
            unique_ids = []
            for i in ids:
                if i not in seen:
                    seen.add(i)
                    unique_ids.append(i)
            name = default_name
            if record >= 0:
                o = COMP_OFF + record * 196
                n_str = bytes(d[o:o + 76]).split(b"\0")[0].decode("utf-8", "replace").strip()
                if n_str:
                    name = n_str
            if unique_ids:
                out.append(PesLeagueInfo(
                    id=f"lg_{idx}",
                    name=name,
                    team_ids=unique_ids,
                    record=record,
                    logo_entry=logo,
                ))
        return out

    def save(self, path: Optional[str] = None, make_backup: bool = True) -> None:
        target = path or self.path
        if not target:
            raise ValueError("No hay ruta destino para guardar EDIT.bin")
        if make_backup and os.path.isfile(target):
            orig_bak = target + ".pes13manager-original"
            if not os.path.isfile(orig_bak):
                shutil.copy2(target, orig_bak)
        with open(target, "wb") as f:
            f.write(encrypt(self.data))
        self.path = target


# ------------------------------------------------------------------ AFS / Emblem extraction

def _wesys(b: bytes) -> bool:
    return len(b) >= 16 and b[3:8] == b"WESYS"


def _unpack_entry(b: bytes) -> bytes:
    if _wesys(b):
        if b[2] == 1:
            return zlib.decompress(b[16:])
        return b[16:16 + struct.unpack_from("<I", b, 8)[0]]
    return b


def _item_texture(b: bytes) -> bytes:
    if _wesys(b):
        return zlib.decompress(b[16:]) if b[2] == 1 else b[16:]
    return b


def _we00_image(t: bytes) -> Optional[Image.Image]:
    if len(t) < 16 or t[:4] != b"WE00":
        return None
    bits = t[7]
    w, h = struct.unpack_from("<HH", t, 8)
    po, xo = struct.unpack_from("<HH", t, 12)
    if bits == 8:
        im = Image.frombytes("P", (w, h), bytes(t[xo:xo + w * h]))
        im.putpalette(bytes(t[po:po + 1024]), rawmode="RGBA")
        return im.convert("RGBA")
    if bits == 32:
        return Image.frombytes("RGBA", (w, h), bytes(t[xo:xo + w * h * 4]))
    return None


def _read_img_entry(img_path: str, n: int) -> Optional[bytes]:
    if not img_path or not os.path.isfile(img_path):
        return None
    try:
        with open(img_path, "rb") as f:
            head = f.read(8)
            if head[:4] != b"AFS\0":
                return None
            cnt = struct.unpack_from("<I", head, 4)[0]
            if n >= cnt:
                return None
            f.seek(8 + 8 * n)
            off, size = struct.unpack("<II", f.read(8))
            if size == 0:
                return None
            f.seek(off)
            return f.read(size)
    except OSError:
        return None


def _kitserver_dir(game_dir: str) -> Optional[str]:
    if not game_dir:
        return None
    for p in (
        game_dir,
        os.path.join(game_dir, "kitserver"),
        os.path.join(game_dir, "Kitserver"),
        os.path.join(game_dir, "Server"),
    ):
        if os.path.isfile(os.path.join(p, "config.txt")):
            return p
    return None


def _afs2fs_roots(ks: str) -> List[str]:
    roots: List[str] = []
    section = ""
    try:
        text = open(os.path.join(ks, "config.txt"), "rb").read().decode("utf-8-sig", "replace")
    except OSError:
        return roots
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("["):
            section = s.lower()
        elif section == "[afs2fs]":
            m = re.match(r'img\.dir\s*=\s*"?([^"]+)"?', s)
            if m:
                p = m.group(1).strip()
                roots.append(os.path.normpath(p if os.path.isabs(p) else os.path.join(ks, p)))
    return roots


def _afs2fs_file(roots: List[str], img_name: str, n: int) -> Optional[str]:
    found = None
    for r in roots:
        for f in glob.glob(os.path.join(r, "img", img_name, f"*_{n}.bin")):
            found = f
    return found


def _find_dlc(game_dir: str) -> Optional[str]:
    pd = os.environ.get("ProgramData") or r"C:\ProgramData"
    for p in (
        os.path.join(pd, "KONAMI", "Pro Evolution Soccer 2013", "download", "dt0f.img"),
        os.path.join(game_dir or "", "img", "dt0f.img"),
    ):
        try:
            with open(p, "rb") as f:
                head = f.read(8)
                if head[:4] != b"AFS\0" or struct.unpack_from("<I", head, 4)[0] <= 2001:
                    continue
                f.seek(8 + 8 * 1997)
                if struct.unpack("<II", f.read(8))[1] > 0:
                    return p
        except OSError:
            continue
    return None


class EmblemExtractor:
    """Loads & caches PES 2013 club emblems and league logos from EDIT.bin + afs2fs + img packs.

    Automatically invalidates both in-memory packs and on-disk PNG cache whenever the
    game_dir or any underlying emblem pack / afs2fs file changes on disk.
    """

    def __init__(self, game_dir: str, cache_dir: str):
        self.game_dir = os.path.normpath(game_dir or "")
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self._packs: Optional[List[Dict[str, bytes]]] = None
        self._packs_sig: str = ""

    def _resolve_pack_sources(self) -> List[Tuple[str, Optional[str], Optional[int]]]:
        """Returns ordered list of (kind, file_path, entry_id_or_none) for emblem packs."""
        ks = _kitserver_dir(self.game_dir)
        roots = _afs2fs_roots(ks) if ks else []
        out: List[Tuple[str, Optional[str], Optional[int]]] = []
        # Priority: dt0f #2739 (afs2fs -> DLC/img), then dt04 #77 (afs2fs -> img)
        for img_name, entry_id in (("dt0f.img", 2739), ("dt04.img", 77)):
            p = _afs2fs_file(roots, img_name, entry_id) if roots else None
            if p and os.path.isfile(p):
                out.append(("file", p, None))
            elif img_name == "dt0f.img":
                dlc = _find_dlc(self.game_dir)
                if dlc and os.path.isfile(dlc):
                    out.append(("afs", dlc, entry_id))
            else:
                img_p = os.path.join(self.game_dir, "img", img_name)
                if os.path.isfile(img_p):
                    out.append(("afs", img_p, entry_id))
        return out

    def source_signature(self, edit_path: str = "") -> str:
        parts = [self.game_dir.lower()]
        for kind, p, eid in self._resolve_pack_sources():
            if p and os.path.isfile(p):
                try:
                    st = os.stat(p)
                    parts.append(f"{kind}:{p.lower()}:{eid}:{st.st_mtime_ns}:{st.st_size}")
                except OSError:
                    pass
        if edit_path and os.path.isfile(edit_path):
            try:
                st = os.stat(edit_path)
                parts.append(f"edit:{edit_path.lower()}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                pass
        return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:12]

    def _load_packs(self) -> List[Dict[str, bytes]]:
        sig = self.source_signature()
        if self._packs is not None and self._packs_sig == sig:
            return self._packs
        packs: List[Dict[str, bytes]] = []
        for kind, p, eid in self._resolve_pack_sources():
            if not p:
                continue
            try:
                if kind == "file":
                    with open(p, "rb") as f:
                        src = f.read()
                else:
                    src = _read_img_entry(p, eid or 0)
                if not src:
                    continue
                body = _unpack_entry(src)
                cnt, st = struct.unpack_from("<II", body, 0)
                idx_map: Dict[str, bytes] = {}
                for k in range(cnt):
                    off, size, no = struct.unpack_from("<IIi", body, st + 12 * k)
                    if off and size and no > 0:
                        end = body.index(b"\0", no)
                        name = body[no:end].decode("ascii", "replace")
                        idx_map[name] = body[off:off + size]
                if idx_map:
                    packs.append(idx_map)
            except Exception:
                continue
        self._packs = packs
        self._packs_sig = sig
        return packs

    def get_team_emblem_png(self, eb: EditBin, team_id: int) -> Optional[bytes]:
        sig = self.source_signature(eb.path or "")
        sub_cache = os.path.join(self.cache_dir, sig)
        cache_path = os.path.join(sub_cache, f"team_{team_id}.png")
        if os.path.isfile(cache_path):
            with open(cache_path, "rb") as f:
                return f.read()

        img: Optional[Image.Image] = None
        team = eb.teams.get(team_id)
        if team and team.emblem_flag and (team.emblem_ref & 0x8000):
            img = eb.edited_emblem_image(team)

        if img is None:
            lookup_id = team_id
            if team and not (team.emblem_ref & 0x8000) and team.emblem_ref not in (0, 0xFFFF):
                lookup_id = team.emblem_ref
            names = [f"emblem_8080_{lookup_id:04d}_f", f"emblem_8080_{lookup_id:04d}_r"]
            if lookup_id != team_id:
                names += [f"emblem_8080_{team_id:04d}_f", f"emblem_8080_{team_id:04d}_r"]
            for pack in self._load_packs():
                for nm in names:
                    if nm in pack:
                        try:
                            img = _we00_image(_item_texture(pack[nm]))
                            if img is not None:
                                break
                        except Exception:
                            continue
                if img is not None:
                    break

        if img is None:
            return None
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()
        try:
            os.makedirs(sub_cache, exist_ok=True)
            with open(cache_path, "wb") as f:
                f.write(data)
        except OSError:
            pass
        return data

    def get_league_logo_png(self, logo_entry: int) -> Optional[bytes]:
        if logo_entry < 0:
            return None
        sig = self.source_signature()
        sub_cache = os.path.join(self.cache_dir, sig)
        cache_path = os.path.join(sub_cache, f"league_{logo_entry}.png")
        if os.path.isfile(cache_path):
            with open(cache_path, "rb") as f:
                return f.read()
        ks = _kitserver_dir(self.game_dir)
        roots = _afs2fs_roots(ks) if ks else []
        raw = None
        p = _afs2fs_file(roots, "dt04.img", logo_entry) if roots else None
        if p and os.path.isfile(p):
            with open(p, "rb") as f:
                raw = f.read()
        else:
            raw = _read_img_entry(os.path.join(self.game_dir, "img", "dt04.img"), logo_entry)
        if not raw:
            return None
        try:
            body = _unpack_entry(raw)
            cnt, table = struct.unpack_from("<II", body, 0)
            if not cnt:
                return None
            off, size = struct.unpack_from("<II", body, table)
            img = _we00_image(_item_texture(body[off:off + size]))
            if img is None:
                return None
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data = buf.getvalue()
            os.makedirs(sub_cache, exist_ok=True)
            with open(cache_path, "wb") as f:
                f.write(data)
            return data
        except Exception:
            return None


# ------------------------------------------------------------------ Auto-detection & Process helpers

def _install_freshness(game_dir: str) -> float:
    """Scores a PES 2013 installation by newest modification time of its emblem packs / kitserver / exe."""
    newest = 0.0
    ks = _kitserver_dir(game_dir)
    if ks:
        roots = _afs2fs_roots(ks)
        for img_name, entry_id in (("dt0f.img", 2739), ("dt04.img", 77)):
            p = _afs2fs_file(roots, img_name, entry_id)
            if p and os.path.isfile(p):
                # Huge bonus for having active afs2fs emblem overrides
                newest = max(newest, os.path.getmtime(p) + 1e9)
    for rel in (
        os.path.join("img", "dt0f.img"),
        os.path.join("img", "dt04.img"),
        "pes2013.exe",
    ):
        fp = os.path.join(game_dir, rel)
        if os.path.isfile(fp):
            newest = max(newest, os.path.getmtime(fp))
    return newest


def find_all_pes2013_installs() -> List[str]:
    """Discovers all PES 2013 installations across local drives, sorted newest/most active first."""
    found: Dict[str, float] = {}
    search_roots = [
        r"D:\\",
        r"C:\\",
        r"E:\\",
        r"C:\Program Files (x86)\KONAMI",
        r"C:\Program Files\KONAMI",
        r"D:\Games",
        r"C:\Games",
    ]
    for root in search_roots:
        if not os.path.isdir(root):
            continue
        try:
            for entry in os.scandir(root):
                if not entry.is_dir():
                    continue
                exe = os.path.join(entry.path, "pes2013.exe")
                if os.path.isfile(exe):
                    norm = os.path.normpath(entry.path)
                    if norm not in found:
                        found[norm] = _install_freshness(norm)
        except OSError:
            continue
    return [p for p, _ in sorted(found.items(), key=lambda kv: kv[1], reverse=True)]


def autodetect_paths() -> Dict[str, object]:
    docs = os.path.join(os.path.expanduser("~"), "Documents", "KONAMI")
    edit_candidates: List[str] = []
    if os.path.isdir(docs):
        try:
            for entry in os.scandir(docs):
                if entry.is_dir() and "2013" in entry.name:
                    ep = os.path.join(entry.path, "save", "EDIT.bin")
                    if os.path.isfile(ep):
                        edit_candidates.append(ep)
        except OSError:
            pass
    edit_candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    edit_path = edit_candidates[0] if edit_candidates else ""

    installs = find_all_pes2013_installs()
    game_dir = installs[0] if installs else ""
    return {
        "edit_path": edit_path,
        "edit_paths": edit_candidates,
        "game_dir": game_dir,
        "game_dirs": installs,
    }


def is_pes2013_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq pes2013.exe", "/NH"],
            creationflags=0x08000000,  # CREATE_NO_WINDOW
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return "pes2013.exe" in out.lower()
    except Exception:
        return False


def launch_pes2013(game_dir: str) -> Tuple[bool, str]:
    exe = os.path.join(game_dir or "", "pes2013.exe")
    if not os.path.isfile(exe):
        return False, f"No se encontró pes2013.exe en {game_dir}"
    if is_pes2013_running():
        return True, "PES 2013 ya está en ejecución."
    try:
        env = dict(os.environ)
        ks = _kitserver_dir(game_dir)
        if ks:
            # kserv.dll needs libpng13/zlib1, which ship inside kitserver\ where Windows does not look
            for name in ("libpng13.dll", "zlib1.dll"):
                src, dst = os.path.join(ks, name), os.path.join(game_dir, name)
                if os.path.isfile(src) and not os.path.isfile(dst):
                    try:
                        shutil.copy2(src, dst)
                    except OSError:
                        pass
            env["PATH"] = ks + os.pathsep + env.get("PATH", "")
        if os.name == "nt":
            ctypes.windll.kernel32.SetDllDirectoryW(None)  # do not leak PyInstaller's DLL folder to the game
        subprocess.Popen([exe], cwd=game_dir, env=env)
        return True, "PES 2013 iniciado correctamente."
    except Exception as e:
        return False, f"Error al iniciar PES 2013: {e}"


def restore_original_editbin(edit_path: str) -> Tuple[bool, str]:
    orig = edit_path + ".pes13manager-original"
    if not os.path.isfile(orig):
        return False, "No existe copia original (EDIT.bin.pes13manager-original) todavía."
    shutil.copy2(orig, edit_path)
    return True, "EDIT.bin restaurado a su estado original previo a Master League+."


# ------------------------------------------------------------------ OPTION.bin pre-selection & Kitserver mlplus.dll

OPTION_HOME_TEAM_OFF = 0x33E  # u16: pre-selected Home team ID in Exhibition
OPTION_AWAY_TEAM_OFF = 0x340  # u16: pre-selected Away team ID in Exhibition


def option_bin_path_for(edit_path: str) -> str:
    if not edit_path:
        return ""
    return os.path.join(os.path.dirname(edit_path), "OPTION.bin")


def patch_option_bin_teams(edit_path: str, home_team_id: int, away_team_id: int) -> bool:
    """Writes pre-selected Exhibition Home & Away team IDs into OPTION.bin (with valid PES 2013 checksums)."""
    opt_path = option_bin_path_for(edit_path)
    if not opt_path or not os.path.isfile(opt_path):
        return False
    with open(opt_path, "rb") as f:
        raw = f.read()
    if len(raw) < OPTION_AWAY_TEAM_OFF + 2 or raw[:4] != MAGIC:
        return False
    plain = decrypt(raw)
    struct.pack_into("<HH", plain, OPTION_HOME_TEAM_OFF, int(home_team_id) & 0xFFFF, int(away_team_id) & 0xFFFF)
    with open(opt_path, "wb") as f:
        f.write(encrypt(plain))
    return True


def bundled_mlplus_dll_path() -> str:
    import sys
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", "mlplus.dll")


def kitserver_mlplus_status(game_dir: str) -> Dict[str, Any]:
    ks = _kitserver_dir(game_dir)
    if not ks:
        return {"has_kitserver": False, "kitserver_dir": "", "dll_installed": False, "config_enabled": False, "dll_outdated": False}
    dll_path = os.path.join(ks, "mlplus.dll")
    cfg_path = os.path.join(ks, "config.txt")
    cfg_enabled = False
    try:
        txt = open(cfg_path, "rb").read().decode("utf-8-sig", "replace")
        for ln in txt.splitlines():
            s = ln.strip().lower()
            if s.startswith("dll") and "mlplus" in s and not s.startswith("#"):
                cfg_enabled = True
                break
    except OSError:
        pass
    dll_installed = os.path.isfile(dll_path)
    dll_outdated = False
    if dll_installed:
        src = bundled_mlplus_dll_path()
        if os.path.isfile(src):
            try:
                dll_outdated = (
                    hashlib.sha256(open(dll_path, "rb").read()).hexdigest()
                    != hashlib.sha256(open(src, "rb").read()).hexdigest()
                )
            except OSError:
                dll_outdated = False
    return {
        "has_kitserver": True,
        "kitserver_dir": ks,
        "dll_installed": dll_installed,
        "config_enabled": cfg_enabled,
        "dll_outdated": dll_outdated,
    }


def install_kitserver_mlplus(game_dir: str) -> Tuple[bool, str]:
    ks = _kitserver_dir(game_dir)
    if not ks:
        return False, "No se encontró carpeta Kitserver (config.txt) en la instalación."
    src = bundled_mlplus_dll_path()
    if not os.path.isfile(src):
        return False, f"No se encontró el módulo mlplus.dll empaquetado ({src})."
    dest = os.path.join(ks, "mlplus.dll")
    shutil.copy2(src, dest)

    cfg_path = os.path.join(ks, "config.txt")
    bak_path = cfg_path + ".mlplus-orig"
    if not os.path.isfile(bak_path):
        shutil.copy2(cfg_path, bak_path)

    txt = open(cfg_path, "rb").read().decode("utf-8-sig", "replace")
    lines = txt.splitlines()
    already = any(ln.strip().lower().startswith("dll") and "mlplus" in ln.lower() and not ln.strip().startswith("#") for ln in lines)
    if not already:
        out_lines = []
        inserted = False
        in_kload = False
        for ln in lines:
            s = ln.strip().lower()
            if s.startswith("["):
                if in_kload and not inserted:
                    out_lines.append("dll = mlplus")
                    inserted = True
                in_kload = (s == "[kload]")
            out_lines.append(ln)
        if not inserted:
            if not in_kload:
                out_lines.append("")
                out_lines.append("[kload]")
            out_lines.append("dll = mlplus")
        with open(cfg_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(out_lines) + "\n")
    return True, f"Módulo nativo mlplus.dll instalado y activado en {ks}."


def uninstall_kitserver_mlplus(game_dir: str) -> Tuple[bool, str]:
    ks = _kitserver_dir(game_dir)
    if not ks:
        return False, "No se encontró carpeta Kitserver."
    for fn in ("mlplus.dll", "mlplus_match.txt"):
        fp = os.path.join(ks, fn)
        if os.path.isfile(fp):
            try:
                os.remove(fp)
            except OSError:
                pass
    cfg_path = os.path.join(ks, "config.txt")
    if os.path.isfile(cfg_path):
        txt = open(cfg_path, "rb").read().decode("utf-8-sig", "replace")
        kept = [ln for ln in txt.splitlines() if not (ln.strip().lower().startswith("dll") and "mlplus" in ln.lower())]
        with open(cfg_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(kept) + "\n")
    return True, "Módulo mlplus.dll desinstalado limpiamente de Kitserver."


def write_kitserver_match_trigger(game_dir: str, home_id: int, away_id: int, user_side: str = "home", pad_nav: bool = False, pad_cross: int = 1, pad_circle: int = 0) -> Optional[str]:
    ks = _kitserver_dir(game_dir)
    if not ks:
        return None
    trig = os.path.join(ks, "mlplus_match.txt")
    with open(trig, "w", encoding="utf-8") as f:
        f.write(
            f"# Master League+ Direct Match (se consume automáticamente al arrancar PES 2013)\n"
            f"home={int(home_id)}\n"
            f"away={int(away_id)}\n"
            f"user_side={user_side}\n"
            f"pad_nav={1 if pad_nav else 0}\n"
            f"pad_cross={int(pad_cross)}\n"
            f"pad_circle={int(pad_circle)}\n"
        )
    return trig


def clear_kitserver_match_trigger(game_dir: str) -> None:
    ks = _kitserver_dir(game_dir)
    if not ks:
        return
    trig = os.path.join(ks, "mlplus_match.txt")
    if os.path.isfile(trig):
        try:
            os.remove(trig)
        except OSError:
            pass
