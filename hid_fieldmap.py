"""
hid_fieldmap.py — Systematic field ID mapper for the 3.5" llTechCo display.

Sets ONE field at a time to a distinctive value (9999) while all others = 0,
then waits for you to note which display slot changed.

Run:
    python hid_fieldmap.py
    python hid_fieldmap.py --start 0x08   # resume from specific field ID
    python hid_fieldmap.py --header        # sweep header bytes (fields 0x01-0x04)
"""
import hid
import time
import subprocess
import sys
import argparse

VID = 0x0483
PID = 0x0065
HOLD_SECS = 4    # seconds to hold each field value on screen
MARKER = 9999    # distinctive value to look for on display
ZERO = 0


def kill_smartmonitor():
    import os
    system_root = os.environ.get("SystemRoot", "C:\\Windows")
    taskkill_path = os.path.join(system_root, "System32", "taskkill.exe")
    subprocess.run([taskkill_path, "/F", "/IM", "3.5 Inch SmartMonitor.exe"],
                   capture_output=True)


def open_device() -> hid.device:
    devs = hid.enumerate(VID, PID)
    if not devs:
        raise RuntimeError("Display not found.")
    d = hid.device()
    d.open(VID, PID)
    d.set_nonblocking(1)
    return d


def send(dev, pkt):
    assert len(pkt) == 64
    dev.write(b"\x00" + pkt)


def build_time_pkt() -> bytes:
    now = time.localtime()
    pkt = bytearray(64)
    pkt[0]  = 0x03; pkt[1] = 0x01
    pkt[2]  = 0x15
    pkt[3]  = now.tm_year - 2000
    pkt[4]  = now.tm_mon;  pkt[5] = now.tm_mday
    pkt[6]  = now.tm_hour; pkt[7] = now.tm_min
    pkt[8]  = now.tm_sec;  pkt[9] = 0
    pkt[10] = 47
    return bytes(pkt)


def build_metrics_pkt(hot_field: int, value: int) -> bytes:
    """Type 0x02 packet. hot_field is tagged field ID 0x05-0x14; its value = `value`. All others = 0."""
    pkt = bytearray(64)
    pkt[0] = 0x02; pkt[1] = 0x14; pkt[2] = 0x01; pkt[3] = 0x00
    # Header fields (fixed zero except the known ones)
    pkt[4] = 0    # cpu_usage (field ~0x02)
    pkt[5] = 0x02
    pkt[6] = 0; pkt[7] = 0     # cpu_mhz
    pkt[8] = 0x03; pkt[9] = 0x00; pkt[10] = 0  # disk
    pkt[11] = 0x04; pkt[12] = 0x00; pkt[13] = 0x00
    # Tagged fields 0x05-0x14
    for i, fid in enumerate(range(0x05, 0x15)):
        pos = 14 + i * 3
        val = value if fid == hot_field else ZERO
        val = max(0, min(val, 0xFFFF))
        pkt[pos] = fid
        pkt[pos + 1] = (val >> 8) & 0xFF
        pkt[pos + 2] = val & 0xFF
    return bytes(pkt)


def build_compact_pkt(hot_field: int, value: int) -> bytes:
    """Type 0x00 compact packet. hot_field is 0x05-0x10."""
    pkt = bytearray(64)
    pkt[0] = 0x00; pkt[1] = 0x0c
    for i, fid in enumerate(range(0x05, 0x11)):
        off = 2 + i * 3
        val = value if fid == hot_field else ZERO
        val = max(0, min(val, 0xFFFF))
        pkt[off] = fid
        pkt[off + 1] = (val >> 8) & 0xFF
        pkt[off + 2] = val & 0xFF
    return bytes(pkt)


def build_header_pkt(field_slot: str, value: int) -> bytes:
    """Sweep header fields: 'cpu' = byte4, 'mhz' = bytes6-7, 'disk' = byte10, 'unk' = bytes12-13."""
    pkt = bytearray(64)
    pkt[0] = 0x02; pkt[1] = 0x14; pkt[2] = 0x01; pkt[3] = 0x00
    v16 = max(0, min(value, 0xFFFF))
    v8  = max(0, min(value, 0xFF))   # single-byte fields cap at 255
    pkt[4]  = v8 if field_slot == "cpu" else 0
    pkt[5] = 0x02
    mhz = v16 if field_slot == "mhz" else 0
    pkt[6] = (mhz >> 8) & 0xFF; pkt[7] = mhz & 0xFF
    pkt[8] = 0x03; pkt[9] = 0x00
    pkt[10] = v8 if field_slot == "disk" else 0
    pkt[11] = 0x04
    unk = v16 if field_slot == "unk" else 0
    pkt[12] = (unk >> 8) & 0xFF; pkt[13] = unk & 0xFF
    # Zero all tagged fields
    for i, fid in enumerate(range(0x05, 0x15)):
        pos = 14 + i * 3
        pkt[pos] = fid; pkt[pos+1] = 0; pkt[pos+2] = 0
    return bytes(pkt)


def hold_field(dev, metrics_pkt, compact_pkt, label, secs):
    print("  [%s]  — watch display for value %d  (%ds)" % (label, MARKER, secs))
    deadline = time.monotonic() + secs
    while time.monotonic() < deadline:
        send(dev, build_time_pkt())
        send(dev, metrics_pkt)
        send(dev, compact_pkt)
        time.sleep(0.5)
    # Blank all fields between steps so the change is obvious
    blank_m = build_metrics_pkt(0xFF, 0)   # 0xFF = no match → all zero
    blank_c = build_compact_pkt(0xFF, 0)
    for _ in range(3):
        send(dev, build_time_pkt())
        send(dev, blank_m)
        send(dev, blank_c)
        time.sleep(0.3)


def sweep_tagged(dev, start_fid=0x05):
    field_names_guess = {
        0x05: "gpu usage?",
        0x06: "gpu memory clock?",
        0x07: "gpu memory usage?",
        0x08: "gpu temperature?",
        0x09: "disk temperature?",
        0x0a: "disk total?",
        0x0b: "disk used?",
        0x0c: "disk available?",
        0x0d: "disk usage%?",
        0x0e: "cpu clock?",
        0x0f: "ram used?",
        0x10: "ram available?",
        0x11: "ram usage%?",
        0x12: "network upload?",
        0x13: "network download?",
        0x14: "sound volume?",
    }
    print("\n=== TAGGED FIELD SWEEP (0x02 + 0x00 packets) ===")
    print("Each step: field = %d, all others = 0. Note which display slot lights up.\n" % MARKER)
    for fid in range(start_fid, 0x15):
        guess = field_names_guess.get(fid, "?")
        label = "field 0x%02X (%s)" % (fid, guess)
        m = build_metrics_pkt(fid, MARKER)
        c = build_compact_pkt(fid, MARKER)
        hold_field(dev, m, c, label, HOLD_SECS)
        ans = input("  What changed on display? (Enter to skip): ").strip()
        if ans:
            print("  >> Logged: 0x%02X = %s" % (fid, ans))
        print()


def sweep_header(dev):
    # (slot, description, actual_marker_shown)
    slots = [
        ("cpu",  "byte[4] uint8 — look for 255",  255),
        ("mhz",  "bytes[6-7] uint16 — look for 9999", MARKER),
        ("disk", "byte[10] uint8 — look for 255", 255),
        ("unk",  "bytes[12-13] uint16 — look for 9999", MARKER),
    ]
    print("\n=== HEADER FIELD SWEEP (0x02 packet header bytes) ===")
    print("Each step sets one header region to its max marker, all tagged fields = 0.\n")
    for slot, desc, shown in slots:
        label = "header[%s] (%s)" % (slot, desc)
        m = build_header_pkt(slot, MARKER)
        c = build_compact_pkt(0xFF, 0)
        hold_field(dev, m, c, label, HOLD_SECS)
        ans = input("  What changed on display? (Enter to skip): ").strip()
        if ans:
            print("  >> Logged: header[%s] = %s" % (slot, ans))
        print()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="0x05",
                        help="Start field ID in hex, e.g. 0x08 (default: 0x05)")
    parser.add_argument("--header", action="store_true",
                        help="Sweep header bytes instead of tagged fields")
    args = parser.parse_args()

    start_fid = int(args.start, 16)

    kill_smartmonitor()
    print("Opening display...")
    dev = open_device()
    print("Connected.\n")

    try:
        if args.header:
            sweep_header(dev)
        else:
            sweep_tagged(dev, start_fid)
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        dev.close()
        print("Done.")


if __name__ == "__main__":
    main()
