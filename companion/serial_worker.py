"""Single-owner USB CDC serial worker for all companion/device traffic."""

import json
import logging
import math
import queue
import threading
import time

import serial
from serial.tools import list_ports

from .collectors.sysmon import SysmonCollector

ESP32_S3_VID = 0x303A
ESP32_S3_PID = 0x1001
BAUD_RATE = 115200
DEFAULT_RX_BUFFER = 8192
RECONNECT_SECONDS = 2.0
SERIAL_SETTLE_SECONDS = 0.150
INFO_TIMEOUT_SECONDS = 2.0
INFO_RETRIES = 1
TELEMETRY_INTERVAL_SECONDS = 2.0
TIME_SYNC_INTERVAL_SECONDS = 900.0
SERIAL_TIMEOUT_SECONDS = 0.1


def find_esp32_port() -> str | None:
    for port in list_ports.comports():
        if port.vid == ESP32_S3_VID and port.pid == ESP32_S3_PID:
            return port.device
    return None


class SerialWorker(threading.Thread):
    """Own the serial handle and serialize all control and telemetry frames."""

    def __init__(
        self,
        port: str | None = None,
        *,
        outbound_queue: queue.Queue | None = None,
        collector: SysmonCollector | None = None,
        telemetry_interval: float = TELEMETRY_INTERVAL_SECONDS,
    ) -> None:
        super().__init__(name="SerialWorker", daemon=True)
        if not math.isfinite(telemetry_interval) or telemetry_interval <= 0:
            raise ValueError("telemetry_interval must be a positive finite number")
        self.port = port
        self.telemetry_interval = telemetry_interval
        self.outbound_queue = outbound_queue or queue.Queue()
        self.collector = collector or SysmonCollector()
        self._stop_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._port_released = threading.Event()
        self._port_released.set()
        self._status_lock = threading.Lock()
        self._state = {
            "connected": False,
            "port": port,
            "fw": None,
            "schema": None,
            "profile": None,
            "last_message": "",
        }
        self._paused = False
        self._provisioning_active = False
        self._device_info: dict = {}

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    def enqueue_control(self, payload: dict) -> None:
        """Queue a UI command; the worker is the only serial writer."""
        if not isinstance(payload, dict):
            raise TypeError("serial control payload must be a dict")
        if payload.get("type") == "provision":
            self.set_provisioning_active(True)
        self.outbound_queue.put(payload)

    def set_paused(self, paused: bool) -> None:
        with self._status_lock:
            self._paused = paused
            if paused:
                self._resume_event.clear()
            else:
                self._resume_event.set()

    def wait_port_released(self, timeout: float = 2.0) -> bool:
        """Wait until the serial worker has closed its current port handle."""
        return self._port_released.wait(timeout)

    def _is_paused(self) -> bool:
        with self._status_lock:
            return self._paused

    def set_provisioning_active(self, active: bool) -> None:
        with self._status_lock:
            self._provisioning_active = active

    def get_status(self) -> dict:
        with self._status_lock:
            return {
                "connected": self._state["connected"],
                "port": self._state["port"],
                "fw": self._state["fw"],
                "schema": self._state["schema"],
                "profile": self._state["profile"],
                "last_message": self._state["last_message"],
            }

    def _set_last_message(self, message: str) -> None:
        with self._status_lock:
            self._state["last_message"] = message

    def _set_connected(self, connected: bool, port: str | None = None) -> None:
        with self._status_lock:
            self._state["connected"] = connected
            self._state["port"] = port

    def _set_device_info(self, info: dict) -> None:
        with self._status_lock:
            self._device_info = info
            self._state["fw"] = info.get("fw", info.get("version"))
            self._state["schema"] = info.get("schema")
            self._state["profile"] = info.get("profile")

    def _open_serial(self, port_name: str):
        device = serial.Serial(
            port=None,
            baudrate=BAUD_RATE,
            timeout=SERIAL_TIMEOUT_SECONDS,
            dsrdtr=False,
            rtscts=False,
        )
        device.dtr = False
        device.rts = False
        device.port = port_name
        device.open()
        return device

    @staticmethod
    def _encode_frame(payload: dict) -> bytes:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        ) + b"\n"

    def _send_frame(self, device, payload: dict) -> None:
        device.write(self._encode_frame(payload))
        device.flush()
        frame_type = payload.get("type", "command")
        logging.debug("Sent serial frame type=%s", frame_type)

    def _read_line(self, device) -> dict | None:
        raw_line = device.readline()
        if not raw_line:
            return None
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            return None
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            return None
        if isinstance(response, dict):
            self._set_last_message(json.dumps(response, separators=(",", ":")))
            return response
        return None

    def _read_device_info(self, device) -> dict:
        device.reset_input_buffer()
        for _ in range(INFO_RETRIES + 1):
            if self._stop_event.is_set() or self._is_paused():
                break
            self._send_raw(device, b"info\n", "info")
            deadline = time.monotonic() + INFO_TIMEOUT_SECONDS
            while (
                not self._stop_event.is_set()
                and not self._is_paused()
                and time.monotonic() < deadline
            ):
                response = self._read_line(device)
                if self._is_device_info(response):
                    if "fw" not in response and "version" in response:
                        response["fw"] = response["version"]
                    return response
        return {}

    @staticmethod
    def _is_device_info(response: dict | None) -> bool:
        if response is None:
            return False
        firmware = response.get("fw", response.get("version"))
        return (
            isinstance(firmware, str)
            and bool(firmware.strip())
            and firmware.strip().lower() != "unknown"
            and type(response.get("schema")) is int
            and isinstance(response.get("profile"), str)
            and bool(response["profile"].strip())
        )

    @staticmethod
    def _send_raw(device, payload: bytes, description: str) -> None:
        device.write(payload)
        device.flush()
        logging.debug("Sent serial request type=%s", description)

    def _apply_device_rx_limit(self, payload: dict) -> None:
        info_rx_buf = self._device_info.get("rx_buf", DEFAULT_RX_BUFFER)
        rx_buf = (
            info_rx_buf
            if type(info_rx_buf) is int and info_rx_buf > 0
            else DEFAULT_RX_BUFFER
        )
        encoded = self._encode_frame(payload)
        if len(encoded) > rx_buf:
            raise ValueError(
                f"serial frame is {len(encoded)} bytes, exceeding rx_buf of {rx_buf}"
            )

    def _process_queued(self, device, timeout: float) -> None:
        try:
            payload = self.outbound_queue.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return
        if not isinstance(payload, dict):
            self._set_last_message("Rejected non-object serial command")
            return
        try:
            self._apply_device_rx_limit(payload)
        except ValueError as exc:
            self._set_last_message(str(exc))
            return
        self._send_frame(device, payload)

    def _run_connected(self, device) -> None:
        self._stop_event.wait(SERIAL_SETTLE_SECONDS)
        if self._stop_event.is_set() or self._is_paused():
            return
        self._send_frame(
            device, {"type": "time_sync", "epoch": int(time.time())}
        )
        self._last_time_sync = time.monotonic()
        info = self._read_device_info(device)
        self._set_device_info(info)

        next_telemetry = time.monotonic()
        while not self._stop_event.is_set():
            if self._is_paused():
                break
            response = self._read_line(device)
            if response is not None:
                self._handle_response(response)

            now = time.monotonic()
            if now - self._last_time_sync >= TIME_SYNC_INTERVAL_SECONDS:
                self.outbound_queue.put(
                    {"type": "time_sync", "epoch": int(time.time())}
                )
                self._last_time_sync = now

            self._process_queued(device, 0)
            if now >= next_telemetry:
                with self._status_lock:
                    should_collect = not self._paused and not self._provisioning_active
                if should_collect:
                    self._send_frame(device, self.collector.collect())
                next_telemetry += self.telemetry_interval
                if next_telemetry <= now:
                    missed = int((now - next_telemetry) // self.telemetry_interval) + 1
                    next_telemetry += missed * self.telemetry_interval

            wait = min(
                SERIAL_TIMEOUT_SECONDS,
                max(0.0, next_telemetry - time.monotonic()),
            )
            self._process_queued(device, wait)

    def _handle_response(self, response: dict) -> None:
        if "err" in response:
            self._set_last_message(str(response["err"]))
        elif "ok" in response or "ota" in response:
            result = str(response.get("ok", response.get("ota", "")))
            self._set_last_message(result)
            if result == "provisioned":
                self.set_provisioning_active(False)

    def run(self) -> None:
        while not self._stop_event.is_set():
            if self._is_paused():
                self._resume_event.wait()
                continue

            device = None
            try:
                port_name = self.port or find_esp32_port()
                if not port_name:
                    raise serial.SerialException("ESP32-S3 serial port not found")
                with self._status_lock:
                    if self._paused:
                        continue
                    self._port_released.clear()
                    device = self._open_serial(port_name)
                self._set_connected(True, port_name)
                self._run_connected(device)
            except (serial.SerialException, OSError, ValueError) as exc:
                self._set_last_message(str(exc))
                logging.warning("Serial worker reconnecting: %s", exc)
            finally:
                self._set_connected(False, self.port)
                close_succeeded = device is None
                if device is not None:
                    if device.is_open:
                        device.close()
                    close_succeeded = not device.is_open
                if close_succeeded:
                    self._port_released.set()
            self._stop_event.wait(RECONNECT_SECONDS)
