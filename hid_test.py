"""
hid_test.py — Diagnostic script: verify HID write reaches the display.
Kill SmartMonitorV4 completely before running.

Device: llTechCo.,Ltd (llhmi.com), VID=0x0483, PID=0x0065
"""
import hid
import time
import subprocess
import sys

VID = 0x0483
PID = 0x0065

# Exact packets captured from SmartMonitorV4 (known-good)
PKT_METRICS = bytes.fromhex(
    "0214010035020f2b030009040000050029060320070010080a790900000a3d570b3fe7"
    "0c00300d00250e03b70f03531000641100591200001300001400420000"
)
PKT_COMPACT = bytes.fromhex(
    "000c050035060f2b07000f08002b0903200a00100b3d5b0c00300d00000e00000f0059"
    "1003b70000000000000000000000000000000000000000000000000000"
)


def kill_smartmonitor():
    import os
    system_root = os.environ.get("SystemRoot", "C:\\Windows")
    taskkill_path = os.path.join(system_root, "System32", "taskkill.exe")
    result = subprocess.run(
        [taskkill_path, "/F", "/IM", "3.5 Inch SmartMonitor.exe"],
        capture_output=True, text=True
    )
    if "SUCCESS" in result.stdout:
        print("Killed SmartMonitorV4.")
        time.sleep(1)
    else:
        print("SmartMonitorV4 not running (OK).")


def build_time_packet(brightness=47):
    now = time.localtime()
    pkt = bytearray(64)
    pkt[0]  = 0x03; pkt[1] = 0x01
    pkt[2]  = 0x15
    pkt[3]  = now.tm_year - 2000
    pkt[4]  = now.tm_mon
    pkt[5]  = now.tm_mday
    pkt[6]  = now.tm_hour
    pkt[7]  = now.tm_min
    pkt[8]  = now.tm_sec
    pkt[9]  = 0
    pkt[10] = brightness & 0xFF
    return bytes(pkt)


def send(dev, pkt, label):
    assert len(pkt) == 64
    # Device has no HID report IDs — prepend 0x00 so hidapi sends all 64 bytes
    n = dev.write(b"\x00" + pkt)
    print("  write(%s): sent %d bytes" % (label, n))


def build_metrics_sweep(cpu_pct, cpu_mhz, ram_used_mb=15000, temp_c=50) -> bytes:
    """Build type-0x02 packet with specific values for visual verification."""
    pkt = bytearray(64)
    pkt[0] = 0x02; pkt[1] = 0x14; pkt[2] = 0x01; pkt[3] = 0x00
    pkt[4] = min(cpu_pct, 255)
    pkt[5] = 0x02
    pkt[6] = (cpu_mhz >> 8) & 0xFF
    pkt[7] = cpu_mhz & 0xFF
    pkt[8] = 0x03; pkt[9] = 0x00; pkt[10] = 0x00
    pkt[11] = 0x04; pkt[12] = 0x00; pkt[13] = 0x00
    tagged = [
        (0x05, 0), (0x06, 800), (0x07, 16), (0x08, 0), (0x09, 0),
        (0x0a, ram_used_mb), (0x0b, 16383), (0x0c, 48), (0x0d, 37),
        (0x0e, 951), (0x0f, 851), (0x10, 100), (0x11, temp_c),
        (0x12, 0), (0x13, 0), (0x14, 66),
    ]
    for i, (fid, val) in enumerate(tagged):
        pos = 14 + i * 3
        val = max(0, min(val, 0xFFFF))
        pkt[pos] = fid; pkt[pos+1] = (val >> 8) & 0xFF; pkt[pos+2] = val & 0xFF
    return bytes(pkt)


def sweep_test(d):
    """Send alternating extreme values so you can visually confirm display updates."""
    steps = [
        ("CPU=1%  MHz=800  RAM=1000MB  TEMP=20C",  1,  800, 1000, 20),
        ("CPU=99% MHz=4800 RAM=15000MB TEMP=90C", 99, 4800, 15000, 90),
        ("CPU=1%  MHz=800  RAM=1000MB  TEMP=20C",  1,  800, 1000, 20),
        ("CPU=99% MHz=4800 RAM=15000MB TEMP=90C", 99, 4800, 15000, 90),
        ("CPU=50% MHz=2400 RAM=8000MB  TEMP=55C", 50, 2400, 8000, 55),
    ]
    print("\n=== SWEEP TEST — watch display values change ===")
    for label, cpu_pct, cpu_mhz, ram_mb, temp_c in steps:
        print("  -> %s" % label)
        for _ in range(3):
            send(d, build_time_packet(), "time")
            send(d, build_metrics_sweep(cpu_pct, cpu_mhz, ram_mb, temp_c), "sweep")
            time.sleep(1.0)
    print("=== SWEEP DONE ===\n")


def main():
    kill_smartmonitor()

    print("Enumerating...")
    devs = hid.enumerate(VID, PID)
    if not devs:
        print("ERROR: device not found.")
        sys.exit(1)
    print("Found: %s" % devs[0]['product_string'].strip())

    d = hid.device()
    d.open(VID, PID)
    d.set_nonblocking(1)
    print("Opened OK.\n")

    incoming = d.read(64)
    print("Device read: %s" % (incoming if incoming else "(nothing)"))

    # Run sweep test first to confirm display responds to value changes
    try:
        sweep_test(d)
    except KeyboardInterrupt:
        print("\nStopped.")
        d.close()
        return

    print("Sending 10 iterations of captured packets. Watch the display:")
    try:
        for i in range(10):
            send(d, build_time_packet(), "time")
            time.sleep(0.05)
            send(d, PKT_METRICS, "metrics")
            time.sleep(0.05)
            send(d, PKT_COMPACT, "compact")
            print("  iter %d/10" % (i + 1))
            time.sleep(0.9)
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        d.close()
        print("Done.")


if __name__ == "__main__":
    main()
