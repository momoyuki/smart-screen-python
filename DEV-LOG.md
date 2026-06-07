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
byte 2:  0x15
byte 3:  0x1a
byte 4:  month
byte 5:  day
byte 6:  0x09
byte 7:  0x0a
byte 8:  second
byte 9:  minute
byte 10: brightness (0–100)
```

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
