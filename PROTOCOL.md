# USB HID Protocol Reference

Device: llTechCo.,Ltd (llhmi.com) 3.5" USB display  
Chip: STMicroelectronics  
VID: `0x0483` | PID: `0x0065`

## Transport

- Interface: USB HID
- Report size: 64 bytes
- Direction: Host → Device (OUT / interrupt)
- Report ID: **none** — hidapi requires a `\x00` prefix byte:

```python
dev.write(b"\x00" + pkt)   # pkt must be exactly 64 bytes
```

Without the `\x00` prefix, hidapi treats byte[0] as a report ID and sends only 63 bytes — the display ignores the packet.

No initialisation sequence is needed. The OS sends `SET_IDLE` automatically via hidapi.

---

## Packet Types

Three packet types are sent each second. The display renders UI entirely from numeric fields — the PC never sends image data.

### Packet 0x03 — Time + Brightness

Sent every second. Controls clock display and backlight level.

```
byte  0:  0x03          type
byte  1:  0x01          subtype
byte  2:  0x15          fixed (purpose unknown)
byte  3:  year - 2000   e.g. 26 for 2026
byte  4:  month         1-12
byte  5:  day           1-31
byte  6:  hour          0-23
byte  7:  minute        0-59
byte  8:  second        0-59
byte  9:  0x00          padding
byte 10:  brightness    0-100
bytes 11-63: 0x00
```

### Packet 0x02 — Main Metrics (20 fields)

Sent every second. Contains CPU metrics in a fixed header, then 16 tagged fields.

```
byte  0:  0x02          type
byte  1:  0x14          field count = 20
byte  2:  0x01
byte  3:  0x00

── Header fields ──
byte  4:  cpu_temp_c    CPU temperature °C  (uint8)
byte  5:  0x02          separator
byte  6:  cpu_mhz_hi    CPU clock MHz high byte
byte  7:  cpu_mhz_lo    CPU clock MHz low byte  (uint16 BE)
byte  8:  0x03          separator
byte  9:  0x00          padding
byte 10:  cpu_pct       CPU usage %  (uint8)
byte 11:  0x04          separator
byte 12:  fan_rpm_hi    CPU fan RPM high byte
byte 13:  fan_rpm_lo    CPU fan RPM low byte  (uint16 BE)

── Tagged fields (byte 14 onwards) ──
Each field: 3 bytes — field_id (1) | value_hi (1) | value_lo (1)
Value is uint16 big-endian.
```

#### Tagged Field Map (confirmed by sweep, 2026-06-07)

| Offset | Field ID | Metric | Unit |
|--------|----------|--------|------|
| 14 | `0x05` | GPU Temperature | °C |
| 17 | `0x06` | GPU Clock | MHz |
| 20 | `0x07` | GPU Usage | % |
| 23 | `0x08` | GPU Memory Clock | MHz |
| 26 | `0x09` | GPU Memory Usage | MB |
| 29 | `0x0a` | RAM Used | MB |
| 32 | `0x0b` | *(not rendered in tested themes)* | — |
| 35 | `0x0c` | RAM Usage | % |
| 38 | `0x0d` | *(not rendered)* | — |
| 41 | `0x0e` | Disk Total | GB |
| 44 | `0x0f` | *(not rendered)* | — |
| 47 | `0x10` | *(not rendered)* | — |
| 50 | `0x11` | Disk Usage | % |
| 53 | `0x12` | Network Upload | KB/s |
| 56 | `0x13` | Network Download | KB/s |
| 59 | `0x14` | Sound Volume | % |

Fields `0x0b`, `0x0d`, `0x0f`, `0x10` are part of the protocol (the original firmware references them as "Disk Used", "Disk Available", RAM variants) but the Anime and ScienceFiction3 themes do not render them. Other themes may display them.

### Packet 0x00 — Compact Metrics (12 fields)

Observed in original captures, sent approximately every 3 seconds. Overlaps with 0x02 tagged fields.

```
byte 0:  0x00          type
byte 1:  0x0c          field count = 12
byte 2+: tagged fields — same (field_id | val_hi | val_lo) format
         covers field IDs 0x05-0x10
```

`hid_live.py` currently does not send 0x00 packets — the display works correctly on 0x02 + 0x03 alone.

---

## Field Name Strings from exe

These strings were extracted from `3.5 Inch SmartMonitor.exe` binary (in memory order):

```
Temperature          → CPU Temperature
Total CPU Usage      → CPU Usage %
(no label)           → CPU Fan RPM
Core Clock           → GPU Clock
Usage                → GPU Usage %
(no label)           → GPU Memory Clock
(no label)           → GPU Memory Usage
(no label)           → GPU Temperature
Temperature          → (disk temp — not sent)
Disk Total/System    → Disk Total GB
Disk Used            → (0x0b — not rendered in tested themes)
Disk Available       → (0x0d — not rendered)
Disk Load            → Disk Usage %
Core Clock           → CPU Clock (header)
Physical Memory Used → RAM Used MB
Physical Memory Available → (0x0f — not rendered)
Physical Memory Load → RAM Usage %
Current UP rate      → Network Upload KB/s
Current DL rate      → Network Download KB/s
Sound Volume         → Sound Volume %
```

---

## Python Quick Reference

```python
import hid

VID, PID = 0x0483, 0x0065

d = hid.device()
d.open(VID, PID)
d.set_nonblocking(1)

pkt = bytearray(64)
# ... fill pkt ...
d.write(b"\x00" + bytes(pkt))   # always prefix \x00

d.close()
```

Dependencies: `hidapi` (pip package), `hidapi.dll` in the same directory as the script/exe.

---

---

## Theme Upload Protocol (from 003.pcapng reverse-engineering)

Theme switching uploads a full `img.dat` file to the display via YModem-1K over USB HID.

### Display properties (from img.dat header)
- Resolution: **320 × 480** px (img.dat bytes [72-73] = 0x0140=320, [74-75] = 0x01E0=480, little-endian)
- img.dat file size: **945376 bytes** (~923 KB)

### img.dat structure (partial decode)
| Offset | Content |
|--------|---------|
| 0 | `0x96` — version/type byte |
| 1–63 | zeros |
| 64 | `0x81` — UI layout section start |
| 72–73 | display width: `0x40 0x01` = 320 (uint16 LE) |
| 74–75 | display height: `0xE0 0x01` = 480 (uint16 LE) |
| 0x400 | UI widget definitions (positions, colors, sizes) |
| ~0x1000+ | raw pixel data (background image, RGB565 or similar) |

The `.ui` files in each `theme_X/` folder are the editable theme configs; the original software compiles them into `img.dat` when a theme is activated. `C:\SmartMonitorV4\img.dat` always holds the currently-active compiled theme.

### Theme upload sequence

```python
# 1. Send reset command
pkt = b'\x01' + b'reset\x00' + b'\x00' * 57   # 64 bytes
dev.write(b'\x00' + pkt)
time.sleep(0.5)

# 2. Enter YModem receive mode
pkt = b'ymodem\x00' + b'\x00' * 57
dev.write(b'\x00' + pkt)
# device responds: 06 43 00... (ACK + 'C', indicates CRC mode)

# 3. Standard YModem-1K file transfer
#    Block 0: SOH+0x00+0xFF + "img.dat\0" + "<filesize>\0" + pad(128) + CRC16
#    Data:    STX + block_num + ~block_num + 1024 bytes + CRC16  (repeated)
#    EOT sequence: send EOT, wait NAK, send EOT again, wait ACK+C
#    Null block: SOH+0x00+0xFF + 128 zeros + CRC16, wait ACK

# device ACK per block: 06 43 (64-byte HID IN report, rest zeros)
```

`hid_theme.py` implements this. See its docstring for usage.

### Preparing theme files

```
# Switch to desired theme in original SmartMonitor software
# then copy the generated img.dat:
copy "C:\SmartMonitorV4\img.dat" "D:\Desktop\Display\themes\Anime.dat"
copy "C:\SmartMonitorV4\img.dat" "D:\Desktop\Display\themes\ROG.dat"
# etc. for each theme
```

### Transfer rate
~27 KB/s (~35 seconds per theme) over USB Full Speed HID.

---

## Notes on Theme Compatibility

Field rendering depends on the active display theme. The field map above was confirmed using the **Anime** theme. If you switch to a different theme, fields `0x0b`, `0x0d`, `0x0f`, `0x10` may become visible — they hold disk-used, disk-available, and RAM-available values respectively.

The `hid_fieldmap.py` tool can be used to re-verify field rendering on any theme.
