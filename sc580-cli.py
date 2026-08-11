#!/usr/bin/env python3

"""AULA SC580 Mouse Configuration CLI.

HID protocol (32-byte reports, usage page 0xFF02):
    packet:  [0]=cmd [1]=0x00 [2]=0x01 [3]=data len [4..]=data [31]=checksum
    checksum = (sum of bytes [4..30]) & 0xFF
    response: [0]=cmd echo [1]=status (0=OK, 1/3=retry) [2]=0x01 [3]=len [4..]=data [31]=checksum

See PROTOCOL.md for the full documentation.
"""

import argparse
import os
import select
import struct
import sys
import time
from collections import deque
from glob import glob
from pathlib import Path

TARGET_VID_PIDS = {
    (0x088D, 0x062E): "usb",        # ll TECH USB Gaming Mouse
    (0x089D, 0x062F): "usb_dongle", # llTECH Wireless-Receiver
}

REPORT_DESCRIPTOR = bytes.fromhex(
    "0602ff0900a10119002aff00150026ff00750895208101750895209101c0"
)

POLLING_RATE_MAP = {
    125: 0x08,
    250: 0x04,
    500: 0x02,
    1000: 0x01,
}

CMD_SET_RATE = 0x02
CMD_SET_DPI = 0x03
CMD_SET_WIRELESS = 0x07
CMD_GET_DPI = 0x13
CMD_GET_INFO = 0x30

_MAX_PAYLOAD = 0x1B
_DPI_MAX_RANGE1_INDEX = 200


def checksum(packet: bytes) -> int:
    return sum(packet[4:31]) & 0xFF


def build_packet(cmd: int, data: bytes = b"") -> bytes:
    packet = bytearray(32)
    packet[0] = cmd
    packet[2] = 0x01
    packet[3] = len(data)
    packet[4:4 + len(data)] = data
    packet[31] = checksum(packet)
    return bytes(packet)


def dpi_index_to_value(index: int) -> int:
    """DPI stage index -> DPI value (index*50 up to 10000, then 10100+(idx-201)*100)."""
    if index <= _DPI_MAX_RANGE1_INDEX:
        return index * 50
    return 10100 + (index - 201) * 100


def dpi_value_to_index(dpi: int) -> int:
    """DPI value -> stage index. Raises ValueError for unsupported values."""
    if not 50 <= dpi <= 12000:
        raise ValueError(f"DPI out of range (50..12000): {dpi}")
    if dpi <= 10000:
        if dpi % 50:
            raise ValueError(f"DPI must be a multiple of 50 (50..10000): {dpi}")
        return dpi // 50
    if (dpi - 10100) % 100:
        raise ValueError(f"DPI must be 10100 + n*100 (10100..12000): {dpi}")
    return 201 + (dpi - 10100) // 100


def interfaces() -> list[tuple[str, str]]:
    """Return [(hidraw_path, kind), ...] for connected SC580 config interfaces."""
    result: list[tuple[str, str]] = []
    for hidraw in glob("/sys/class/hidraw/hidraw*"):
        uevent = Path(hidraw, "device/uevent")
        if not uevent.exists():
            continue
        try:
            hid_id = uevent.read_text().split("HID_ID=")[1].split("\n")[0]
            vid, pid = (int(x, 16) for x in hid_id.split(":")[1:])
        except (IndexError, ValueError, OSError):
            continue
        if (vid, pid) in TARGET_VID_PIDS:
            report = Path(hidraw, "device/report_descriptor")
            try:
                matches = report.read_bytes() == REPORT_DESCRIPTOR
            except OSError:
                continue
            if matches:
                result.append((f"/dev/{Path(hidraw).name}", TARGET_VID_PIDS[(vid, pid)]))
    return result


class Device:
    """HID config interface of an SC580 mouse."""

    def __init__(self, dev: str):
        self.dev = dev
        try:
            self._fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError:
            raise RuntimeError(
                f"Permission denied accessing {dev}. Add your user to the 'input' "
                f"group or install the udev rule (see README).") from None
        except OSError as e:
            raise RuntimeError(f"Cannot open {dev}: {e}") from None

    def close(self) -> None:
        os.close(self._fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _drain(self) -> None:
        for _ in range(20):
            try:
                os.read(self._fd, 32)
            except BlockingIOError:
                return

    def command(self, cmd: int, data: bytes = b"", attempts: int = 3,
                timeout: float = 1.0) -> bytes | None:
        """Send a command and return the matching response, or None on failure.

        Stale responses (echo of a previous command) are discarded; status 1/3
        (device busy) is retried.
        """
        packet = build_packet(cmd, data)
        for _ in range(attempts):
            self._drain()
            try:
                os.write(self._fd, packet)
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    try:
                        response = os.read(self._fd, 32)
                    except BlockingIOError:
                        time.sleep(0.01)
                        continue
                    if len(response) < 32:
                        continue  # short/empty read - keep waiting
                    if response[0] != cmd:
                        continue
                    if checksum(response) != response[31]:
                        continue  # corrupted response - keep waiting
                    status = response[1]
                    if status == 0:
                        return response
                    if status in (1, 3):
                        break  # busy - retry the whole exchange
                    return None
            except OSError:
                return None  # device unplugged / disappeared
            time.sleep(0.3)
        return None

    # --- commands ---

    def get_device_info(self):
        """cmd 0x30. Returns dict(psd, charge, battery, online) or None.

        Response offsets (from response[0]): [4..7]=PSD, [12]=charging status,
        [13]=battery %, [14]=online flag. Bytes [8..11] are unknown/reserved.
        """
        response = self.command(CMD_GET_INFO)
        if response is None:
            return None
        return {
            "psd": bytes(response[4:8]).decode("latin1", "replace"),
            "charge": response[12],
            "battery": response[13],
            "online": response[14],
        }

    def get_dpi(self):
        """cmd 0x13. Returns (current_level, [stage indices]) or None."""
        response = self.command(CMD_GET_DPI)
        if response is None:
            return None
        header = response[4]
        level = header >> 4
        count = min(header & 0x0F, 6)
        indices = [int.from_bytes(response[5 + 4 * i:9 + 4 * i], "little")
                   for i in range(count)]
        return level, indices

    def set_polling_rate(self, hz: int) -> bool:
        """cmd 0x02. Returns True on success."""
        if hz not in POLLING_RATE_MAP:
            raise ValueError(f"Unsupported polling rate: {hz} Hz")
        return self.command(CMD_SET_RATE, bytes([POLLING_RATE_MAP[hz]])) is not None

    def set_dpi(self, stages: list[int], current_level: int = 0) -> bool:
        """cmd 0x03. stages: DPI values (50..12000, step 50 or 100 in range 2)."""
        if not 1 <= len(stages) <= 6:
            raise ValueError(f"Need 1..6 DPI stages, got {len(stages)}")
        if not 0 <= current_level < len(stages):
            raise ValueError(f"Invalid current level {current_level} "
                             f"(must be 0..{len(stages) - 1})")
        indices = [dpi_value_to_index(dpi) for dpi in stages]
        data = bytearray(_MAX_PAYLOAD)
        data[1] = ((current_level & 0x0F) << 4) | (len(indices) & 0x0F)
        for i, index in enumerate(indices):
            struct.pack_into("<I", data, 2 + 4 * i, index)
        return self.command(CMD_SET_DPI, bytes(data)) is not None

    def set_sleep(self, minutes: int, wake_on_move: bool = True) -> bool:
        """cmd 0x07. Set the wireless sleep time (minutes).

        wake_on_move: whether the mouse wakes from movement (UI checkbox, 0/1).
        Light-off and debounce keep the official software's values (0 / 8 ms).
        """
        if not 3 <= minutes <= 10:
            raise ValueError(f"Sleep time out of range (3..10 minutes): {minutes}")
        data = bytes([minutes, 1 if wake_on_move else 0, 0, 8])
        return self.command(CMD_SET_WIRELESS, data) is not None

    def reset(self) -> bool:
        """cmd 0x0f. Reset all settings to factory defaults."""
        return self.command(0x0F, bytes([0xFF])) is not None


def event_devices_for_hidraw(hidraw: str) -> list[str]:
    """Input event devices (REL_X + REL_Y) belonging to the same USB device as hidraw."""
    try:
        node = os.path.realpath(f"/sys/class/hidraw/{Path(hidraw).name}/device")
    except OSError:
        return []
    usb_root: Path | None = None
    d = Path(node)
    while d != d.parent:
        if (d / "idVendor").exists():
            usb_root = d
            break
        d = d.parent
    if usb_root is None:
        return []
    result = []
    for root, _dirs, files in os.walk(usb_root, followlinks=False):
        if Path(root).name.startswith("event"):
            rel = Path(root).parent / "capabilities" / "rel"
            try:
                bits = int(rel.read_text().strip(), 16)
            except (OSError, ValueError):
                continue
            if bits & 0x03 == 0x03:  # REL_X + REL_Y
                result.append(f"/dev/input/{Path(root).name}")
    return sorted(result, key=lambda path: int(Path(path).name[len("event"):]))


# --- CLI ---


def _interface_responds(dev: str) -> bool:
    """Check whether a config interface answers a query (mouse awake and linked)."""
    try:
        with Device(dev) as device:
            return device.command(CMD_GET_INFO, attempts=1, timeout=0.5) is not None
    except RuntimeError:
        return False


def pick_device(args) -> str:
    if args.dev:
        return args.dev
    ifs = interfaces()
    if not ifs:
        print("ERROR: No SC580 device found! Please connect the mouse or specify --dev.",
              file=sys.stderr)
        sys.exit(1)
    if len(ifs) == 1:
        return ifs[0][0]
    dongles = [d for d, kind in ifs if kind == "usb_dongle"]
    others = [(d, kind) for d, kind in ifs if kind != "usb_dongle"]
    if len(dongles) == 1 and others and not _interface_responds(dongles[0]):
        print(f"NOTE: dongle {dongles[0]} is asleep (mouse on USB?) - using {others[0][0]}.",
              file=sys.stderr)
        return others[0][0]
    print("Multiple SC580 connections found:")
    for i, (dev, kind) in enumerate(ifs):
        print(f"  [{i}] {dev} ({kind})")
    while True:
        try:
            choice = input("Select device: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("No device selected. Use --dev to specify one.", file=sys.stderr)
            sys.exit(1)
        try:
            index = int(choice)
        except ValueError:
            print("Invalid selection.", file=sys.stderr)
            continue
        if 0 <= index < len(ifs):
            return ifs[index][0]
        print("Invalid selection.", file=sys.stderr)


def cmd_list(_args) -> int:
    ifs = interfaces()
    if not ifs:
        print("No SC580 devices found.")
        return 0
    print("Found SC580 devices:")
    for dev, kind in ifs:
        print(f"  - {dev} {kind}")
    return 0


_CHARGE_LABELS = {
    0: "not charging",
    1: "charging",
    2: "full",
}

_BATTERY_BARS = 4


def _battery_bar(percent: int) -> str:
    percent = max(0, min(percent, 100))
    filled = round(percent / 100 * _BATTERY_BARS)
    return "\u2588" * filled + "\u2591" * (_BATTERY_BARS - filled)


def cmd_get_info(args) -> int:
    with Device(pick_device(args)) as dev:
        info = dev.get_device_info()
        if info is None:
            print("ERROR: No response (mouse asleep or not connected?)", file=sys.stderr)
            return 1
        print(f"PSD:      {info['psd']}")
        print(f"Charge:   {_CHARGE_LABELS.get(info['charge'], info['charge'])}")
        print(f"Battery:  {_battery_bar(info['battery'])} {info['battery']}%")
        print(f"Online:   {info['online']}")
    return 0


def cmd_get_dpi(args) -> int:
    with Device(pick_device(args)) as dev:
        result = dev.get_dpi()
        if result is None:
            print("ERROR: No response (mouse asleep or not connected?)", file=sys.stderr)
            return 1
        level, indices = result
        values = [dpi_index_to_value(i) for i in indices]
        print(f"Current level: {level}")
        print(f"Stages ({len(values)}):")
        for i, (index, dpi) in enumerate(zip(indices, values)):
            mark = " *" if i == level else ""
            print(f"  [{i}] index=0x{index:02x} = {dpi} DPI{mark}")
    return 0


def cmd_set_rate(args) -> int:
    with Device(pick_device(args)) as dev:
        if not dev.set_polling_rate(args.value):
            print("ERROR: Failed to set polling rate (no response). Mouse asleep?",
                  file=sys.stderr)
            return 1
        print(f"Polling rate set to {args.value} Hz.")
    return 0


def cmd_set_dpi(args) -> int:
    with Device(pick_device(args)) as dev:
        try:
            ok = dev.set_dpi(args.stages, args.current)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if not ok:
            print("ERROR: Failed to set DPI (no response). Mouse asleep?", file=sys.stderr)
            return 1
        print(f"DPI stages set: {args.stages} (current level {args.current}).")
    return 0


def cmd_set_sleep(args) -> int:
    with Device(pick_device(args)) as dev:
        try:
            ok = dev.set_sleep(args.minutes, wake_on_move=not args.no_wake_on_move)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if not ok:
            print("ERROR: Failed to set sleep time (no response). Mouse asleep?",
                  file=sys.stderr)
            return 1
        wake = "off" if args.no_wake_on_move else "on"
        print(f"Sleep time set to {args.minutes} minutes (wake on move: {wake}).")
    return 0


def cmd_reset(args) -> int:
    if not args.yes:
        print("WARNING: this resets ALL settings to factory defaults.", file=sys.stderr)
        try:
            answer = input('Type "yes" to continue: ').strip()
        except (EOFError, KeyboardInterrupt):
            print("Reset cancelled.", file=sys.stderr)
            return 1
        if answer.lower() != "yes":
            print("Reset cancelled.", file=sys.stderr)
            return 1
    with Device(pick_device(args)) as dev:
        if not dev.reset():
            print("ERROR: Failed to reset (no response). Mouse asleep?", file=sys.stderr)
            return 1
        print("Device reset to factory defaults.")
    return 0


_EVDEV_FORMAT = "llHHI"
_EVDEV_SIZE = struct.calcsize(_EVDEV_FORMAT)
_EV_SYN = 0
_SYN_REPORT = 0


def cmd_monitor_rate(args) -> int:
    dev = args.event
    if not dev:
        hidraw = pick_device(args)
        event_devs = event_devices_for_hidraw(hidraw)
        if not event_devs:
            print(f"ERROR: no mouse input device found for {hidraw}!", file=sys.stderr)
            return 1
        dev = event_devs[0]
        if len(event_devs) > 1:
            print(f"NOTE: {len(event_devs)} mouse interfaces for {hidraw}, using {dev}")

    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as e:
        print(f"ERROR: cannot open {dev}: {e}", file=sys.stderr)
        return 1

    window_seconds = args.window
    print(f"Polling rate monitor on {dev} - move the mouse (Ctrl+C to stop)")

    last_syn = None
    samples: deque[tuple[float, int]] = deque()  # (monotonic time, hz)
    start = time.monotonic()
    last_update = 0.0
    last_activity = time.monotonic()
    try:
        while True:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if fd in ready:
                try:
                    data = os.read(fd, _EVDEV_SIZE * 64)
                except BlockingIOError:
                    data = b""
                for i in range(0, len(data) - _EVDEV_SIZE + 1, _EVDEV_SIZE):
                    sec, usec, etype, code, _value = struct.unpack_from(
                        _EVDEV_FORMAT, data, i)
                    if etype == _EV_SYN and code == _SYN_REPORT:
                        now_us = sec * 1_000_000 + usec
                        if last_syn is not None and now_us > last_syn:
                            interval = now_us - last_syn
                            # intervals > 10 ms are pauses, not rate samples
                            if interval <= 10_000:
                                samples.append((time.monotonic(),
                                                round(1_000_000 / interval)))
                            last_activity = time.monotonic()
                        last_syn = now_us
            now = time.monotonic()
            if now - last_update >= 0.1:
                while samples and now - samples[0][0] > window_seconds:
                    samples.popleft()
                if samples:
                    current = samples[-1][1]
                    high = max(hz for _, hz in samples)
                    avg = round(sum(hz for _, hz in samples) / len(samples))
                    line = (f"\r[{now - start:6.1f}s] current={current:4d} Hz  "
                            f"max={high:4d} avg={avg:4d}  ({window_seconds:.0f}s window)")
                    idle = now - last_activity
                    if idle > 2.0:
                        line += f"  (idle {idle:.0f}s - mouse asleep?)"
                    sys.stdout.write(line + "   ")
                    sys.stdout.flush()
                last_update = now
    except KeyboardInterrupt:
        print()
    finally:
        os.close(fd)

    if samples:
        hzs = [hz for _, hz in samples]
        print(f"Summary: max={max(hzs)} avg={round(sum(hzs) / len(hzs))} Hz "
              f"({len(samples)} reports, last {window_seconds:.0f}s)")
    else:
        print("No movement detected.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sc580", description="AULA SC580 Mouse Configuration CLI")
    parser.add_argument("--dev", type=str,
                        help="Path to hidraw device (e.g. /dev/hidraw2)")
    parser.add_argument("--list", action="store_true",
                        help="List available SC580 hidraw devices and exit")

    sub = parser.add_subparsers(dest="command", help="Command to execute")

    p_get = sub.add_parser("get", help="Read mouse state")
    get_sub = p_get.add_subparsers(dest="property", required=True)
    get_sub.add_parser("info", help="Show device info and battery level")
    get_sub.add_parser("dpi", help="Show current DPI stages and level")

    p_set = sub.add_parser("set", help="Set mouse properties")
    set_sub = p_set.add_subparsers(dest="property", required=True)

    p_rate = set_sub.add_parser("polling-rate", help="Set the mouse polling rate")
    p_rate.add_argument("value", type=int, choices=POLLING_RATE_MAP.keys(),
                        help="Target polling rate in Hz (125, 250, 500 or 1000)")

    p_dpi = set_sub.add_parser("dpi", help="Set DPI stages")
    p_dpi.add_argument("stages", type=int, nargs="+",
                       help="DPI values, 1..6 stages (50..12000)")
    p_dpi.add_argument("--current", type=int, default=0,
                       help="Current (active) stage index, 0-based (default 0)")

    p_sleep = set_sub.add_parser("sleep", help="Set the wireless sleep time")
    p_sleep.add_argument("minutes", type=int,
                         help="Sleep time in minutes (3..10)")
    p_sleep.add_argument("--no-wake-on-move", action="store_true",
                         help="Disable waking from movement (default: enabled)")

    p_reset = sub.add_parser("reset", help="Reset all settings to factory defaults")
    p_reset.add_argument("-y", "--yes", action="store_true",
                         help="Skip the confirmation prompt")

    p_mon = sub.add_parser("monitor", help="Monitor the mouse in real time")
    mon_sub = p_mon.add_subparsers(dest="property", required=True)

    p_rate = mon_sub.add_parser("rate", help="Show the live polling rate")
    p_rate.add_argument("--dev", default=argparse.SUPPRESS,
                        help="Hidraw device to scan the input event device from "
                             "(e.g. /dev/hidraw14)")
    p_rate.add_argument("--event", type=str,
                        help="Input event device (e.g. /dev/input/event4)")
    p_rate.add_argument("--window", type=float, default=3.0,
                        help="Average window in seconds (default 3.0)")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.list:
        return cmd_list(args)

    if not args.command:
        parser.print_help()
        return 1

    handlers = {
        ("get", "info"): cmd_get_info,
        ("get", "dpi"): cmd_get_dpi,
        ("set", "polling-rate"): cmd_set_rate,
        ("set", "dpi"): cmd_set_dpi,
        ("set", "sleep"): cmd_set_sleep,
        ("monitor", "rate"): cmd_monitor_rate,
    }
    if args.command == "reset":
        return cmd_reset(args)
    handler = handlers.get((args.command, args.property))
    if handler is None:
        parser.print_help()
        return 1
    try:
        return handler(args)
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
