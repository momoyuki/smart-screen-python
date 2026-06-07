# DisplayMonitor

Python replacement for the original `3.5 Inch SmartMonitor.exe` software that ships with the llTechCo 3.5" USB display. Sends live system metrics over USB HID — no display firmware changes required.

## Features

- CPU: usage %, clock MHz, temperature °C
- GPU (NVIDIA): usage %, clock MHz, memory clock MHz, memory usage MB, temperature °C
- RAM: used MB, usage %
- Disk: physical total GB, partition usage %
- Network: upload / download KB/s
- Sound: master volume %
- Date / time / brightness via separate packet
- System tray icon — right-click → **Quit** to exit

## Requirements

| Requirement | Notes |
|---|---|
| Windows 10 / 11 | WMI + HID required |
| Python 3.9+ in `.venv\` | Use `.venv\Scripts\python`, NOT system Python |
| NVIDIA GPU | pynvml targets NVIDIA; AMD GPU metrics will show 0 |
| USB display plugged in | VID=0x0483 PID=0x0065 |

## Installation

```powershell
# 1. Clone or copy this repo
cd D:\Desktop\Display

# 2. Create virtual environment
python -m venv .venv

# 3. Install dependencies
.venv\Scripts\pip install hidapi psutil wmi pynvml pycaw pystray pillow pyinstaller

# 4. Copy hidapi.dll from original software
copy "C:\SmartMonitorV4\hidapi.dll" .
```

## Running

```powershell
# Normal run (tray icon appears in system tray)
.venv\Scripts\python hid_live.py

# Custom brightness (0-100, default 47)
.venv\Scripts\python hid_live.py --brightness 60
```

The original `3.5 Inch SmartMonitor.exe` is automatically killed on startup to avoid USB conflicts.

To exit: right-click the tray icon → **Quit**. Or press `Ctrl+C` if running in terminal.

## Building the .exe

```powershell
.venv\Scripts\pyinstaller DisplayMonitor.spec
# Output: dist\DisplayMonitor.exe (~10 MB, no console window)
```

The spec file already includes `hidapi.dll` bundling and `--noconsole`. No extra flags needed.

## Theme Switching

The display stores one active theme uploaded via YModem over USB HID (~29 seconds per theme).

### Step 1 — Collect theme files (one-time per theme)

Switch to the desired theme in the original SmartMonitor software, then copy the generated file:

```powershell
copy "C:\SmartMonitorV4\img.dat" themes\Anime.dat
copy "C:\SmartMonitorV4\img.dat" themes\ROG.dat
# repeat for each theme
```

### Step 2 — Upload a theme

```powershell
# Stop hid_live.py first (tray → Quit), then:
.venv\Scripts\python hid_theme.py themes\Anime.dat
# Takes ~29 seconds. Display reboots after upload.
# Unplug and replug USB, then start hid_live.py again.
```

### Config file

Settings are stored in `config.json` (created automatically on first run):

```json
{
  "brightness": 47,
  "interval": 1.0,
  "disk_path": "C:\\",
  "gpu_index": 0
}
```

Right-click the tray icon → **Edit Config** to open it in Notepad. Restart the program to apply changes.

## Files

| File | Purpose |
|---|---|
| `hid_live.py` | Main program — live metrics → display |
| `hid_theme.py` | Theme uploader — sends img.dat via YModem |
| `hid_test.py` | Diagnostic: sends captured packets, runs sweep test |
| `hid_fieldmap.py` | Protocol research tool — maps field IDs interactively |
| `config.json` | User settings (brightness, interval, disk, GPU index) |
| `themes/` | Folder for collected img.dat theme files |
| `DisplayMonitor.spec` | PyInstaller build spec |
| `hidapi.dll` | HID runtime (copied from original software) |
| `DEV-LOG.md` | Protocol reverse-engineering notes |
| `PROTOCOL.md` | USB HID packet reference for developers |

## Known Limitations

- **CPU fan**: always 0 — not accessible via NVML or WMI on this laptop
- **AMD GPU**: not implemented; AMD iGPU metrics show 0 (NVIDIA RTX used instead)
- **Must use venv Python**: pycaw and wmi are only available in `.venv\` — running with system Python gives volume = 0
- **Disk total**: physical disk size (953 GB) from `Win32_DiskDrive`, not C:\ partition size
- **GPU index**: hardcoded to index 0 — in multi-GPU systems this may need adjustment

## Auto-start (optional)

To start DisplayMonitor with Windows without a terminal window:

1. Build the .exe: `pyinstaller DisplayMonitor.spec`
2. Open Task Scheduler → Create Basic Task
3. Trigger: "When I log on"
4. Action: Start `D:\Desktop\Display\dist\DisplayMonitor.exe`
5. Optional: add `--brightness 60` in the arguments field
