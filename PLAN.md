# SmartMonitorV4 Replication Plan

**Goal:** Rewrite SmartMonitorV4 in Python — same function (system stats on 3.5" USB display), no original code used.

**Original:** `C:\SmartMonitorV4\3.5 Inch SmartMonitor.exe` — closed-source C++/Qt5, Chinese freeware.

---

## Phase 0: Protocol Reverse Engineering (REQUIRED FIRST)

Must identify the display protocol before writing any rendering code.

### 0.1 — Identify display hardware
- Run original app with display connected
- Open Device Manager → look for the display under "Ports (COM)" or "Human Interface Devices"
- Note VID/PID of the USB device (`usbview` or `USBDeview`)
- Search VID/PID to identify chipset (likely CH340, CP2102, or similar USB-serial bridge)

### 0.2 — Sniff serial traffic (if UART mode)
```
Tools: com0com + Tera Term, or RealTerm, or SerialMon
Method: Insert a virtual serial sniffer between app and COM25
Capture: What bytes does the app send when displaying a frame?
```

### 0.3 — Sniff USB HID (if HID mode)
```
Tools: Wireshark + USBPcap (Windows)
Method: Capture USB traffic while app is running
Look for: Bulk transfers or HID reports containing image data
```

### 0.4 — Check TCP/IP mode
- Set `isUart=false` in config.ini (already set) → what IP/port does it connect to?
- Use Wireshark or `netstat -ano` while app runs

### Expected protocol (common for this type of display)
Most Chinese 3.5" USB displays use one of:
1. **Turing Smart Screen** — JPEG frames sent over serial at 115200–921600 baud
2. **USB HID** — 64-byte HID reports with pixel data or JPEG
3. **Proprietary TCP** — app acts as client to a companion Android/iOS app

---

## Phase 1: Core Architecture

### Tech Stack

| Component | Library | Why |
|-----------|---------|-----|
| System metrics | `psutil` | CPU, RAM, disk, network, GPU (via nvidia-smi or wmi) |
| GPU metrics | `pynvml` (NVIDIA) / `wmi` (AMD) | Vendor-specific |
| Display comm | `pyserial` or `hid` | Depends on Phase 0 result |
| Image rendering | `Pillow` | Draw stats onto frame |
| Config | `configparser` | INI format, same as original |
| Main loop | `asyncio` or `threading` | Non-blocking updates |

### Project Structure
```
d:\Desktop\Display\
├── main.py              # Entry point, main loop
├── config.ini           # User config (mirrors original format)
├── monitor/
│   ├── system.py        # psutil wrappers — CPU, RAM, disk, net
│   ├── gpu.py           # GPU metrics (NVIDIA/AMD)
│   └── collector.py     # Aggregates all metrics on interval
├── display/
│   ├── transport.py     # Serial / HID send layer (protocol-specific)
│   ├── renderer.py      # Pillow: draw metrics onto frame
│   └── theme.py         # Load theme images + layout config
├── themes/
│   └── default/         # Background image + layout JSON
└── requirements.txt
```

---

## Phase 2: System Monitor Module

### Metrics to collect (match original app)

```python
# monitor/system.py — targets
{
  "cpu_percent": 0.0,          # overall CPU %
  "cpu_freq_mhz": 0,           # current clock
  "ram_used_gb": 0.0,
  "ram_total_gb": 0.0,
  "ram_percent": 0.0,
  "disk_read_mbps": 0.0,
  "disk_write_mbps": 0.0,
  "net_upload_mbps": 0.0,
  "net_download_mbps": 0.0,
  "gpu_percent": 0.0,          # GPU util %
  "gpu_temp_c": 0,
  "gpu_vram_used_mb": 0,
}
```

### Update interval
- Collect every 1s (same as original app behavior)
- Network/disk = delta between two samples

---

## Phase 3: Renderer

### Frame pipeline
```
[Metrics dict]
     ↓
[renderer.py] — open background image, draw text/bars with Pillow
     ↓
[480×320 PIL.Image, RGB]  (typical 3.5" resolution — confirm from Phase 0)
     ↓
[transport.py] — encode to JPEG, send over serial/HID
     ↓
[Display hardware]
```

### Theme format (own design, simpler than original)
```json
// themes/default/layout.json
{
  "background": "bg.jpg",
  "elements": [
    {"type": "text", "field": "cpu_percent", "format": "{:.0f}%", "pos": [20, 50], "font_size": 32, "color": "#00ff88"},
    {"type": "bar",  "field": "ram_percent", "rect": [20, 120, 200, 20], "color": "#4488ff"},
    {"type": "text", "field": "gpu_temp_c",  "format": "{}°C",   "pos": [20, 180], "font_size": 24, "color": "#ff4444"}
  ]
}
```

---

## Phase 4: Display Transport

### Will implement after Phase 0 identifies protocol

```python
# display/transport.py — interface
class DisplayTransport:
    def connect(self, port: str) -> None: ...
    def send_frame(self, image: PIL.Image.Image) -> None: ...
    def set_brightness(self, level: int) -> None: ...  # 0–100
    def disconnect(self) -> None: ...

# Concrete implementations:
class SerialTransport(DisplayTransport): ...   # UART / Turing-style
class HIDTransport(DisplayTransport): ...      # USB HID
```

---

## Phase 5: Config & Entry Point

Config file mirrors original `config.ini` format — users can migrate their settings.

```ini
[display]
port=COM25
brightness=47
dir=0

[theme]
path=themes/default

[monitor]
interval_ms=1000
network_adapter=auto
gpu_adapter=auto
disk=auto
```

---

## Phase 6: Packaging (optional)

- `pyinstaller --onefile main.py` → single `.exe`
- No Qt dependency, ~15–30 MB (vs 113 MB original)

---

## Risk / Blockers

| Risk | Likelihood | Mitigation |
|------|-----------|------------|
| Protocol unknown / encrypted | Low | Most cheap displays use plain serial JPEG |
| Display resolution unknown | Low | Check Phase 0; common = 480×320 or 320×480 |
| AMD GPU metrics hard to get | Medium | Use `wmi` module or parse HWiNFO shared memory |
| USB HID packet format opaque | Medium | Use protocol analysis tools in Phase 0 |

---

## Milestones

- [ ] **M0** — Protocol identified, packet format documented
- [ ] **M1** — Can send a test image to display from Python
- [ ] **M2** — Live CPU/RAM stats rendering on display
- [ ] **M3** — All metrics (GPU, disk, network) working
- [ ] **M4** — Theme system + config file working
- [ ] **M5** — Packaged as .exe, runs on startup
