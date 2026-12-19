"""Windows system-tray entry point for the desktop companion."""

import argparse
import logging
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

if not __package__:
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root))

import pystray
from PIL import Image, ImageDraw

from companion.autostart import is_autostart_enabled, set_autostart
from companion.deck_watcher import DeckWatcher
from companion.desk_pet import (
    DeskPetState,
    PetSelection,
    SceneRef,
    render_selected_preview,
    resolve_platformio,
    stage_selected,
    upload_filesystem,
    upload_firmware,
)
from companion.desk_pet_dialog import choose_scene_colors
from companion.provision_dialog import run_provision_dialog
from companion.serial_worker import SerialWorker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DECKS_DIRECTORY = PROJECT_ROOT / "decks"
CARDS_FILE = PROJECT_ROOT / "data" / "cards.json"
UI_REFRESH_SECONDS = 0.75


def create_icon_image(connected: bool, paused: bool = False) -> Image.Image:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((5, 5, 59, 59), radius=13, fill="#20283B")
    draw.rounded_rectangle((13, 12, 51, 42), radius=4, fill="#E8EDF5")
    draw.rectangle((17, 16, 47, 38), fill="#26334A")
    draw.rectangle((21, 31, 26, 35), fill="#5CC8A1")
    draw.rectangle((29, 26, 34, 35), fill="#5CC8A1")
    draw.rectangle((37, 20, 42, 35), fill="#5CC8A1")
    draw.rounded_rectangle((25, 45, 39, 49), radius=2, fill="#AEB9CC")

    badge_color = "#E8B454" if paused else "#54C78B" if connected else "#7B8798"
    draw.ellipse((43, 42, 59, 58), fill=badge_color, outline="#20283B", width=2)
    return image


class TrayApp:
    """Own the tray icon, worker services, and dynamic companion menus."""

    def __init__(
        self,
        *,
        port: str | None,
        interval: float,
        paused: bool,
        cards_file: str | Path = CARDS_FILE,
        decks_directory: str | Path = DECKS_DIRECTORY,
    ) -> None:
        self.decks_directory = Path(decks_directory).resolve()
        self.cards_file = Path(cards_file).resolve()
        self._state_lock = threading.RLock()
        self._shutdown_lock = threading.Lock()
        self._shutdown_started = False
        self._stop_refresh = threading.Event()
        self._tk_dialog_lock = threading.Lock()
        self._provision_dialog_lock = threading.Lock()
        self._provision_dialog_thread: threading.Thread | None = None
        self._color_dialog_lock = threading.Lock()
        self._color_dialog_thread: threading.Thread | None = None
        self._pet_task_lock = threading.Lock()
        self._pet_task_thread: threading.Thread | None = None
        self._paused = paused
        self._cards: list[dict] = []
        self.desk_pet_state = DeskPetState()

        self.serial_worker = SerialWorker(
            port=port,
            telemetry_interval=interval,
        )
        self.serial_worker.set_paused(paused)

        self.deck_watcher = self._new_deck_watcher()
        if not self.deck_watcher.check_once():
            raise ValueError(
                f"could not load card metadata from {self.cards_file}: "
                f"{self.deck_watcher.get_last_error()}"
            )

        try:
            self._autostart_enabled = is_autostart_enabled()
        except OSError as exc:
            logging.warning("Could not read Windows autostart setting: %s", exc)
            self._autostart_enabled = False

        self.icon = pystray.Icon(
            "ronlab-display-companion",
            create_icon_image(False, paused),
            "Ronlab Display Companion",
            menu=self._build_menu(),
        )
        self._refresh_thread = threading.Thread(
            target=self._refresh_ui,
            name="TrayStatusRefresh",
            daemon=True,
        )

    def _new_deck_watcher(self) -> DeckWatcher:
        return DeckWatcher(
            self.cards_file,
            additional_paths=(self.decks_directory,),
            on_deck_loaded=self._on_deck_loaded,
        )

    def _on_deck_loaded(self, cards: list[dict]) -> None:
        with self._state_lock:
            self._cards = cards
        if hasattr(self, "icon"):
            self.icon.update_menu()

    def _status_label(self) -> str:
        status = self.serial_worker.get_status()
        if not status["connected"]:
            return "Status: Disconnected"
        firmware = status["fw"] or "unknown"
        return f"Status: Connected ({status['port']}) | fw {firmware}"

    def _is_paused(self) -> bool:
        with self._state_lock:
            return self._paused

    def _build_card_items(self):
        with self._state_lock:
            cards = list(self._cards)
        card_entries = [("clock", "Clock")]
        card_entries.extend(
            (card["id"], card.get("title") or card["id"]) for card in cards
        )
        return (
            pystray.MenuItem(
                f"{title} ({card_id})",
                self._card_action(card_id),
            )
            for card_id, title in card_entries
        )

    def _card_action(self, card_id: str):
        def action(icon, menu_item) -> None:
            self.serial_worker.enqueue_control(
                {"type": "cmd", "action": "select", "id": card_id}
            )

        return action

    def _build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(
                lambda menu_item: self._status_label(),
                None,
                enabled=False,
            ),
            pystray.MenuItem(
                lambda menu_item: (
                    "Resume Telemetry" if self._is_paused() else "Pause Telemetry"
                ),
                self._toggle_pause,
                checked=lambda menu_item: self._is_paused(),
            ),
            pystray.MenuItem(
                "Switch Card",
                pystray.Menu(lambda: self._build_card_items()),
            ),
            self._build_desk_pet_menu(),
            pystray.MenuItem(
                "Upload Firmware",
                self._upload_firmware,
            ),
            pystray.MenuItem(
                "Configure Device (USB)...",
                self._open_provision_dialog,
            ),
            pystray.MenuItem(
                "Launch with Windows",
                self._toggle_autostart,
                checked=lambda menu_item: self._autostart_enabled,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._request_quit),
        )

    def _build_desk_pet_menu(self) -> pystray.MenuItem:
        return pystray.MenuItem(
            "Desk Pet",
            pystray.Menu(
                pystray.MenuItem(
                    "Buddy",
                    pystray.Menu(lambda: self._build_buddy_items()),
                ),
                pystray.MenuItem(
                    "Scene",
                    pystray.Menu(lambda: self._build_scene_items()),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Customize Scene Colors…",
                    self._open_scene_color_dialog,
                    enabled=lambda menu_item: (
                        self.desk_pet_state.can_customize_scene()
                    ),
                ),
                pystray.MenuItem(
                    "Preview Selected (2×)",
                    self._preview_selected_pet,
                ),
                pystray.MenuItem(
                    "Stage Selected to data/pet/",
                    self._stage_selected_pet,
                ),
                pystray.MenuItem(
                    "Stage & UploadFS",
                    self._stage_and_uploadfs_pet,
                ),
            ),
        )

    def _build_buddy_items(self):
        return [
            pystray.MenuItem(
                buddy,
                self._buddy_action(buddy),
                checked=lambda menu_item, name=buddy: (
                    self.desk_pet_state.selection().buddy == name
                ),
            )
            for buddy in self.desk_pet_state.available_buddies()
        ]

    def _build_scene_items(self):
        labels = {
            "procedural": "Preset",
            "backdrop": "Backdrop",
            "custom": "Custom",
        }
        return [
            pystray.MenuItem(
                f"{labels[scene.kind]}: {scene.scene_id}",
                self._scene_action(scene),
                checked=lambda menu_item, selected=scene: (
                    self.desk_pet_state.selection().scene == selected
                ),
            )
            for scene in self.desk_pet_state.available_scenes()
        ]

    def _buddy_action(self, buddy: str):
        def action(icon, menu_item) -> None:
            try:
                self.desk_pet_state.select_buddy(buddy)
            except (OSError, ValueError) as exc:
                logging.exception("Could not select desk pet buddy")
                self._notify_desk_pet(f"Buddy selection failed: {exc}")
                return
            self.icon.update_menu()

        return action

    def _scene_action(self, scene: SceneRef):
        def action(icon, menu_item) -> None:
            try:
                self.desk_pet_state.select_scene(scene)
            except (OSError, ValueError) as exc:
                logging.exception("Could not select desk pet scene")
                self._notify_desk_pet(f"Scene selection failed: {exc}")
                return
            self.icon.update_menu()

        return action

    def _notify_desk_pet(self, message: str) -> None:
        try:
            self.icon.notify(message, "Desk Pet")
        except (NotImplementedError, OSError) as exc:
            logging.warning("Could not show desk-pet notification: %s", exc)

    def _start_desk_pet_task(
        self, label: str, task: Callable[[], str]
    ) -> None:
        if not self._pet_task_lock.acquire(blocking=False):
            self._notify_desk_pet("Another desk-pet task is already running.")
            return

        def run_task() -> None:
            try:
                message = task()
            except (
                OSError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as exc:
                logging.exception("Desk-pet %s failed", label)
                detail = getattr(exc, "stderr", None) or getattr(exc, "stdout", None)
                if not detail:
                    detail = str(exc)
                lines = [line for line in str(detail).splitlines() if line.strip()]
                message = (
                    f"{label} failed: {' | '.join(lines[-5:])[:400]}"
                    if lines
                    else f"{label} failed"
                )
                self._notify_desk_pet(message)
            else:
                self._notify_desk_pet(message)
            finally:
                self._pet_task_lock.release()

        self._pet_task_thread = threading.Thread(
            target=run_task,
            name=f"DeskPet{label.replace(' ', '')}",
            daemon=True,
        )
        try:
            self._pet_task_thread.start()
        except RuntimeError as exc:
            self._pet_task_lock.release()
            self._notify_desk_pet(f"Could not start desk-pet {label}: {exc}")

    def _preview_selected_pet(self, icon, menu_item) -> None:
        selection = self.desk_pet_state.selection()
        self._start_desk_pet_task(
            "Preview",
            lambda: self._open_pet_preview(selection),
        )

    @staticmethod
    def _open_pet_preview(selection: PetSelection) -> str:
        preview_path = render_selected_preview(selection)
        os.startfile(str(preview_path))
        return f"Opened {preview_path.name}"

    def _stage_selected_pet(self, icon, menu_item) -> None:
        selection = self.desk_pet_state.selection()
        self._start_desk_pet_task(
            "Stage",
            lambda: stage_selected(selection),
        )

    def _stage_and_uploadfs_pet(self, icon, menu_item) -> None:
        selection = self.desk_pet_state.selection()
        self._start_desk_pet_task(
            "Stage & UploadFS",
            lambda: self._run_upload_workflow("uploadfs", selection),
        )

    def _upload_firmware(self, icon, menu_item) -> None:
        self._start_desk_pet_task(
            "Upload Firmware",
            lambda: self._run_upload_workflow("upload"),
        )

    def _run_upload_workflow(
        self, target: str, selection: PetSelection | None = None
    ) -> str:
        platformio_cli = resolve_platformio()
        status = self.serial_worker.get_status()
        port = status.get("port") or getattr(self.serial_worker, "port", None)

        with self._state_lock:
            self._paused = True
        self.serial_worker.set_paused(True)
        try:
            if not self.serial_worker.wait_port_released(timeout=2.0):
                raise RuntimeError(
                    "Serial port did not release within 2 seconds; upload cancelled"
                )
            if target == "uploadfs":
                if selection is None:
                    raise ValueError("A Desk Pet selection is required for uploadfs")
                stage_selected(selection)
                result = upload_filesystem(
                    port=port,
                    platformio_cli=platformio_cli,
                )
                return f"Staged Desk Pet and uploaded filesystem. {result}"
            if target == "upload":
                return upload_firmware(
                    port=port,
                    platformio_cli=platformio_cli,
                )
            raise ValueError(f"Unsupported PlatformIO target: {target}")
        finally:
            self.serial_worker.set_paused(False)
            with self._state_lock:
                self._paused = False
            self.icon.icon = create_icon_image(
                self.serial_worker.get_status()["connected"],
                False,
            )
            self.icon.update_menu()

    def _open_scene_color_dialog(self, icon, menu_item) -> None:
        if not self.desk_pet_state.can_customize_scene():
            self._notify_desk_pet("Choose a procedural preset before customizing colors.")
            return
        try:
            selection = self.desk_pet_state.selection()
            scene_definition = self.desk_pet_state.current_scene_definition()
        except ValueError as exc:
            self._notify_desk_pet(str(exc))
            return

        with self._color_dialog_lock:
            if (
                self._color_dialog_thread is not None
                and self._color_dialog_thread.is_alive()
            ):
                return
            self._color_dialog_thread = threading.Thread(
                target=self._run_scene_color_dialog,
                args=(selection.scene, scene_definition),
                name="DeskPetColorChooser",
                daemon=True,
            )
            self._color_dialog_thread.start()

    def _run_scene_color_dialog(
        self, scene: SceneRef, scene_definition: dict
    ) -> None:
        try:
            with self._tk_dialog_lock:
                colors = choose_scene_colors(scene_definition)
            if colors is None:
                return
            custom_scene = self.desk_pet_state.save_custom_colors(
                colors, scene, scene_definition
            )
            self.icon.update_menu()
            self._notify_desk_pet(
                f"Saved custom colors as {custom_scene.scene_id}."
            )
            selection = self.desk_pet_state.selection()
            self._start_desk_pet_task(
                "Preview",
                lambda: self._open_pet_preview(selection),
            )
        except (OSError, RuntimeError, ValueError) as exc:
            logging.exception("Could not customize desk-pet scene colors")
            self._notify_desk_pet(f"Scene color customization failed: {exc}")

    def _toggle_pause(self, icon, menu_item) -> None:
        paused = not self._is_paused()
        with self._state_lock:
            self._paused = paused
        self.serial_worker.set_paused(paused)
        self.icon.icon = create_icon_image(
            self.serial_worker.get_status()["connected"],
            paused,
        )
        self.icon.update_menu()

    def _toggle_autostart(self, icon, menu_item) -> None:
        enabled = not self._autostart_enabled
        try:
            set_autostart(enabled)
        except OSError as exc:
            logging.warning("Could not update Windows autostart setting: %s", exc)
            return
        self._autostart_enabled = enabled
        self.icon.update_menu()

    def _open_provision_dialog(self, icon, menu_item) -> None:
        with self._provision_dialog_lock:
            if (
                self._provision_dialog_thread is not None
                and self._provision_dialog_thread.is_alive()
            ):
                return
            self._provision_dialog_thread = threading.Thread(
                target=self._run_provision_dialog,
                name="ProvisionDialog",
                daemon=True,
            )
            self._provision_dialog_thread.start()

    def _run_provision_dialog(self) -> None:
        with self._tk_dialog_lock:
            run_provision_dialog(self.serial_worker)

    def _request_quit(self, icon, menu_item) -> None:
        threading.Thread(
            target=self.shutdown,
            name="TrayShutdown",
            daemon=True,
        ).start()

    def _refresh_ui(self) -> None:
        previous_state = None
        while not self._stop_refresh.wait(UI_REFRESH_SECONDS):
            status = self.serial_worker.get_status()
            state = (status["connected"], self._is_paused())
            if state == previous_state:
                continue
            previous_state = state
            self.icon.icon = create_icon_image(*state)
            self.icon.title = self._status_label()
            self.icon.update_menu()

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_started:
                return
            self._shutdown_started = True

        self._stop_refresh.set()
        self.deck_watcher.stop()
        self.serial_worker.stop()
        if self.deck_watcher.ident is not None:
            self.deck_watcher.join(timeout=2)
        if self.serial_worker.ident is not None:
            self.serial_worker.join(timeout=3)
        self.icon.stop()

    def run(self) -> None:
        self.serial_worker.start()
        self.deck_watcher.start()
        self._refresh_thread.start()
        try:
            self.icon.run()
        finally:
            self.shutdown()


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ronlab Display desktop companion")
    parser.add_argument(
        "--port",
        help="USB serial port (e.g. COM3); auto-detect if omitted",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Telemetry interval in seconds",
    )
    parser.add_argument("--paused", action="store_true", help="Start with telemetry paused")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be a positive finite number")

    try:
        app = TrayApp(
            port=args.port,
            interval=args.interval,
            paused=args.paused,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    app.run()


if __name__ == "__main__":
    main()
