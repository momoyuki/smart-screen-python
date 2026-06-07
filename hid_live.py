"""
hid_live.py — Send live system metrics to the 3.5" llTechCo display.
Protocol: USB HID, VID=0x0483, PID=0x0065, 64-byte reports (no report ID).

Confirmed field mapping (hid_fieldmap.py sweep 2026-06-07):
  Packet 0x02 header:
    byte[4]      CPU Temperature °C  (uint8)
    bytes[6-7]   CPU Clock MHz       (uint16 BE)
    byte[10]     CPU Usage %         (uint8)
    bytes[12-13] CPU Fan RPM         (uint16 BE)
  Tagged fields (byte 14+, triplet: field_id | val_hi | val_lo):
    0x05  GPU Temperature °C
    0x06  GPU Clock MHz
    0x07  GPU Usage %
    0x08  GPU Memory Clock MHz
    0x09  GPU Memory Usage MB
    0x0a  RAM Used MB
    0x0c  RAM Usage %
    0x0e  Disk Total GB
    0x11  Disk Usage %
    0x12  Network Upload KB/s
    0x13  Network Download KB/s
    0x14  Sound Volume %
    (0x0b, 0x0d, 0x0f, 0x10 exist in protocol but not rendered in tested themes)

Usage: python hid_live.py [--brightness 0-100]
"""
import hid
import json
import os
import sys
import time
import psutil
import subprocess
import argparse
import threading
import wmi
import pynvml
import pythoncom

VID = 0x0483
PID = 0x0065

# ── Config ─────────────────────────────────────────────────────────────────────

_CONFIG_DEFAULTS = {
    "brightness": 47,
    "interval":   1.0,
    "disk_path":  "C:\\",
    "gpu_index":  0,
}

def _config_path() -> str:
    base = (os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "config.json")

def load_config() -> dict:
    path = _config_path()
    if not os.path.exists(path):
        with open(path, "w") as f:
            json.dump(_CONFIG_DEFAULTS, f, indent=2)
        return dict(_CONFIG_DEFAULTS)
    try:
        with open(path) as f:
            data = json.load(f)
        return {**_CONFIG_DEFAULTS, **data}
    except Exception:
        return dict(_CONFIG_DEFAULTS)


# ── Packet builders ────────────────────────────────────────────────────────────

def build_time_packet(brightness: int) -> bytes:
    now = time.localtime()
    pkt = bytearray(64)
    pkt[0]  = 0x03; pkt[1] = 0x01
    pkt[2]  = 0x15                   # fixed byte from capture (purpose unknown)
    pkt[3]  = now.tm_year - 2000
    pkt[4]  = now.tm_mon
    pkt[5]  = now.tm_mday
    pkt[6]  = now.tm_hour
    pkt[7]  = now.tm_min
    pkt[8]  = now.tm_sec
    pkt[9]  = 0
    pkt[10] = brightness & 0xFF
    return bytes(pkt)


def build_metrics_packet(
    cpu_temp_c: int, cpu_mhz: int, cpu_pct: int, cpu_fan_rpm: int,
    gpu_temp_c: int, gpu_mhz: int, gpu_pct: int,
    gpu_mem_clock_mhz: int, gpu_mem_usage_mb: int,
    ram_used_mb: int, ram_usage_pct: int,
    disk_total_gb: int, disk_usage_pct: int,
    net_upload_kbps: int, net_download_kbps: int,
    sound_volume_pct: int,
) -> bytes:
    pkt = bytearray(64)
    pkt[0] = 0x02; pkt[1] = 0x14; pkt[2] = 0x01; pkt[3] = 0x00

    pkt[4]  = min(cpu_temp_c, 255)
    pkt[5]  = 0x02
    mhz = min(cpu_mhz, 0xFFFF)
    pkt[6]  = (mhz >> 8) & 0xFF
    pkt[7]  = mhz & 0xFF
    pkt[8]  = 0x03; pkt[9] = 0x00
    pkt[10] = min(cpu_pct, 255)
    pkt[11] = 0x04
    fan = min(cpu_fan_rpm, 0xFFFF)
    pkt[12] = (fan >> 8) & 0xFF
    pkt[13] = fan & 0xFF

    tagged = [
        (0x05, gpu_temp_c),
        (0x06, gpu_mhz),
        (0x07, gpu_pct),
        (0x08, gpu_mem_clock_mhz),
        (0x09, gpu_mem_usage_mb),
        (0x0a, ram_used_mb),
        (0x0b, 0),
        (0x0c, ram_usage_pct),
        (0x0d, 0),
        (0x0e, disk_total_gb),
        (0x0f, 0),
        (0x10, 0),
        (0x11, disk_usage_pct),
        (0x12, net_upload_kbps),
        (0x13, net_download_kbps),
        (0x14, sound_volume_pct),
    ]
    for i, (fid, val) in enumerate(tagged):
        pos = 14 + i * 3
        val = max(0, min(val, 0xFFFF))
        pkt[pos] = fid
        pkt[pos + 1] = (val >> 8) & 0xFF
        pkt[pos + 2] = val & 0xFF
    return bytes(pkt)


# ── Metric collection ──────────────────────────────────────────────────────────

def _make_volume_reader():
    try:
        from pycaw.pycaw import AudioUtilities
        _endpoint = AudioUtilities.GetSpeakers().EndpointVolume
        def _read():
            try:
                return int(_endpoint.GetMasterVolumeLevelScalar() * 100)
            except Exception:
                return 0
        return _read
    except Exception:
        return lambda: 0

_volume_reader = _make_volume_reader()


def _init_gpu(index: int = 0):
    try:
        pynvml.nvmlInit()
        return pynvml.nvmlDeviceGetHandleByIndex(index)
    except Exception:
        return None


def _read_cpu_temp_wmi(wmi_conn) -> int:
    try:
        zones = wmi_conn.query(
            "SELECT Temperature FROM Win32_PerfFormattedData_Counters_ThermalZoneInformation"
        )
        temps = [int(z.Temperature) - 273 for z in zones if int(z.Temperature) > 273]
        return max(temps) if temps else 0
    except Exception:
        return 0


class MetricsCollector:
    def __init__(self, disk_path: str = "C:\\", gpu_index: int = 0):
        self._disk_path = disk_path
        psutil.cpu_percent(interval=None)
        self._prev_net = psutil.net_io_counters()
        self._prev_time = time.monotonic()
        self._wmi = wmi.WMI()
        self._gpu = _init_gpu(gpu_index)
        try:
            disks = self._wmi.Win32_DiskDrive()
            self._disk_total_gb = max(int(d.Size) // (1024**3) for d in disks if d.Size)
        except Exception:
            self._disk_total_gb = int(psutil.disk_usage(self._disk_path).total // (1024**3))

    def _gpu_metrics(self) -> dict:
        if self._gpu is None:
            return {"gpu_temp_c": 0, "gpu_mhz": 0, "gpu_pct": 0,
                    "gpu_mem_clock_mhz": 0, "gpu_mem_usage_mb": 0}
        try:
            util = pynvml.nvmlDeviceGetUtilizationRates(self._gpu)
            mem  = pynvml.nvmlDeviceGetMemoryInfo(self._gpu)
            return {
                "gpu_temp_c":        pynvml.nvmlDeviceGetTemperature(self._gpu, pynvml.NVML_TEMPERATURE_GPU),
                "gpu_mhz":           pynvml.nvmlDeviceGetClockInfo(self._gpu, pynvml.NVML_CLOCK_GRAPHICS),
                "gpu_pct":           util.gpu,
                "gpu_mem_clock_mhz": pynvml.nvmlDeviceGetClockInfo(self._gpu, pynvml.NVML_CLOCK_MEM),
                "gpu_mem_usage_mb":  int(mem.used // (1024 * 1024)),
            }
        except Exception:
            return {"gpu_temp_c": 0, "gpu_mhz": 0, "gpu_pct": 0,
                    "gpu_mem_clock_mhz": 0, "gpu_mem_usage_mb": 0}

    def collect(self) -> dict:
        now = time.monotonic()
        elapsed = max(now - self._prev_time, 0.001)

        cpu_pct = int(psutil.cpu_percent(interval=None))
        freq = psutil.cpu_freq()
        cpu_mhz = int(freq.current) if freq else 0

        mem = psutil.virtual_memory()
        ram_used_mb   = int(mem.used  // (1024 * 1024))
        ram_usage_pct = int(mem.percent)

        disk = psutil.disk_usage(self._disk_path)
        disk_usage_pct = int(disk.percent)

        net = psutil.net_io_counters()
        upload_kbps   = max(0, int((net.bytes_sent - self._prev_net.bytes_sent) / elapsed / 1024))
        download_kbps = max(0, int((net.bytes_recv - self._prev_net.bytes_recv) / elapsed / 1024))
        self._prev_net = net
        self._prev_time = now

        gpu = self._gpu_metrics()

        return {
            "cpu_pct":           cpu_pct,
            "cpu_mhz":           cpu_mhz,
            "cpu_temp_c":        _read_cpu_temp_wmi(self._wmi),
            "cpu_fan_rpm":       0,
            "ram_used_mb":       ram_used_mb,
            "ram_usage_pct":     ram_usage_pct,
            "disk_total_gb":     self._disk_total_gb,
            "disk_usage_pct":    disk_usage_pct,
            "net_upload_kbps":   min(upload_kbps, 0xFFFF),
            "net_download_kbps": min(download_kbps, 0xFFFF),
            "sound_volume_pct":  _volume_reader(),
            **gpu,
        }


# ── Device I/O ─────────────────────────────────────────────────────────────────

def open_device() -> hid.device:
    if not hid.enumerate(VID, PID):
        raise RuntimeError("Display not found (VID=%04X PID=%04X)." % (VID, PID))
    d = hid.device()
    d.open(VID, PID)
    d.set_nonblocking(1)
    return d


def send(dev: hid.device, pkt: bytes) -> bool:
    try:
        dev.write(b"\x00" + pkt)   # \x00 = no HID report ID prefix
        return True
    except Exception:
        return False


# ── Tray icon ─────────────────────────────────────────────────────────────────

def _build_tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Monitor outline
    d.rectangle([2, 6, 61, 44], outline=(0, 210, 90), width=3)
    # Screen fill
    d.rectangle([5, 9, 58, 41], fill=(0, 60, 30))
    # Stand
    d.rectangle([26, 44, 37, 52], fill=(0, 180, 80))
    d.rectangle([18, 52, 45, 56], fill=(0, 180, 80))
    # CPU/RAM bars (decorative)
    d.rectangle([9, 14, 9 + 30, 18], fill=(0, 210, 90))
    d.rectangle([9, 22, 9 + 18, 26], fill=(0, 150, 60))
    d.rectangle([9, 30, 9 + 40, 34], fill=(0, 210, 90))
    return img


# ── HID worker loop ────────────────────────────────────────────────────────────

def _run_loop(cfg: dict, stop_event: threading.Event):
    pythoncom.CoInitialize()
    dev = None
    brightness = cfg["brightness"]
    interval   = cfg["interval"]
    try:
        # Display may briefly disconnect while writing theme to flash — retry
        dev = None
        while not stop_event.is_set():
            try:
                dev = open_device()
                break
            except Exception:
                attempt += 1
                stop_event.wait(2)
        if dev is None:
            return

        collector = MetricsCollector(disk_path=cfg["disk_path"],
                                     gpu_index=cfg["gpu_index"])

        last_enum_check = time.monotonic()

        while not stop_event.is_set():
            t_start = time.monotonic()

            # Periodic presence check — Windows HID writes can silently succeed after disconnect
            if t_start - last_enum_check >= 5.0:
                last_enum_check = t_start
                if not hid.enumerate(VID, PID):
                    ok = False
                    dev.close()
                    dev = None
                    while not stop_event.is_set():
                        stop_event.wait(2)
                        try:
                            dev = open_device()
                            break
                        except Exception:
                            pass
                    if dev is None:
                        return
                    last_enum_check = time.monotonic()

            m = collector.collect()

            ok = send(dev, build_time_packet(brightness))
            ok = ok and send(dev, build_metrics_packet(
                cpu_temp_c        = m["cpu_temp_c"],
                cpu_mhz           = m["cpu_mhz"],
                cpu_pct           = m["cpu_pct"],
                cpu_fan_rpm       = m["cpu_fan_rpm"],
                gpu_temp_c        = m["gpu_temp_c"],
                gpu_mhz           = m["gpu_mhz"],
                gpu_pct           = m["gpu_pct"],
                gpu_mem_clock_mhz = m["gpu_mem_clock_mhz"],
                gpu_mem_usage_mb  = m["gpu_mem_usage_mb"],
                ram_used_mb       = m["ram_used_mb"],
                ram_usage_pct     = m["ram_usage_pct"],
                disk_total_gb     = m["disk_total_gb"],
                disk_usage_pct    = m["disk_usage_pct"],
                net_upload_kbps   = m["net_upload_kbps"],
                net_download_kbps = m["net_download_kbps"],
                sound_volume_pct  = m["sound_volume_pct"],
            ))
            ok = ok and send(dev, build_metrics_packet(
                cpu_temp_c        = m["cpu_temp_c"],
                cpu_mhz           = m["cpu_mhz"],
                cpu_pct           = m["cpu_pct"],
                cpu_fan_rpm       = m["cpu_fan_rpm"],
                gpu_temp_c        = m["gpu_temp_c"],
                gpu_mhz           = m["gpu_mhz"],
                gpu_pct           = m["gpu_pct"],
                gpu_mem_clock_mhz = m["gpu_mem_clock_mhz"],
                gpu_mem_usage_mb  = m["gpu_mem_usage_mb"],
                ram_used_mb       = m["ram_used_mb"],
                ram_usage_pct     = m["ram_usage_pct"],
                disk_total_gb     = m["disk_total_gb"],
                disk_usage_pct    = m["disk_usage_pct"],
                net_upload_kbps   = m["net_upload_kbps"],
                net_download_kbps = m["net_download_kbps"],
                sound_volume_pct  = m["sound_volume_pct"],
            ))

            if not ok:
                dev.close()
                dev = None
                while not stop_event.is_set():
                    stop_event.wait(2)
                    try:
                        dev = open_device()
                        break
                    except Exception:
                        pass

            elapsed = time.monotonic() - t_start
            stop_event.wait(max(0, interval - elapsed))

    except Exception as e:
        print("\n[worker error] %s: %s" % (type(e).__name__, e))
    finally:
        if dev:
            dev.close()
        pythoncom.CoUninitialize()


# ── Entry point ────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--brightness", type=int, default=None,
                        help="Override brightness from config.json (0-100)")
    args = parser.parse_args()

    cfg = load_config()
    if args.brightness is not None:
        cfg["brightness"] = args.brightness

    subprocess.run(["taskkill", "/F", "/IM", "3.5 Inch SmartMonitor.exe"],
                   capture_output=True)

    stop_event = threading.Event()

    worker = threading.Thread(
        target=_run_loop,
        args=(cfg, stop_event),
        daemon=True,
    )
    worker.start()

    try:
        import pystray
        icon_img = _build_tray_image()

        def on_quit(icon, item):
            stop_event.set()
            icon.stop()

        def on_edit_config(icon, item):
            subprocess.Popen(["notepad.exe", _config_path()])

        tray = pystray.Icon(
            "DisplayMonitor",
            icon_img,
            "Display Monitor",
            menu=pystray.Menu(
                pystray.MenuItem("Edit Config", on_edit_config),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", on_quit),
            ),
        )
        tray.run()
    except ImportError:
        try:
            worker.join()
        except KeyboardInterrupt:
            pass

    stop_event.set()
    worker.join(timeout=3)


if __name__ == "__main__":
    main()
