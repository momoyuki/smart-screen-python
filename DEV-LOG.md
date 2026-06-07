# Display Project — Dev Log

---

## 2026-06-07 — Protocol Reverse-Engineering Complete

### Hardware confirmed
- Device: llTechCo.,Ltd / llhmi.com
- VID=0x0483, PID=0x0065 (STMicroelectronics)
- USB HID mode (NOT serial UART)
- 64-byte interrupt OUT reports, no HID report ID

### Write format (critical)
```python
dev.write(b"\x00" + pkt)  # b"\x00" prefix = "no report ID" signal to hidapi
```
Without the `\x00` prefix, hidapi treats byte[0] as a report ID and only sends 63 bytes — display ignores it.

### Packet types found (002.pcapng from SmartMonitorV4 startup)
| Type byte | Purpose | Notes |
|-----------|---------|-------|
| `0x03` | Time + brightness | Sent every second |
| `0x02` | Main metrics (20 fields) | Sent every second |
| `0x00` | Compact metrics (12 fields) | Sent every ~3 seconds |

No init sequence needed — OS handles SET_IDLE automatically via hidapi.

### Packet 0x02 format
```
byte 0:  0x02 (type)
byte 1:  0x14 (20 = number of tagged fields)
byte 2:  0x01
byte 3:  0x00
byte 4:  cpu_pct (uint8)
byte 5:  0x02
byte 6-7: cpu_mhz (uint16 big-endian)
byte 8:  0x03
byte 9:  0x00
byte 10: disk_mbps (uint8)
byte 11: 0x04
byte 12-13: 0x0000
byte 14+: tagged fields — (field_id, value_hi, value_lo) × 16
```

### Confirmed field mapping (from display showing live values)
| Field ID | Display showed | Meaning |
|----------|---------------|---------|
| 0x05 | 41 | GPU % |
| 0x06 | 800 | GPU MHz |
| 0x07 | 16 | CPU thread count |
| 0x0a | 15783 | RAM used MB |
| 0x0b | ~16383 | RAM total MB |
| 0x0d | 0 | net upload KB/s |
| 0x0e | 0 | net download KB/s |
| 0x11 | 89 | temperature °C |

CPU% = byte[4] (header, not tagged)
CPU MHz = bytes[6-7] big-endian (header)

### Packet 0x00 format
```
byte 0:  0x00 (type)
byte 1:  0x0c (12 fields)
byte 2+: tagged fields — (field_id, value_hi, value_lo) × 12
```

### Packet 0x03 format (time)
```
byte 0:  0x03
byte 1:  0x01
byte 2:  0x15          (fixed — purpose unknown)
byte 3:  year - 2000   (e.g. 26 for 2026)
byte 4:  month
byte 5:  day
byte 6:  hour
byte 7:  minute
byte 8:  second
byte 9:  0x00
byte 10: brightness (0–100)
```
Note: original capture showed bytes[6-7] = 0x09, 0x0a (09:10) — these were the actual
time values at capture, not fixed constants. Bug was fixed in hid_live.py 2026-06-07.

### Python env
- `.venv/` in project root
- `pip install hidapi psutil` (NOT `hid` — conflicts)
- `hidapi.dll` in project root (copy from C:\SmartMonitorV4\)

### Files
| File | Purpose |
|------|---------|
| `hid_test.py` | Diagnostic: sends captured packets + sweep test |
| `hid_live.py` | Live metrics sender (psutil → display) |
| `001.pcapng` | First Wireshark capture (mid-session) |
| `002.pcapng` | Second capture from SmartMonitorV4 startup |

### Known placeholders
- GPU %/MHz → currently `0` / `800` (AMD Radeon 7x0M — need `wmi` integration)
- Temperature → `psutil.sensors_temperatures()` returns nothing on Windows; needs HWiNFO or WMI

### Next steps
- [ ] Add value-sweep test to confirm display responds to changed values
- [ ] Add AMD GPU metrics via `wmi`
- [ ] Fix temperature source for Windows
- [ ] Package as `.exe` with pyinstaller

---

## 2026-06-07 — Field Mapping Analysis (from exe string extraction)

### Method

Extracted printable ASCII strings from `3.5 Inch SmartMonitor.exe` binary.
Found a contiguous block of 20 field name strings matching `pkt[1]=0x14=20` exactly.

### Full field list from exe (in memory order)

```
cpu temperature    → "Temperature"
cpu usage          → "Total CPU Usage"
cpu fan            → (no display label found)
gpu clock          → "Core Clock"
gpu usage          → "Usage"
gpu memory clock   → (no display label)
gpu memory usage   → (no display label)
gpu temperature    → (no display label)
disk temperature   → "Temperature"
disk total         → "Disk Total" / "System"
disk used          → "Disk Used"
disk available     → "Disk Available"
disk usage         → "Disk Load"
cpu clock          → "Core Clock"
ram used           → "Physical Memory Used"
ram available      → "Physical Memory Available"
ram usage          → "Physical Memory Load"
network upload     → "Current UP rate"
network download   → "Current DL rate"
sound volume       → "Sound Volume"
```

### Header byte mapping — CONFIRMED by sweep

| Bytes | Value at capture | Field |
|---|---|---|
| byte[4] | 53 | **CPU Temperature °C** ✓ |
| byte[5] | 0x02 | separator/field ID marker |
| bytes[6-7] | 3883 | **CPU Clock MHz** ✓ (big-endian uint16) |
| byte[8] | 0x03 | separator |
| byte[9] | 0x00 | padding |
| byte[10] | 9 | **CPU Usage %** ✓ |
| byte[11] | 0x04 | separator |
| bytes[12-13] | 0x0000 | **CPU Fan RPM** ✓ (uint16, was 0 — fan speed unread) |

### Tagged section hypothesis (starting byte 14, field IDs 0x05–0x14)

| Field ID | Exe sequence | Value at capture | Guess |
| --- | --- | --- | --- |
| 0x05 | gpu usage | 41 | **GPU Temperature °C ✓ (confirmed by sweep)** |
| 0x06 | gpu memory clock | 800 | **GPU Clock MHz ✓ (confirmed by sweep)** |
| 0x07 | gpu memory usage | 16 | **GPU Usage % ✓ (confirmed by sweep)** |
| 0x08 | gpu temperature | 2681 | **GPU Memory Clock MHz ✓ (confirmed by sweep)** |
| 0x09 | disk temperature | 0 | **GPU Memory Usage MB ✓ (confirmed by sweep)** |
| 0x0a | disk total | 15703 | **RAM Used MB ✓ (confirmed by sweep)** |
| 0x0b | disk used | 16359 | Not displayed in Anime theme |
| 0x0c | disk available | 48 | **RAM Usage % ✓ (confirmed by sweep)** |
| 0x0d | disk usage | 37 | Not displayed in Anime theme |
| 0x0e | cpu clock | 951 | **Disk Total GB ✓ (confirmed by sweep)** |
| 0x0f | ram used | 851 | Not displayed in Anime theme |
| 0x10 | ram available | 100 | Not displayed in Anime theme |
| 0x11 | ram usage | 89 | **Disk Usage % ✓ (confirmed by sweep)** |
| 0x12 | network upload | 0 | **Network Upload KB/s ✓ (confirmed by sweep)** |
| 0x13 | network download | 0 | **Network Download KB/s ✓ (confirmed by sweep)** |
| 0x14 | sound volume | 66 | **Sound Volume % ✓ (confirmed by sweep)** |

**Note:** sequence-to-field-ID mapping is NOT confirmed. The exe memory order may not equal packet field ID order. Use `hid_fieldmap.py` to confirm each ID by setting only that field to 999 while all others = 0.

### Todo

- [ ] Run `hid_fieldmap.py` to definitively map each field ID → display slot
- [ ] Optional: new Wireshark capture with known system state (set volume to 50%, run GPU load) to read packet values directly
- [ ] Update `hid_live.py` after field IDs are confirmed
