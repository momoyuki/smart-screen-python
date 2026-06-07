"""
hid_live.py — Send live system metrics to the 3.5" llTechCo display.
Protocol: USB HID, VID=0x0483, PID=0x0065, 64-byte reports (no report ID).

Usage: python hid_live.py [--brightness 0-100]
"""
import hid
import time
import psutil
import struct
import subprocess
import sys
import argparse

VID = 0x0483
PID = 0x0065
INTERVAL = 1.0  # seconds between updates


# ── Packet builders ────────────────────────────────────────────────────────────

def build_time_packet(brightness: int) -> bytes:
    now = time.localtime()
    pkt = bytearray(64)
    pkt[0] = 0x03
    pkt[1] = 0x01
    pkt[2] = 0x15
    pkt[3] = 0x1a
    pkt[4] = now.tm_mon
    pkt[5] = now.tm_mday
    pkt[6] = 0x09
    pkt[7] = 0x0a
    pkt[8] = now.tm_sec
    pkt[9] = now.tm_min
    pkt[10] = brightness & 0xFF
    return bytes(pkt)


def build_metrics_packet(
    cpu_pct: int, cpu_mhz: int, disk_mbps: int,
    gpu_pct: int, gpu_mhz: int, cpu_threads: int,
    ram_used_mb: int, ram_total_mb: int, temp_c: int,
) -> bytes:
    pkt = bytearray(64)
    pkt[0] = 0x02
    pkt[1] = 0x14   # 20 tagged fields follow
    pkt[2] = 0x01
    pkt[3] = 0x00
    # Header metrics (untagged)
    pkt[4] = min(cpu_pct, 255)
    pkt[5] = 0x02
    cpu_mhz = min(cpu_mhz, 0xFFFF)
    pkt[6] = (cpu_mhz >> 8) & 0xFF    # CPU MHz big-endian
    pkt[7] = cpu_mhz & 0xFF
    pkt[8] = 0x03
    pkt[9] = 0x00
    pkt[10] = min(disk_mbps, 255)
    pkt[11] = 0x04
    pkt[12] = 0x00
    pkt[13] = 0x00
    # Tagged fields: (field_id, value_hi, value_lo) at byte 14, then every 3 bytes
    tagged = [
        (0x05, gpu_pct),        # GPU usage %
        (0x06, gpu_mhz),        # GPU clock MHz
        (0x07, cpu_threads),    # logical CPU count
        (0x08, 0),              # unknown
        (0x09, 0),              # unknown
        (0x0a, ram_used_mb),    # RAM used MB
        (0x0b, ram_total_mb),   # RAM total MB
        (0x0c, 48),             # constant
        (0x0d, 37),             # constant
        (0x0e, 951),            # constant (GPU VRAM clock?)
        (0x0f, 851),            # constant
        (0x10, 100),            # constant (battery %?)
        (0x11, temp_c),         # temperature °C
        (0x12, 0),
        (0x13, 0),
        (0x14, 66),             # constant
    ]
    for i, (fid, val) in enumerate(tagged):
        pos = 14 + i * 3
        val = max(0, min(val, 0xFFFF))
        pkt[pos] = fid
        pkt[pos + 1] = (val >> 8) & 0xFF
        pkt[pos + 2] = val & 0xFF
    return bytes(pkt)


def build_compact_packet(
    cpu_pct: int, cpu_mhz: int, disk_mbps: int,
    gpu_pct: int, gpu_mhz: int, cpu_threads: int,
    ram_used_mb: int, temp_c: int,
    net_upload_kbps: int, net_download_kbps: int,
) -> bytes:
    pkt = bytearray(64)
    pkt[0] = 0x00
    pkt[1] = 0x0c  # 12 fields
    fields = [
        (0x05, cpu_pct),
        (0x06, cpu_mhz),           # CPU MHz
        (0x07, disk_mbps),
        (0x08, gpu_pct),           # GPU%
        (0x09, gpu_mhz),
        (0x0a, cpu_threads),
        (0x0b, ram_used_mb),
        (0x0c, 48),
        (0x0d, net_upload_kbps),   # upload KB/s
        (0x0e, net_download_kbps), # download KB/s
        (0x0f, temp_c),
        (0x10, 951),
    ]
    for i, (fid, val) in enumerate(fields):
        off = 2 + i * 3
        val = max(0, min(val, 0xFFFF))
        pkt[off] = fid
        pkt[off + 1] = (val >> 8) & 0xFF
        pkt[off + 2] = val & 0xFF
    return bytes(pkt)


# ── Metric collection ──────────────────────────────────────────────────────────

class MetricsCollector:
    def __init__(self):
        self._cpu_threads = psutil.cpu_count(logical=True) or 1
        self._ram_total_mb = psutil.virtual_memory().total // (1024 * 1024)
        # Prime counters
        psutil.cpu_percent(interval=None)
        self._prev_net = psutil.net_io_counters()
        self._prev_disk = psutil.disk_io_counters()
        self._prev_time = time.monotonic()

    def collect(self) -> dict:
        now = time.monotonic()
        elapsed = max(now - self._prev_time, 0.001)

        cpu_pct = int(psutil.cpu_percent(interval=None))

        freq = psutil.cpu_freq()
        cpu_mhz = int(freq.current) if freq else 0

        mem = psutil.virtual_memory()
        ram_used_mb = mem.used // (1024 * 1024)

        net = psutil.net_io_counters()
        upload_kbps = int((net.bytes_sent - self._prev_net.bytes_sent) / elapsed / 1024)
        download_kbps = int((net.bytes_recv - self._prev_net.bytes_recv) / elapsed / 1024)
        self._prev_net = net

        disk = psutil.disk_io_counters()
        if disk and self._prev_disk:
            disk_bytes = (disk.read_bytes + disk.write_bytes) - (
                self._prev_disk.read_bytes + self._prev_disk.write_bytes
            )
            disk_mbps = int(disk_bytes / elapsed / (1024 * 1024))
        else:
            disk_mbps = 0
        self._prev_disk = disk

        # Temperature: try psutil first, fall back to 0
        temp_c = 0
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                all_temps = [t.current for readings in temps.values() for t in readings]
                temp_c = int(max(all_temps)) if all_temps else 0
        except Exception:
            pass

        self._prev_time = now
        return {
            "cpu_pct": cpu_pct,
            "cpu_mhz": cpu_mhz,
            "cpu_threads": self._cpu_threads,
            "ram_used_mb": ram_used_mb,
            "ram_total_mb": self._ram_total_mb,
            "net_upload_kbps": min(upload_kbps, 0xFFFF),
            "net_download_kbps": min(download_kbps, 0xFFFF),
            "disk_mbps": min(disk_mbps, 255),
            "gpu_pct": 0,    # AMD GPU: placeholder, add wmi support if needed
            "gpu_mhz": 800,  # placeholder
            "temp_c": temp_c,
        }


# ── Main loop ──────────────────────────────────────────────────────────────────

def open_device() -> hid.device:
    devs = hid.enumerate(VID, PID)
    if not devs:
        raise RuntimeError("Display not found (VID=%04X PID=%04X). Plugged in?" % (VID, PID))
    d = hid.device()
    d.open(VID, PID)
    d.set_nonblocking(1)
    return d


def send(dev: hid.device, pkt: bytes):
    dev.write(b"\x00" + pkt)  # \x00 = no HID report ID prefix


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--brightness", type=int, default=47)
    args = parser.parse_args()

    # Kill SmartMonitorV4 if running
    subprocess.run(["taskkill", "/F", "/IM", "3.5 Inch SmartMonitor.exe"],
                   capture_output=True)

    print("Opening display...")
    dev = open_device()
    print("Connected. Sending live metrics (Ctrl+C to stop).\n")

    collector = MetricsCollector()
    tick = 0

    try:
        while True:
            t_start = time.monotonic()
            m = collector.collect()

            send(dev, build_time_packet(args.brightness))
            send(dev, build_metrics_packet(
                cpu_pct=m["cpu_pct"],
                cpu_mhz=m["cpu_mhz"],
                disk_mbps=m["disk_mbps"],
                gpu_pct=m["gpu_pct"],
                gpu_mhz=m["gpu_mhz"],
                cpu_threads=m["cpu_threads"],
                ram_used_mb=m["ram_used_mb"],
                ram_total_mb=m["ram_total_mb"],
                temp_c=m["temp_c"],
            ))
            # Send compact packet every 3 ticks (matches original app cadence)
            if tick % 3 == 0:
                send(dev, build_compact_packet(
                    cpu_pct=m["cpu_pct"],
                    cpu_mhz=m["cpu_mhz"],
                    disk_mbps=m["disk_mbps"],
                    gpu_pct=m["gpu_pct"],
                    gpu_mhz=m["gpu_mhz"],
                    cpu_threads=m["cpu_threads"],
                    ram_used_mb=m["ram_used_mb"],
                    temp_c=m["temp_c"],
                    net_upload_kbps=m["net_upload_kbps"],
                    net_download_kbps=m["net_download_kbps"],
                ))

            print("CPU=%d%% %dMHz RAM=%dMB UP=%d DN=%d KB/s DISK=%dMB/s TEMP=%dC" % (
                m["cpu_pct"], m["cpu_mhz"], m["ram_used_mb"],
                m["net_upload_kbps"], m["net_download_kbps"],
                m["disk_mbps"], m["temp_c"],
            ), end="\r")

            tick += 1
            elapsed = time.monotonic() - t_start
            time.sleep(max(0, INTERVAL - elapsed))

    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        dev.close()


if __name__ == "__main__":
    main()
