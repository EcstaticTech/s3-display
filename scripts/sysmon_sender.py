import argparse
import json
import logging
import subprocess
import sys
import time

import psutil
import serial
from serial.tools import list_ports

ESP32_S3_VID = 0x303A
ESP32_S3_PID = 0x1001
TIME_SYNC_INTERVAL = 900
SERIAL_SETTLE_DELAY = 0.15
INFO_TIMEOUT = 0.5
DEFAULT_RX_BUFFER = 8192
MIN_COMPATIBLE_RX_BUFFER = 4096


def find_esp32_port() -> str | None:
    for p in list_ports.comports():
        if p.vid == ESP32_S3_VID and p.pid == ESP32_S3_PID:
            return p.device
    return None


def read_nvidia_gpu() -> tuple[str, str]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            text=True,
        ).strip()
        first_line = out.splitlines()[0]
        util, temp = [x.strip() for x in first_line.split(",")]
        return f"{util} %", f"{temp} C"
    except Exception:
        return "N/A", "N/A"


def wait_for_ack(ser: serial.Serial, expected: str) -> bool:
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        line = ser.readline().decode("utf-8", errors="replace").strip()
        if not line:
            continue
        print("Device:", line)
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            continue
        if response.get("ok") == expected:
            return True
        if "err" in response:
            return False

    print(f"Error: device did not acknowledge {expected}.", file=sys.stderr)
    return False


def send_provision(ser: serial.Serial, args: argparse.Namespace) -> bool:
    payload: dict = {"type": "provision", "reboot": not args.no_reboot}
    if args.ssid:
        payload["ssid"] = args.ssid
        payload["pass"] = args.password or ""
    if args.ota_url:
        payload["ota_url"] = args.ota_url
    if args.kuma_push:
        payload["kuma_push"] = args.kuma_push

    ser.write((json.dumps(payload) + "\n").encode("utf-8"))
    ser.flush()
    return wait_for_ack(ser, "provisioned")


def send_wipe_nvs(ser: serial.Serial) -> bool:
    payload = {"type": "wipe_nvs"}
    ser.write((json.dumps(payload) + "\n").encode("utf-8"))
    ser.flush()
    return wait_for_ack(ser, "nvs_wiped")


def send_time_sync(ser: serial.Serial) -> None:
    payload = {"type": "time_sync", "epoch": int(time.time())}
    ser.write((json.dumps(payload) + "\n").encode("utf-8"))
    ser.flush()


def read_device_info(ser: serial.Serial) -> dict | None:
    ser.write(b"info\n")
    ser.flush()

    deadline = time.monotonic() + INFO_TIMEOUT
    original_timeout = ser.timeout
    try:
        while time.monotonic() < deadline:
            ser.timeout = max(0, deadline - time.monotonic())
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                response = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(response, dict) and any(
                key in response for key in ("fw", "profile", "schema", "active_card")
            ):
                return response
    finally:
        ser.timeout = original_timeout
    return None


def report_device_info(info: dict | None) -> int:
    if info is None:
        logging.warning(
            "Device did not respond to info within %.0f ms; assuming rx_buf=%d",
            INFO_TIMEOUT * 1000,
            DEFAULT_RX_BUFFER,
        )
        return DEFAULT_RX_BUFFER

    print(
        "Connected device: "
        f"fw={info.get('fw', 'unknown')}, "
        f"profile={info.get('profile', 'unknown')}, "
        f"schema={info.get('schema', 'unknown')}, "
        f"active_card={info.get('active_card', 'unknown')}"
    )
    schema = info.get("schema")
    if type(schema) is not int or schema != 1:
        logging.warning("Device schema is %r; this sender expects schema 1", schema)

    rx_buf = info.get("rx_buf", DEFAULT_RX_BUFFER)
    if type(rx_buf) is not int or rx_buf < 0:
        raise ValueError(f"Device reported an invalid rx_buf value: {rx_buf!r}")
    if rx_buf < MIN_COMPATIBLE_RX_BUFFER:
        logging.warning(
            "Device rx_buf is %d bytes; deck pushes require at least %d bytes",
            rx_buf,
            MIN_COMPATIBLE_RX_BUFFER,
        )
    return rx_buf


def load_deck(path: str) -> list:
    with open(path, encoding="utf-8") as deck_file:
        document = json.load(deck_file)

    if isinstance(document, dict):
        cards = document.get("cards")
    elif isinstance(document, list):
        cards = document
    else:
        cards = None
    if not isinstance(cards, list):
        raise ValueError("deck must be a card array or an object containing a 'cards' array")
    return cards


def serialize_cards_update(cards: list, rx_buf: int) -> bytes:
    payload = json.dumps(
        {"type": "cards_update", "cards": cards},
        separators=(",", ":"),
    ).encode("utf-8") + b"\n"
    if len(payload) > rx_buf:
        raise ValueError(
            f"deck update is {len(payload)} bytes, exceeding device rx_buf of {rx_buf} bytes"
        )
    return payload


def send_cards_update(ser: serial.Serial, cards: list, rx_buf: int) -> bool:
    payload = serialize_cards_update(cards, rx_buf)
    ser.write(payload)
    ser.flush()
    return wait_for_ack(ser, "cards_updated")


def stream_telemetry(
    ser: serial.Serial,
    interval: float,
    select_card: bool,
    initial_sync_time: float,
) -> None:
    last_time_sync = initial_sync_time
    if select_card:
        cmd = {"type": "cmd", "action": "select", "id": "sysmon"}
        ser.write((json.dumps(cmd) + "\n").encode("utf-8"))
        ser.flush()

    psutil.cpu_percent(interval=None)  # Prime non-blocking CPU counter
    print(f"Streaming desktop telemetry to {ser.port} every {interval}s (Ctrl+C to stop)...")

    next_frame = time.monotonic()
    while True:
        now = time.monotonic()
        if now - last_time_sync >= TIME_SYNC_INTERVAL:
            send_time_sync(ser)
            last_time_sync = time.monotonic()

        cpu = round(psutil.cpu_percent(interval=None))
        ram = round(psutil.virtual_memory().percent)
        gpu_load, gpu_temp = read_nvidia_gpu()

        frame = {
            "type": "telemetry",
            "card": "sysmon",
            "items": [
                {"k": "CPU Load", "v": f"{cpu} %"},
                {"k": "RAM Used", "v": f"{ram} %"},
                {"k": "GPU Load", "v": gpu_load},
                {"k": "GPU Temp", "v": gpu_temp},
            ],
        }
        ser.write((json.dumps(frame) + "\n").encode("utf-8"))
        ser.flush()

        next_frame += interval
        delay = next_frame - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            missed_frames = int(-delay // interval) + 1
            next_frame += missed_frames * interval


def main() -> None:
    parser = argparse.ArgumentParser(description="ronlab-display USB serial telemetry & NVS provisioner")
    parser.add_argument("--port", help="Serial port (e.g. COM3). Auto-detects ESP32-S3 if omitted.")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--interval", type=float, default=2.0, help="Telemetry push interval in whole seconds (minimum 1)")
    parser.add_argument("--select", action="store_true", help="Switch display to sysmon card on start")
    parser.add_argument("--push-deck", metavar="PATH", help="Push a local cards JSON deck, then exit")
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Continue into telemetry streaming after --push-deck",
    )

    # Provisioning options
    provision_mode = parser.add_mutually_exclusive_group()
    provision_mode.add_argument("--provision", action="store_true", help="Write Wi-Fi / URL settings to NVS and exit")
    provision_mode.add_argument("--wipe-nvs", action="store_true", help="Erase saved NVS settings and reboot")
    parser.add_argument("--ssid", help="2.4 GHz Wi-Fi SSID")
    parser.add_argument("--password", help="Wi-Fi password")
    parser.add_argument("--ota-url", help="OTA manifest.json URL")
    parser.add_argument("--kuma-push", help="Uptime Kuma Push monitor URL")
    parser.add_argument("--no-reboot", action="store_true", help="Do not reboot after provisioning")
    args = parser.parse_args()

    if args.interval < 1 or not args.interval.is_integer():
        parser.error("--interval must be a whole number of seconds and at least 1")
    if args.password and not args.ssid:
        parser.error("--password requires --ssid")
    has_settings = any((args.ssid, args.password, args.ota_url, args.kuma_push))
    if args.provision and not has_settings:
        parser.error("--provision requires at least one setting")
    if has_settings and not args.provision:
        parser.error("provisioning settings require --provision")
    if args.no_reboot and not args.provision:
        parser.error("--no-reboot requires --provision")
    if args.stream and not args.push_deck:
        parser.error("--stream requires --push-deck")
    if args.push_deck and (args.provision or args.wipe_nvs):
        parser.error("--push-deck cannot be combined with --provision or --wipe-nvs")

    deck_cards = None
    if args.push_deck:
        try:
            deck_cards = load_deck(args.push_deck)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            parser.error(f"could not load deck: {exc}")

    port = args.port or find_esp32_port()
    if not port:
        print("Error: Could not find ESP32-S3 USB CDC device. Specify --port COMx.", file=sys.stderr)
        sys.exit(1)

    ser = serial.Serial(
        port=None,
        baudrate=args.baud,
        timeout=1,
        dsrdtr=False,
        rtscts=False,
    )
    ser.dtr = False
    ser.rts = False
    ser.port = port
    ser.open()

    with ser:
        time.sleep(SERIAL_SETTLE_DELAY)
        send_time_sync(ser)
        initial_sync_time = time.monotonic()
        try:
            rx_buf = report_device_info(read_device_info(ser))
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        if args.provision:
            if not send_provision(ser, args):
                sys.exit(1)
        elif args.wipe_nvs:
            if not send_wipe_nvs(ser):
                sys.exit(1)
        else:
            if deck_cards is not None:
                try:
                    deck_updated = send_cards_update(ser, deck_cards, rx_buf)
                except ValueError as exc:
                    print(f"Error: {exc}", file=sys.stderr)
                    sys.exit(1)
                if not deck_updated:
                    sys.exit(1)
                if not args.stream:
                    return
            stream_telemetry(ser, args.interval, args.select, initial_sync_time)


if __name__ == "__main__":
    main()