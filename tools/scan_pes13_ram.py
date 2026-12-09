"""Live RAM diagnostic helper to map pes2013.exe v1.04 match/score/team addresses.

Usage (while pes2013.exe is running):
  python tools/scan_pes13_ram.py teams <home_id> <away_id>
  python tools/scan_pes13_ram.py score <home_goals> <away_goals>
  python tools/scan_pes13_ram.py dump <hex_addr> [length]
"""

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pes13manager.membridge import Pes13Memory, find_pes2013_pid


def main() -> None:
    pid = find_pes2013_pid()
    if not pid:
        print("pes2013.exe no está en ejecución.")
        sys.exit(1)
    print(f"Conectado a pes2013.exe (PID {pid})")

    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    with Pes13Memory(pid, writable=False) as mem:
        if cmd == "teams" and len(sys.argv) >= 4:
            h = int(sys.argv[2])
            a = int(sys.argv[3])
            for label, pat in [
                ("u16_adj", struct.pack("<HH", h, a)),
                ("u32_adj", struct.pack("<II", h, a)),
            ]:
                hits = mem.scan_pattern(pat, min_addr=0x00400000, max_addr=0x40000000, limit=30)
                print(f"{label} ({h}, {a}): {len(hits)} hits -> {[hex(x) for x in hits[:15]]}")
        elif cmd == "score" and len(sys.argv) >= 4:
            hg = int(sys.argv[2])
            ag = int(sys.argv[3])
            for label, pat in [
                ("u32_adj", struct.pack("<II", hg, ag)),
                ("u16_adj", struct.pack("<HH", hg, ag)),
            ]:
                hits = mem.scan_pattern(pat, min_addr=0x01000000, max_addr=0x03000000, limit=40)
                print(f"{label} ({hg}, {ag}) in static .data: {len(hits)} hits -> {[hex(x) for x in hits[:20]]}")
        elif cmd == "dump" and len(sys.argv) >= 3:
            addr = int(sys.argv[2], 16)
            size = int(sys.argv[3]) if len(sys.argv) >= 4 else 128
            data = mem.read_bytes(addr, size) or b""
            for off in range(0, len(data), 16):
                chunk = data[off:off + 16]
                hx = " ".join(f"{b:02x}" for b in chunk)
                asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
                print(f"{addr + off:08x}: {hx:<47}  {asc}")
        else:
            regs = list(mem.iter_readable_regions(0x00400000, 0x05000000))
            print(f"Regiones legibles en 0x00400000..0x05000000: {len(regs)}")
            for b, s in regs[:20]:
                print(f"  {b:08x} - {b + s:08x} ({s // 1024} KB)")


if __name__ == "__main__":
    main()
