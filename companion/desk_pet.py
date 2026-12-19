"""Local desk-pet selection, preview, and explicit staging workflows."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PET_ROOT = PROJECT_ROOT / "assets" / "pet"
SPRITES_DIRECTORY = PET_ROOT / "sprites"
BACKDROPS_DIRECTORY = PET_ROOT / "backdrops"
SCENES_FILE = PET_ROOT / "scenes.json"
STATE_FILE = PROJECT_ROOT / "data" / "pet" / ".companion_pet_state.json"
PREVIEW_FILE = Path(tempfile.gettempdir()) / "ronlab-scene-previews" / "companion-preview.png"
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
RENDER_SCRIPT = PROJECT_ROOT / "scripts" / "render_scene.py"
PACK_SCRIPT = PROJECT_ROOT / "scripts" / "pack_pet.py"
FRAME_NAMES = ("idle_0", "idle_1", "walk_0", "walk_1", "burst_0", "burst_1")
COLOR_NAMES = ("sky", "horizon", "ground", "accent")
HEX_COLOR_PATTERN = re.compile(r"#[0-9A-Fa-f]{6}\Z")
SCENE_KINDS = ("procedural", "backdrop", "custom")


@dataclass(frozen=True)
class SceneRef:
    kind: Literal["procedural", "backdrop", "custom"]
    scene_id: str


@dataclass(frozen=True)
class PetSelection:
    buddy: str
    scene: SceneRef
    custom_scene: dict | None


def _read_procedural_scenes(path: Path = SCENES_FILE) -> list[dict]:
    try:
        scenes = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot load procedural scenes from '{path}': {exc}") from exc
    if not isinstance(scenes, list) or not scenes:
        raise ValueError(f"Scene file '{path}' must contain a non-empty array")
    for index, scene in enumerate(scenes):
        if (
            not isinstance(scene, dict)
            or not isinstance(scene.get("id"), str)
            or not isinstance(scene.get("pattern"), str)
        ):
            raise ValueError(f"Invalid scene entry at index {index} in '{path}'")
    return scenes


class DeskPetState:
    """Thread-safe active pet/scene selection with an ignored local state file."""

    def __init__(
        self,
        *,
        state_file: Path = STATE_FILE,
        sprites_directory: Path = SPRITES_DIRECTORY,
        backdrops_directory: Path = BACKDROPS_DIRECTORY,
        scenes_file: Path = SCENES_FILE,
    ) -> None:
        self.state_file = Path(state_file)
        self.sprites_directory = Path(sprites_directory)
        self.backdrops_directory = Path(backdrops_directory)
        self.scenes_file = Path(scenes_file)
        self._lock = threading.RLock()
        buddies = self.available_buddies()
        scenes = self._procedural_scenes()
        if not buddies:
            raise ValueError(f"No usable pet sprite folders found in {self.sprites_directory}")
        if not scenes:
            raise ValueError(f"No procedural scenes found in {self.scenes_file}")
        default_buddy = "buddy" if "buddy" in buddies else buddies[0]
        self._active_buddy = default_buddy
        self._active_scene = SceneRef("procedural", scenes[0]["id"])
        self._custom_scene: dict | None = None
        self._load_state()

    def available_buddies(self) -> list[str]:
        if not self.sprites_directory.is_dir():
            return []
        return sorted(
            path.name
            for path in self.sprites_directory.iterdir()
            if path.is_dir() and (path / "idle_0.png").is_file()
        )

    def _procedural_scenes(self) -> list[dict]:
        return _read_procedural_scenes(self.scenes_file)

    def available_scenes(self) -> list[SceneRef]:
        options = [
            SceneRef("procedural", scene["id"])
            for scene in self._procedural_scenes()
        ]
        with self._lock:
            if self._custom_scene is not None:
                options.append(SceneRef("custom", self._custom_scene["id"]))
        if self.backdrops_directory.is_dir():
            options.extend(
                SceneRef("backdrop", path.stem)
                for path in sorted(self.backdrops_directory.glob("*.png"))
            )
        return options

    def _ref_exists(self, scene: SceneRef) -> bool:
        if scene.kind == "procedural":
            return any(
                entry["id"] == scene.scene_id for entry in self._procedural_scenes()
            )
        if scene.kind == "backdrop":
            return (self.backdrops_directory / f"{scene.scene_id}.png").is_file()
        return (
            self._custom_scene is not None
            and self._custom_scene.get("id") == scene.scene_id
        )

    def _load_state(self) -> None:
        if not self.state_file.is_file():
            return
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logging.warning("Ignoring invalid desk-pet state at %s: %s", self.state_file, exc)
            return
        if not isinstance(payload, dict) or payload.get("version") != 1:
            logging.warning("Ignoring unsupported desk-pet state at %s", self.state_file)
            return

        custom_scene = payload.get("custom_scene")
        if isinstance(custom_scene, dict) and isinstance(custom_scene.get("id"), str):
            self._custom_scene = custom_scene
        elif custom_scene is not None:
            logging.warning("Ignoring malformed custom scene in %s", self.state_file)

        buddy = payload.get("active_buddy")
        if buddy in self.available_buddies():
            self._active_buddy = buddy
        elif buddy is not None:
            logging.warning("Ignoring unavailable buddy in %s", self.state_file)

        active_scene = payload.get("active_scene")
        if isinstance(active_scene, dict):
            kind = active_scene.get("kind")
            scene_id = active_scene.get("id")
            if kind in SCENE_KINDS and isinstance(scene_id, str):
                candidate = SceneRef(kind, scene_id)
                if self._ref_exists(candidate):
                    self._active_scene = candidate
                    return
        if active_scene is not None:
            logging.warning("Ignoring unavailable scene selection in %s", self.state_file)

    def _state_payload(self) -> dict:
        return {
            "version": 1,
            "active_buddy": self._active_buddy,
            "active_scene": {
                "kind": self._active_scene.kind,
                "id": self._active_scene.scene_id,
            },
            "custom_scene": self._custom_scene,
        }

    def _persist_locked(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.state_file.parent,
                prefix=".companion_pet_state-",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary_path = Path(file.name)
                json.dump(self._state_payload(), file, indent=2)
                file.write("\n")
            os.replace(temporary_path, self.state_file)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()

    def select_buddy(self, buddy: str) -> None:
        if buddy not in self.available_buddies():
            raise ValueError(f"Unknown or unusable buddy '{buddy}'")
        with self._lock:
            previous = self._active_buddy
            self._active_buddy = buddy
            try:
                self._persist_locked()
            except OSError:
                self._active_buddy = previous
                raise

    def select_scene(self, scene: SceneRef) -> None:
        if not self._ref_exists(scene):
            raise ValueError(f"Unknown or unavailable scene '{scene.scene_id}'")
        with self._lock:
            previous = self._active_scene
            self._active_scene = scene
            try:
                self._persist_locked()
            except OSError:
                self._active_scene = previous
                raise

    def current_scene_definition(self) -> dict:
        with self._lock:
            scene = self._active_scene
            if scene.kind == "custom":
                if self._custom_scene is None:
                    raise ValueError("No custom scene is saved")
                return copy.deepcopy(self._custom_scene)
            if scene.kind != "procedural":
                raise ValueError("Only procedural scenes can be customized")
            for definition in self._procedural_scenes():
                if definition["id"] == scene.scene_id:
                    return copy.deepcopy(definition)
        raise ValueError(f"Procedural scene '{scene.scene_id}' no longer exists")

    def save_custom_colors(
        self,
        colors: dict[str, str],
        source_scene: SceneRef,
        source_definition: dict,
    ) -> SceneRef:
        if set(colors) != set(COLOR_NAMES):
            raise ValueError("Choose colors for sky, horizon, ground, and accent")
        if any(not HEX_COLOR_PATTERN.fullmatch(color) for color in colors.values()):
            raise ValueError("Scene colors must use #RRGGBB hex values")

        with self._lock:
            if source_scene.kind not in ("procedural", "custom"):
                raise ValueError("Select a procedural scene before customizing colors")
            definition = copy.deepcopy(source_definition)
            base_id = definition.get("id")
            if not isinstance(base_id, str):
                raise ValueError("Procedural scene is missing its id")
            custom_id = (
                base_id
                if source_scene.kind == "custom"
                else f"custom-{base_id}"
            )
            definition["id"] = custom_id
            definition["colors"] = {
                name: colors[name].upper() for name in COLOR_NAMES
            }
            previous_custom = self._custom_scene
            previous_scene = self._active_scene
            self._custom_scene = definition
            self._active_scene = SceneRef("custom", custom_id)
            try:
                self._persist_locked()
            except OSError:
                self._custom_scene = previous_custom
                self._active_scene = previous_scene
                raise
            return self._active_scene

    def can_customize_scene(self) -> bool:
        with self._lock:
            return self._active_scene.kind in ("procedural", "custom")

    def selection(self) -> PetSelection:
        with self._lock:
            return PetSelection(
                buddy=self._active_buddy,
                scene=self._active_scene,
                custom_scene=copy.deepcopy(self._custom_scene),
            )


def _python_executable(project_root: Path) -> Path:
    candidates = (
        project_root / ".venv" / "Scripts" / "python.exe",
        project_root / ".venv" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if sys.executable:
        fallback = Path(sys.executable)
        if fallback.is_file():
            return fallback
    raise FileNotFoundError(
        f"No Python interpreter found in {project_root / '.venv'} or sys.executable"
    )


def _render_to_directory(
    selection: PetSelection,
    output_directory: Path,
    *,
    project_root: Path = PROJECT_ROOT,
    include_pet_scale: int | None = None,
) -> Path:
    output_directory.mkdir(parents=True, exist_ok=True)
    command = [
        str(_python_executable(project_root)),
        str(project_root / "scripts" / "render_scene.py"),
    ]
    if selection.scene.kind == "backdrop":
        backdrop = project_root / "assets" / "pet" / "backdrops" / f"{selection.scene.scene_id}.png"
        command.extend(
            [
                "--backdrop-png",
                str(backdrop),
                "--horizon-y",
                "144",
            ]
        )
    else:
        scene_id = selection.scene.scene_id
        if selection.scene.kind == "custom":
            if selection.custom_scene is None:
                raise ValueError("Selected custom scene is missing its definition")
            scenes_file = output_directory / "custom-scene.json"
            scenes_file.write_text(
                json.dumps([selection.custom_scene], separators=(",", ":")),
                encoding="utf-8",
            )
        else:
            scenes_file = project_root / "assets" / "pet" / "scenes.json"
        command.extend(["--scenes", str(scenes_file), "--id", scene_id])

    if include_pet_scale is not None:
        command.extend(
            ["--pet", selection.buddy, "--scale", str(include_pet_scale)]
        )
    command.extend(["--out-dir", str(output_directory)])
    subprocess.run(
        command,
        cwd=project_root,
        check=True,
        capture_output=True,
        text=True,
    )
    output_name = f"{selection.scene.scene_id}.png"
    rendered = output_directory / output_name
    if not rendered.is_file():
        raise FileNotFoundError(f"Scene renderer did not create {rendered}")
    return rendered


def render_selected_preview(
    selection: PetSelection, *, project_root: Path = PROJECT_ROOT
) -> Path:
    with tempfile.TemporaryDirectory(prefix="ronlab-pet-preview-") as temp_dir:
        rendered = _render_to_directory(
            selection,
            Path(temp_dir) / "rendered",
            project_root=project_root,
            include_pet_scale=2,
        )
        PREVIEW_FILE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rendered, PREVIEW_FILE)
    return PREVIEW_FILE


def stage_selected(
    selection: PetSelection, *, project_root: Path = PROJECT_ROOT
) -> str:
    sprites = project_root / "assets" / "pet" / "sprites" / selection.buddy
    if not sprites.is_dir():
        raise FileNotFoundError(f"Buddy sprite folder was not found: {sprites}")

    with tempfile.TemporaryDirectory(prefix="ronlab-pet-stage-") as temp_dir:
        work_directory = Path(temp_dir)
        library = work_directory / "library"
        sprite_destination = library / "sprites" / selection.buddy
        sprite_destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(sprites, sprite_destination)

        backdrop_destination = library / "backdrops"
        backdrop_destination.mkdir(parents=True, exist_ok=True)
        if selection.scene.kind == "backdrop":
            backdrop_source = (
                project_root
                / "assets"
                / "pet"
                / "backdrops"
                / f"{selection.scene.scene_id}.png"
            )
        else:
            backdrop_source = _render_to_directory(
                selection,
                work_directory / "rendered",
                project_root=project_root,
            )
        staged_backdrop = backdrop_destination / f"{selection.scene.scene_id}.png"
        shutil.copyfile(backdrop_source, staged_backdrop)

        command = [
            str(_python_executable(project_root)),
            str(project_root / "scripts" / "pack_pet.py"),
            "--library",
            str(library),
            "--out-dir",
            str(project_root / "data" / "pet"),
            "--pet",
            selection.buddy,
            "--backdrop",
            selection.scene.scene_id,
            "--no-title-sync",
        ]
        subprocess.run(
            command,
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
        )

    return (
        f"Staged {selection.buddy} + {selection.scene.scene_id} to data/pet. "
        "Run `pio run -t uploadfs` to push it to the display."
    )


def resolve_platformio() -> str:
    """Resolve the installed PlatformIO CLI without relying on a shell."""
    cli = shutil.which("pio") or shutil.which("platformio")
    if cli:
        return cli

    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        fallback = (
            Path(user_profile)
            / ".platformio"
            / "penv"
            / "Scripts"
            / "platformio.exe"
        )
        if fallback.is_file():
            return str(fallback)

    raise FileNotFoundError(
        "PlatformIO CLI was not found on PATH or under USERPROFILE"
    )


def _run_platformio(
    target: str,
    *,
    port: str | None = None,
    platformio_cli: str | Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> str:
    cli = str(platformio_cli or resolve_platformio())
    command = [cli, "run", "-t", target]
    if port:
        command.extend(["--upload-port", port])
    result = subprocess.run(
        command,
        cwd=project_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        output = "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )
        tail_text = "\n".join(
            [line for line in output.splitlines() if line.strip()][-5:]
        )
        detail = f": {tail_text}" if tail_text else ""
        if any(
            message in output.lower()
            for message in (
                "port not found",
                "could not find the port",
                "could not open port",
                "no upload port specified",
                "upload_port",
            )
        ):
            raise RuntimeError(f"Port not found{detail}")
        raise RuntimeError(
            f"PlatformIO {target} failed (Exit {result.returncode}){detail}"
        )
    return f"PlatformIO {target} completed successfully."


def upload_filesystem(
    *,
    port: str | None = None,
    platformio_cli: str | Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> str:
    return _run_platformio(
        "uploadfs",
        port=port,
        platformio_cli=platformio_cli,
        project_root=project_root,
    )


def upload_firmware(
    *,
    port: str | None = None,
    platformio_cli: str | Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> str:
    return _run_platformio(
        "upload",
        port=port,
        platformio_cli=platformio_cli,
        project_root=project_root,
    )
