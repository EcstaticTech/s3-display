import json
import logging
import os
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from companion.deck_watcher import DeckWatcher, load_deck
from companion import serial_worker
from companion.serial_worker import SerialWorker
from companion.tray_app import TrayApp


class DeckWatcherTests(unittest.TestCase):
    def test_file_modification_refreshes_read_only_card_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            deck_path = os.path.join(temp_dir, "deck.json")
            with open(deck_path, "w", encoding="utf-8") as deck_file:
                json.dump(
                    {"cards": [{"id": "sysmon", "title": "Desktop"}]},
                    deck_file,
                )

            loaded_cards = []
            watcher = DeckWatcher(deck_path, on_deck_loaded=loaded_cards.append)
            self.assertTrue(watcher.check_once())
            self.assertEqual(
                loaded_cards[-1],
                [{"id": "sysmon", "title": "Desktop"}],
            )

            with open(deck_path, "w", encoding="utf-8") as deck_file:
                json.dump(
                    {"cards": [{"id": "sysmon", "title": "Updated"}]},
                    deck_file,
                    indent=2,
                )
            os.utime(deck_path, ns=(time.time_ns(), time.time_ns() + 2_000_000_000))

            self.assertTrue(watcher.check_once())
            self.assertEqual(loaded_cards[-1][0]["title"], "Updated")
            self.assertEqual(len(loaded_cards), 2)

    def test_debounces_atomic_replacement_and_retries_transient_read_failures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            deck_path = os.path.join(temp_dir, "deck.json")
            replacement_path = os.path.join(temp_dir, "deck.json.tmp")
            with open(deck_path, "w", encoding="utf-8") as deck_file:
                json.dump({"cards": [{"id": "before"}]}, deck_file)

            loaded_cards = []
            watcher = DeckWatcher(deck_path, on_deck_loaded=loaded_cards.append)
            self.assertTrue(watcher.check_once())

            with open(replacement_path, "w", encoding="utf-8") as deck_file:
                json.dump({"cards": [{"id": "after"}]}, deck_file)
            os.utime(deck_path, ns=(time.time_ns(), time.time_ns() + 2_000_000_000))

            original_load_deck = load_deck
            transient_errors = [
                json.JSONDecodeError("partial atomic save", "", 0),
                PermissionError("file is being replaced"),
            ]

            def load_with_transient_failures(path):
                if transient_errors:
                    raise transient_errors.pop(0)
                return original_load_deck(path)

            def settle_and_replace(delay):
                if delay == 0.2:
                    os.replace(replacement_path, deck_path)
                return False

            with mock.patch(
                "companion.deck_watcher.load_deck",
                side_effect=load_with_transient_failures,
            ) as load:
                with mock.patch.object(
                    watcher._stop_event, "wait", side_effect=settle_and_replace
                ) as wait:
                    self.assertTrue(watcher.check_once())

            self.assertEqual(wait.call_count, 3)
            self.assertEqual(load.call_count, 3)
            self.assertEqual(loaded_cards[-1][0]["id"], "after")
            self.assertFalse(watcher.check_once())

    def test_tray_switch_menu_uses_metadata_and_sends_only_select(self):
        class FakeWorker:
            def __init__(self):
                self.commands = []

            def enqueue_control(self, payload):
                self.commands.append(payload)

        app = TrayApp.__new__(TrayApp)
        app._state_lock = threading.RLock()
        app._cards = []
        app.serial_worker = FakeWorker()
        app._on_deck_loaded(
            [{"id": "flight", "title": "Aircraft"}, {"id": "sysmon"}]
        )

        entries = list(app._build_card_items())
        self.assertEqual(len(entries), 3)
        app._card_action(app._cards[0]["id"])(None, None)
        self.assertEqual(
            app.serial_worker.commands,
            [{"type": "cmd", "action": "select", "id": "flight"}],
        )

    def test_tray_watches_cards_file_and_deck_metadata_without_serial_push(self):
        class FakeWorker:
            def __init__(self):
                self.commands = []

            def enqueue_control(self, payload):
                self.commands.append(payload)

        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = os.path.join(temp_dir, "data")
            decks_dir = os.path.join(temp_dir, "decks")
            os.makedirs(data_dir)
            os.makedirs(decks_dir)
            cards_file = os.path.join(data_dir, "cards.json")
            deck_file = os.path.join(decks_dir, "portable.json")
            with open(cards_file, "w", encoding="utf-8") as file:
                json.dump({"cards": [{"id": "home", "title": "Home"}]}, file)
            with open(deck_file, "w", encoding="utf-8") as file:
                json.dump({"cards": [{"id": "flight", "title": "Aircraft"}]}, file)

            app = TrayApp.__new__(TrayApp)
            app.cards_file = Path(cards_file)
            app.decks_directory = Path(decks_dir)
            app._state_lock = threading.RLock()
            app._cards = []
            app.serial_worker = FakeWorker()
            watcher = app._new_deck_watcher()

            self.assertTrue(watcher.check_once())
            self.assertEqual(
                {card["id"] for card in app._cards},
                {"home", "flight"},
            )
            with open(cards_file, "w", encoding="utf-8") as file:
                json.dump(
                    {"cards": [{"id": "new-home", "title": "Updated Home"}]},
                    file,
                )
            os.utime(cards_file, ns=(time.time_ns(), time.time_ns() + 2_000_000_000))

            self.assertTrue(watcher.check_once())
            self.assertEqual(app._cards[0]["id"], "new-home")
            self.assertEqual(app._cards[0]["title"], "Updated Home")
            app._card_action("new-home")(None, None)
            self.assertEqual(
                app.serial_worker.commands,
                [{"type": "cmd", "action": "select", "id": "new-home"}],
            )


class FakeSerial:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.port = kwargs.get("port")
        self.dtr = True
        self.rts = True
        self.is_open = False
        self.writes = []
        self.responses = queue.Queue()
        self.responses.put(b'{"fw":"stale"}\n')
        self.input_buffer_resets = 0
        self.info_requests = 0
        self.suppress_info_responses = 0
        self.instances.append(self)

    def open(self):
        self.is_open = True

    def write(self, payload):
        self.writes.append((time.monotonic(), payload))
        if payload == b"info\n":
            self.info_requests += 1
            if self.info_requests <= self.suppress_info_responses:
                return len(payload)
            self.responses.put(b"ESP-IDF boot: rst:0x1 (POWERON_RESET)\n")
            self.responses.put(b"Starting firmware...\n")
            self.responses.put(
                b'{"fw":"0.2.1","schema":1,"profile":"homelab",'
                b'"active_card":"clock","rx_buf":8192}\n'
            )
        elif b'"type":"provision"' in payload:
            self.responses.put(b'{"ok":"provisioned"}\n')
        return len(payload)

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.input_buffer_resets += 1
        while not self.responses.empty():
            self.responses.get_nowait()

    def readline(self):
        try:
            return self.responses.get(timeout=self.kwargs["timeout"])
        except queue.Empty:
            return b""

    def close(self):
        self.is_open = False


class FakeCollector:
    def collect(self):
        return {
            "type": "telemetry",
            "card": "sysmon",
            "items": [{"k": "CPU Load", "v": "10 %"}],
        }


class SerialWorkerTests(unittest.TestCase):
    def setUp(self):
        FakeSerial.instances.clear()

    def test_reconnect_and_info_windows_match_two_second_cadence(self):
        self.assertEqual(serial_worker.RECONNECT_SECONDS, 2.0)
        self.assertEqual(serial_worker.INFO_TIMEOUT_SECONDS, 2.0)

    def test_device_info_uses_version_only_when_fw_is_absent(self):
        worker = SerialWorker("COM-test", collector=FakeCollector())

        worker._set_device_info({"version": "0.3.0"})
        self.assertEqual(worker.get_status()["fw"], "0.3.0")

        worker._set_device_info({"fw": None, "version": "0.3.1"})
        self.assertIsNone(worker.get_status()["fw"])

    def test_pausing_closes_port_and_wait_reports_release(self):
        worker = SerialWorker("COM-test", collector=FakeCollector())
        with mock.patch("companion.serial_worker.serial.Serial", FakeSerial):
            worker.start()
            deadline = time.monotonic() + 1
            while (
                not worker.get_status()["connected"]
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            self.assertTrue(worker.get_status()["connected"])
            device = FakeSerial.instances[0]

            worker.set_paused(True)
            self.assertTrue(worker.wait_port_released(timeout=1))
            self.assertFalse(device.is_open)
            worker.stop()
            worker.join(timeout=1)

    def test_device_info_retries_once_when_no_valid_response_arrives(self):
        worker = SerialWorker("COM-test", collector=FakeCollector())
        device = FakeSerial(timeout=0.001)
        device.suppress_info_responses = 1

        with mock.patch("companion.serial_worker.INFO_TIMEOUT_SECONDS", 0.01):
            info = worker._read_device_info(device)

        self.assertEqual(device.info_requests, 2)
        self.assertEqual(info["fw"], "0.2.1")

    def test_device_info_drains_boot_noise_rejects_unknown_and_parses_retry(self):
        class BootNoiseSerial(FakeSerial):
            def write(self, payload):
                self.writes.append((time.monotonic(), payload))
                if payload == b"info\n":
                    self.info_requests += 1
                    if self.info_requests == 1:
                        self.responses.put(b"ESP-IDF boot: rst:0x1\n")
                        self.responses.put(b"ets Jul 29 2019 12:21:46\n")
                        self.responses.put(
                            b'{"fw":"unknown","schema":1,"profile":"homelab"}\n'
                        )
                    else:
                        self.responses.put(
                            b'{"fw":"0.2.1","schema":1,"profile":"homelab",'
                            b'"active_card":"clock","rx_buf":8192}\n'
                        )
                return len(payload)

        worker = SerialWorker("COM-test", collector=FakeCollector())
        device = BootNoiseSerial(timeout=0.001)
        with mock.patch("companion.serial_worker.INFO_TIMEOUT_SECONDS", 0.02):
            info = worker._read_device_info(device)

        self.assertEqual(device.info_requests, 2)
        self.assertEqual(info["fw"], "0.2.1")
        self.assertEqual(info["schema"], 1)
        self.assertEqual(info["profile"], "homelab")

    def test_device_info_garbage_only_times_out_without_crashing(self):
        class GarbageSerial(FakeSerial):
            def write(self, payload):
                self.writes.append((time.monotonic(), payload))
                if payload == b"info\n":
                    self.info_requests += 1
                    self.responses.put(b"ROM boot output\n")
                    self.responses.put(b'{"fw":"unknown"}\n')
                return len(payload)

        worker = SerialWorker("COM-test", collector=FakeCollector())
        device = GarbageSerial(timeout=0.001)
        with mock.patch("companion.serial_worker.INFO_TIMEOUT_SECONDS", 0.01):
            self.assertEqual(worker._read_device_info(device), {})
        self.assertEqual(device.info_requests, 2)

    def test_handshake_cadence_control_queue_and_provision_redaction(self):
        outbound = queue.Queue()
        worker = SerialWorker(
            "COM-test",
            outbound_queue=outbound,
            collector=FakeCollector(),
        )
        with mock.patch("companion.serial_worker.serial.Serial", FakeSerial):
            with self.assertLogs("root", level=logging.DEBUG) as logs:
                worker.start()
                deadline = time.monotonic() + 1
                while (
                    not worker.get_status()["connected"]
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                self.assertTrue(worker.get_status()["connected"])
                device = FakeSerial.instances[0]
                deadline = time.monotonic() + 1
                while time.monotonic() < deadline:
                    telemetry = [
                        (at, data)
                        for at, data in device.writes
                        if b'"type":"telemetry"' in data
                    ]
                    if telemetry:
                        break
                    time.sleep(0.02)
                self.assertTrue(telemetry)
                worker.enqueue_control(
                    {"type": "provision", "ssid": "wifi", "pass": "do-not-log"}
                )
                worker.enqueue_control(
                    {"type": "cmd", "action": "select", "id": "sysmon"}
                )
                worker.enqueue_control({"type": "time_sync", "epoch": 1700000000})

                deadline = time.monotonic() + 2.2
                while time.monotonic() < deadline:
                    telemetry = [
                        (at, data)
                        for at, data in device.writes
                        if b'"type":"telemetry"' in data
                    ]
                    if len(telemetry) >= 2:
                        break
                    time.sleep(0.02)
                worker.stop()
                worker.join(timeout=1)

        device = FakeSerial.instances[0]
        writes = [data for _, data in device.writes]
        first_frame = json.loads(writes[0])
        self.assertEqual(first_frame["type"], "time_sync")
        self.assertEqual(writes[1], b"info\n")
        self.assertTrue(all(data.count(b"\n") == 1 for data in writes))
        payloads = [json.loads(data) for data in writes if data.startswith(b"{")]
        frame_types = [payload["type"] for payload in payloads]
        self.assertIn("provision", frame_types)
        self.assertIn("cmd", frame_types)
        self.assertGreaterEqual(frame_types.count("time_sync"), 2)
        self.assertNotIn("cards_update", frame_types)
        self.assertGreaterEqual(frame_types.count("telemetry"), 2)

        telemetry_times = [
            at for at, data in device.writes if b'"type":"telemetry"' in data
        ]
        self.assertGreaterEqual(telemetry_times[1] - telemetry_times[0], 1.8)
        self.assertFalse(any("do-not-log" in record for record in logs.output))
        status = worker.get_status()
        self.assertEqual(status["fw"], "0.2.1")
        self.assertEqual(status["schema"], 1)
        self.assertEqual(status["profile"], "homelab")
        self.assertEqual(
            worker._device_info,
            {
                "fw": "0.2.1",
                "schema": 1,
                "profile": "homelab",
                "active_card": "clock",
                "rx_buf": 8192,
            },
        )
        self.assertEqual(device.input_buffer_resets, 1)
        self.assertFalse(device.dtr)
        self.assertFalse(device.rts)
        self.assertFalse(device.kwargs["dsrdtr"])
        self.assertFalse(device.kwargs["rtscts"])
        self.assertFalse(device.is_open)


class TrayUploadTests(unittest.TestCase):
    def test_stage_uploadfs_releases_port_and_resumes_after_failure(self):
        events = []

        class FakeWorker:
            port = "COM4"

            def get_status(self):
                return {"port": "COM4", "connected": True}

            def set_paused(self, paused):
                events.append(("pause", paused))

            def wait_port_released(self, timeout):
                events.append(("released", timeout))
                return True

        app = TrayApp.__new__(TrayApp)
        app._state_lock = threading.RLock()
        app._pet_task_lock = threading.Lock()
        app._pet_task_thread = None
        app._paused = False
        app.serial_worker = FakeWorker()
        app.desk_pet_state = mock.Mock()
        app.desk_pet_state.selection.return_value = object()
        app.icon = mock.Mock()
        app._notify_desk_pet = mock.Mock()

        def fake_resolve():
            events.append(("resolve",))
            return "platformio"

        def fake_stage(selection):
            events.append(("stage", selection))

        def fake_subprocess(command, **kwargs):
            events.append(("upload", command))
            return subprocess.CompletedProcess(
                command,
                2,
                stdout="upload started\n",
                stderr="could not open port COM4\n",
            )

        with mock.patch("companion.tray_app.resolve_platformio", side_effect=fake_resolve):
            with mock.patch("companion.tray_app.stage_selected", side_effect=fake_stage):
                with mock.patch(
                    "companion.desk_pet.subprocess.run",
                    side_effect=fake_subprocess,
                ):
                    with self.assertLogs("root", level="ERROR"):
                        app._stage_and_uploadfs_pet(None, None)
                        app._pet_task_thread.join(timeout=2)

        self.assertFalse(app._pet_task_thread.is_alive())
        self.assertEqual(
            [event[0] for event in events],
            ["resolve", "pause", "released", "stage", "upload", "pause"],
        )
        self.assertEqual(events[1], ("pause", True))
        self.assertEqual(events[2], ("released", 2.0))
        upload_command = events[4][1]
        self.assertEqual(
            upload_command,
            ["platformio", "run", "-t", "uploadfs", "--upload-port", "COM4"],
        )
        self.assertEqual(events[-1], ("pause", False))
        self.assertIn("Port not found", app._notify_desk_pet.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
