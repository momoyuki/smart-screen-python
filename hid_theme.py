"""
hid_theme.py — Upload a theme (img.dat) to the 3.5" llTechCo display via YModem over USB HID.

Protocol (reverse-engineered from 003.pcapng, 2026-06-07):
  1. Send "reset" command packet (type 0x01)
  2. Send "ymodem" mode-switch packet (ASCII "ymodem\\0...")
  3. Device responds 06 43 (ACK + 'C') to signal CRC-mode ready
  4. Standard YModem-1K file transfer (CRC-16/XMODEM)
     - Block 0: SOH + 0x00 + 0xFF + filename\\0 + filesize_decimal\\0 + pad + CRC16
     - Data blocks: STX + block_num + ~block_num + 1024 bytes + CRC16
     - Termination: EOT (twice, waiting for NAK then ACK+C), then null block
  5. Device resumes normal display after transfer

Usage:
    python hid_theme.py <img_dat_path>
    python hid_theme.py "C:\\SmartMonitorV4\\img.dat"
    python hid_theme.py themes\\Anime.dat

Prepare theme files:
    Use original SmartMonitor software to switch to a theme, then copy
    C:\\SmartMonitorV4\\img.dat  to  themes\\<ThemeName>.dat
"""
import hid
import os
import sys
import time
import subprocess

VID = 0x0483
PID = 0x0065

BLOCK_SIZE_1K  = 1024
BLOCK_SIZE_128 = 128
SOH = 0x01
STX = 0x02
EOT = 0x04
ACK = 0x06
NAK = 0x15
CAN = 0x18
CRC_C = 0x43   # 'C' — receiver requests CRC mode

POLL_TIMEOUT = 30.0   # seconds to wait for device response per block


def _crc16(data: bytes) -> int:
    """CRC-16/XMODEM: poly 0x1021, init 0x0000."""
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)
    return crc & 0xFFFF


def _open_device() -> hid.device:
    if not hid.enumerate(VID, PID):
        raise RuntimeError("Display not found (VID=%04X PID=%04X)." % (VID, PID))
    d = hid.device()
    d.open(VID, PID)
    d.set_nonblocking(1)   # non-blocking; _read_response polls manually
    return d


def _write(dev: hid.device, payload: bytes) -> None:
    """Send 64-byte HID OUT report."""
    assert len(payload) == 64
    dev.write(b"\x00" + payload)


def _send_cmd(dev: hid.device, data: bytes) -> None:
    """Pad data to 64 bytes and send as a single HID packet."""
    pkt = bytearray(64)
    pkt[:len(data)] = data
    _write(dev, bytes(pkt))


def _send_stream(dev: hid.device, stream: bytes) -> None:
    """Chunk stream into 64-byte HID packets. Last chunk padded with zeros."""
    for i in range(0, len(stream), 64):
        chunk = stream[i:i + 64]
        if len(chunk) < 64:
            chunk = chunk + bytes(64 - len(chunk))
        _write(dev, chunk)


def _drain(dev: hid.device) -> None:
    """Discard any pending IN reports (clear stale state)."""
    for _ in range(32):
        if not dev.read(64):
            break

def _read_response(dev: hid.device, timeout: float = POLL_TIMEOUT) -> bytes:
    """Poll for one 64-byte IN report. Raises RuntimeError on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = dev.read(64)
        if r:
            return bytes(r)
        time.sleep(0.005)
    raise RuntimeError("Timeout waiting for device response.")


def _wait_ack_c(dev: hid.device) -> None:
    """Wait for ACK (0x06), optionally followed by 'C' (0x43). Device drops 'C' on last block."""
    r = _read_response(dev)
    if r[0] == ACK:
        return
    raise RuntimeError("Expected ACK, got: %s" % r[:4].hex())


def _wait_nak(dev: hid.device) -> None:
    """Wait for NAK (first EOT acknowledgement)."""
    r = _read_response(dev)
    if r[0] == NAK:
        return
    # Some implementations accept ACK here too
    if r[0] == ACK:
        return
    raise RuntimeError("Expected NAK after first EOT, got: %s" % r[:4].hex())


def _build_block_0(filename: str, filesize: int) -> bytes:
    """Build YModem block 0 (file header): SOH + 0x00 + 0xFF + 128-byte payload + CRC16."""
    payload = bytearray(128)
    name = filename.encode()
    size = str(filesize).encode()
    
    # Ensure name and size together don't overflow the 128-byte limit
    # Suffix + null byte + size fits in standard allocations
    max_name_len = 128 - len(size) - 2
    if len(name) > max_name_len:
        # Securely truncate filename while preserving extension
        base, ext = os.path.splitext(filename)
        ext_bytes = ext.encode()
        base_len = max_name_len - len(ext_bytes)
        name = base[:base_len].encode() + ext_bytes
        
    payload[:len(name)] = name
    payload[len(name)] = 0
    payload[len(name) + 1:len(name) + 1 + len(size)] = size
    crc = _crc16(bytes(payload))
    return bytes([SOH, 0x00, 0xFF]) + bytes(payload) + bytes([crc >> 8, crc & 0xFF])


def _build_block_1k(block_num: int, data: bytes) -> bytes:
    """Build YModem-1K block: STX + block_num + ~block_num + 1024 bytes + CRC16."""
    assert len(data) == BLOCK_SIZE_1K
    bnum = block_num & 0xFF
    crc = _crc16(data)
    return bytes([STX, bnum, (~bnum) & 0xFF]) + data + bytes([crc >> 8, crc & 0xFF])


def _build_null_block() -> bytes:
    """Build YModem end-of-batch null block: SOH + 0x00 + 0xFF + 128 zeros + CRC16."""
    payload = bytes(128)
    crc = _crc16(payload)
    return bytes([SOH, 0x00, 0xFF]) + payload + bytes([crc >> 8, crc & 0xFF])


def _abort_ymodem(dev: hid.device) -> None:
    """Recover from any in-progress YModem transfer before starting a new one.

    Two scenarios handled:
    - Display waiting for EOT (crashed after last data block): send EOT sequence.
    - Display waiting for data (crashed mid-transfer): send CAN to abort.
    """
    # Try EOT sequence first (covers "crashed after last block" case)
    _send_cmd(dev, bytes([EOT]))
    time.sleep(0.3)
    r = dev.read(64)
    if r and r[0] == NAK:
        _send_cmd(dev, bytes([EOT]))
        time.sleep(0.3)
        r = dev.read(64)
        if r and r[0] == ACK:
            _send_stream(dev, _build_null_block())
            time.sleep(0.5)

    # Then CAN sequence (covers mid-transfer crash)
    pkt = bytearray(64)
    for i in range(8):
        pkt[i] = CAN
    _write(dev, bytes(pkt))
    time.sleep(0.5)
    _drain(dev)


def upload_theme(dev: hid.device, img_dat_path: str) -> None:
    data = open(img_dat_path, "rb").read()
    filename = os.path.basename(img_dat_path)
    filesize = len(data)
    total_blocks = (filesize + BLOCK_SIZE_1K - 1) // BLOCK_SIZE_1K

    print("File: %s  (%d bytes, %d blocks)" % (filename, filesize, total_blocks))

    # 0. Cancel any in-progress YModem (display may be stuck from a previous run)
    _abort_ymodem(dev)

    # 1. Reset command
    print("Sending reset...", end=" ", flush=True)
    _send_cmd(dev, b"\x01reset\x00")
    time.sleep(1.0)
    _drain(dev)
    print("OK")

    # 2. YModem mode command — retry up to 3x in case display needs extra time
    print("Entering YModem mode...", end=" ", flush=True)
    for attempt in range(3):
        _drain(dev)
        _send_cmd(dev, b"ymodem\x00")
        try:
            _wait_ack_c(dev)
            break
        except RuntimeError:
            if attempt == 2:
                raise
            print("retry...", end=" ", flush=True)
            time.sleep(1.0)
    print("device ready (ACK+C)")

    # 3. Block 0 — file header
    print("Sending block 0 (header)...", end=" ", flush=True)
    block0 = _build_block_0(filename, filesize)
    _send_stream(dev, block0)
    _wait_ack_c(dev)
    print("OK")

    # 4. Data blocks
    block_num = 1
    offset = 0
    t_start = time.monotonic()

    while offset < filesize:
        chunk = data[offset:offset + BLOCK_SIZE_1K]
        if len(chunk) < BLOCK_SIZE_1K:
            chunk += b"\x1a" * (BLOCK_SIZE_1K - len(chunk))   # SUB padding
        block = _build_block_1k(block_num, chunk)
        _send_stream(dev, block)
        _wait_ack_c(dev)

        offset += BLOCK_SIZE_1K
        elapsed = max(time.monotonic() - t_start, 0.001)
        pct = min(offset, filesize) * 100 // filesize
        kbps = (offset / elapsed / 1024)
        eta = (filesize - offset) / (offset / elapsed) if offset < filesize else 0
        print("  Block %4d / %4d  %3d%%  %.1f KB/s  ETA %.0fs" % (
            block_num, total_blocks, pct, kbps, eta), end="\r")
        block_num = (block_num + 1) & 0xFF

    print("\nTransfer complete. Sending EOT sequence...", end=" ", flush=True)

    # 5. EOT x2 (first gets NAK, second gets ACK+C)
    _send_cmd(dev, bytes([EOT]))
    _wait_nak(dev)
    _send_cmd(dev, bytes([EOT]))
    _wait_ack_c(dev)

    # 6. Null block (end of batch)
    print("sending null block...", end=" ", flush=True)
    _send_stream(dev, _build_null_block())
    r = _read_response(dev)
    if r[0] == ACK:
        print("OK")
    else:
        print("(got %s)" % r[:4].hex())

    elapsed = time.monotonic() - t_start
    print("\nDone in %.1f seconds (%.1f KB/s avg)" % (elapsed, filesize / elapsed / 1024))
    print("\nDisplay will reboot to apply the theme.")
    print("If metrics stop: unplug and replug the USB display, then restart hid_live.py.")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    img_path = sys.argv[1]
    if not os.path.exists(img_path):
        print("ERROR: file not found: %s" % img_path)
        sys.exit(1)

    system_root = os.environ.get("SystemRoot", "C:\\Windows")
    taskkill_path = os.path.join(system_root, "System32", "taskkill.exe")

    subprocess.run([taskkill_path, "/F", "/IM", "3.5 Inch SmartMonitor.exe"],
                   capture_output=True)
    subprocess.run([taskkill_path, "/F", "/IM", "DisplayMonitor.exe"],
                   capture_output=True)

    print("Opening display...")
    dev = _open_device()
    print("Connected.\n")
    try:
        upload_theme(dev, img_path)
    except Exception as e:
        print("\nERROR: %s" % e)
        sys.exit(1)
    finally:
        dev.close()


if __name__ == "__main__":
    main()
