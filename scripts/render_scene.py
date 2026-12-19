#!/usr/bin/env python3
"""Render procedural desk-pet scenes as preview PNGs."""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import gettempdir
from typing import TypeAlias

from PIL import Image, ImageDraw

WIDTH = 320
HEIGHT = 170
PET_FRAME_W = 48
PET_FRAME_H = 48
PET_BASELINE = 46
BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)
PATTERNS = ("solid", "dither_grad", "hills", "starfield", "checker")
COLOR_NAMES = {"sky", "horizon", "ground", "accent"}
SCENE_FIELDS = {
    "version",
    "id",
    "pattern",
    "colors",
    "seed",
    "horizon_y",
    "cell_size",
}
ID_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
HEX_COLOR_PATTERN = re.compile(r"#[0-9A-Fa-f]{6}\Z")
RGB: TypeAlias = tuple[int, int, int]

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENES = PROJECT_ROOT / "assets" / "pet" / "scenes.json"
DEFAULT_SPRITES = PROJECT_ROOT / "assets" / "pet" / "sprites"
DEFAULT_OUT_DIR = Path(gettempdir()) / "ronlab-scene-previews"


@dataclass(frozen=True)
class Scene:
    scene_id: str
    pattern: str
    colors: dict[str, RGB]
    seed: int
    horizon_y: int
    cell_size: int


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_color(value: object, field: str, scene_id: str) -> RGB:
    if not isinstance(value, str) or not HEX_COLOR_PATTERN.fullmatch(value):
        raise ValueError(
            f"Scene '{scene_id}' color '{field}' must be #RRGGBB"
        )
    return tuple(int(value[index : index + 2], 16) for index in (1, 3, 5))  # type: ignore[return-value]


def _parse_scene(raw: object, index: int) -> Scene:
    if not isinstance(raw, dict):
        raise ValueError(f"Scene at index {index} must be a JSON object")

    missing = {"version", "id", "pattern", "colors"} - raw.keys()
    unknown = raw.keys() - SCENE_FIELDS
    if missing:
        raise ValueError(f"Scene at index {index} is missing: {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"Scene at index {index} has unknown fields: {', '.join(sorted(unknown))}")

    version = raw["version"]
    if not _is_int(version) or version != 1:
        raise ValueError(f"Scene at index {index} version must be integer 1")
    scene_id = raw["id"]
    if not isinstance(scene_id, str) or not ID_PATTERN.fullmatch(scene_id):
        raise ValueError(f"Scene at index {index} id must be a lowercase slug")
    pattern = raw["pattern"]
    if not isinstance(pattern, str) or pattern not in PATTERNS:
        raise ValueError(
            f"Scene '{scene_id}' pattern must be one of: {', '.join(PATTERNS)}"
        )

    raw_colors = raw["colors"]
    if not isinstance(raw_colors, dict):
        raise ValueError(f"Scene '{scene_id}' colors must be an object")
    if not {"sky", "horizon", "ground"}.issubset(raw_colors):
        raise ValueError(
            f"Scene '{scene_id}' colors require sky, horizon, and ground"
        )
    if raw_colors.keys() - COLOR_NAMES:
        raise ValueError(f"Scene '{scene_id}' has an unknown color zone")
    if not 3 <= len(raw_colors) <= 4:
        raise ValueError(f"Scene '{scene_id}' needs three or four color zones")
    if pattern in ("hills", "starfield") and "accent" not in raw_colors:
        raise ValueError(f"Scene '{scene_id}' pattern requires colors.accent")
    colors = {
        name: _parse_color(value, name, scene_id)
        for name, value in raw_colors.items()
    }

    seed = raw.get("seed", 0)
    if not _is_int(seed):
        raise ValueError(f"Scene '{scene_id}' seed must be an integer")
    horizon_y = raw.get("horizon_y", 126)
    if not _is_int(horizon_y) or not 0 <= horizon_y < HEIGHT:
        raise ValueError(f"Scene '{scene_id}' horizon_y must be an integer from 0 to 169")
    cell_size = raw.get("cell_size", 16)
    if not _is_int(cell_size) or cell_size < 1:
        raise ValueError(f"Scene '{scene_id}' cell_size must be a positive integer")

    return Scene(
        scene_id=scene_id,
        pattern=pattern,
        colors=colors,
        seed=seed,
        horizon_y=horizon_y,
        cell_size=cell_size,
    )


def load_scenes(path: Path) -> list[Scene]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"Cannot read scene file '{path}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in '{path}': {exc}") from exc
    if not isinstance(payload, list) or not payload:
        raise ValueError("Scene file must contain a non-empty JSON array")

    scenes = [_parse_scene(raw, index) for index, raw in enumerate(payload)]
    seen: set[str] = set()
    for scene in scenes:
        if scene.scene_id in seen:
            raise ValueError(f"Duplicate scene id '{scene.scene_id}'")
        seen.add(scene.scene_id)
    return scenes


def _fill_ground(image: Image.Image, scene: Scene) -> None:
    if scene.horizon_y < HEIGHT:
        ImageDraw.Draw(image).rectangle(
            (0, scene.horizon_y, WIDTH - 1, HEIGHT - 1),
            fill=scene.colors["ground"],
        )


def _render_solid(scene: Scene) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), scene.colors["sky"])
    _fill_ground(image, scene)
    return image


def _render_dither_grad(scene: Scene) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), scene.colors["sky"])
    pixels = image.load()
    divisor = max(1, scene.horizon_y)
    for y in range(scene.horizon_y):
        level = (y * 16) // divisor
        for x in range(WIDTH):
            use_horizon = BAYER_4X4[y % 4][x % 4] < level
            pixels[x, y] = (
                scene.colors["horizon"] if use_horizon else scene.colors["sky"]
            )
    _fill_ground(image, scene)
    return image


def _hill_row(value: float) -> int:
    return max(0, min(HEIGHT - 1, math.floor(value + 0.5)))


def _render_hills(scene: Scene) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), scene.colors["sky"])
    phase = math.tau * (scene.seed % 360) / 360
    far_hill = [
        (
            x,
            _hill_row(
                scene.horizon_y
                - 20
                + 9 * math.sin(math.tau * x / WIDTH + phase)
            ),
        )
        for x in range(WIDTH)
    ]
    near_hill = [
        (
            x,
            _hill_row(
                scene.horizon_y
                - 8
                + 12 * math.cos(math.tau * x / WIDTH + phase)
            ),
        )
        for x in range(WIDTH)
    ]
    draw = ImageDraw.Draw(image)
    draw.polygon(
        far_hill + [(WIDTH - 1, HEIGHT - 1), (0, HEIGHT - 1)],
        fill=scene.colors["accent"],
    )
    draw.polygon(
        near_hill + [(WIDTH - 1, HEIGHT - 1), (0, HEIGHT - 1)],
        fill=scene.colors["ground"],
    )
    return image


def _advance_lcg(state: int) -> int:
    return (1664525 * state + 1013904223) & 0xFFFFFFFF


def _render_starfield(scene: Scene) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), scene.colors["sky"])
    if scene.horizon_y:
        draw = ImageDraw.Draw(image)
        state = scene.seed & 0xFFFFFFFF
        for _ in range(48):
            state = _advance_lcg(state)
            x = (state >> 16) % WIDTH
            state = _advance_lcg(state)
            y = (state >> 16) % scene.horizon_y
            draw.point((x, y), fill=scene.colors["accent"])
    _fill_ground(image, scene)
    return image


def _render_checker(scene: Scene) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), scene.colors["sky"])
    pixels = image.load()
    for y in range(scene.horizon_y):
        for x in range(WIDTH):
            is_sky = ((x // scene.cell_size + y // scene.cell_size) % 2) == 0
            pixels[x, y] = (
                scene.colors["sky"] if is_sky else scene.colors["horizon"]
            )
    _fill_ground(image, scene)
    return image


RENDERERS = {
    "solid": _render_solid,
    "dither_grad": _render_dither_grad,
    "hills": _render_hills,
    "starfield": _render_starfield,
    "checker": _render_checker,
}


def render_scene(scene: Scene) -> Image.Image:
    return RENDERERS[scene.pattern](scene)


def load_backdrop_png(path: Path) -> Image.Image:
    try:
        with Image.open(path) as source:
            if source.size != (WIDTH, HEIGHT):
                raise ValueError(
                    f"Backdrop '{path}' must be {WIDTH}x{HEIGHT}, got {source.size}"
                )
            return source.convert("RGB")
    except OSError as exc:
        raise ValueError(f"Cannot read backdrop '{path}': {exc}") from exc


def load_pet_frame(pet_name: str) -> Image.Image:
    path = DEFAULT_SPRITES / pet_name / "idle_0.png"
    try:
        with Image.open(path) as source:
            frame = source.convert("RGBA")
    except OSError as exc:
        raise ValueError(f"Cannot read pet frame '{path}': {exc}") from exc
    if frame.size != (PET_FRAME_W, PET_FRAME_H):
        raise ValueError(
            f"Pet frame '{path}' must be {PET_FRAME_W}x{PET_FRAME_H}"
        )
    bbox = frame.getchannel("A").getbbox()
    if bbox is None or bbox[3] - 1 != PET_BASELINE:
        raise ValueError(
            f"Pet frame '{path}' must have its lowest opaque row at y={PET_BASELINE}"
        )
    return frame


def composite_pet(
    scene_image: Image.Image, horizon_y: int, frame: Image.Image, scale: int
) -> None:
    scaled = frame.resize(
        (PET_FRAME_W * scale, PET_FRAME_H * scale),
        resample=Image.Resampling.NEAREST,
    )
    x = (WIDTH - scaled.width) // 2
    bottom_offset = (PET_BASELINE + 1) * scale - 1
    y = horizon_y - bottom_offset
    scene_image.paste(scaled, (x, y), scaled)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render procedural desk-pet scene previews as RGB PNGs."
    )
    parser.add_argument(
        "--scenes",
        type=Path,
        default=DEFAULT_SCENES,
        help=f"Scene JSON file (default: {DEFAULT_SCENES})",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List scene IDs and patterns without rendering",
    )
    parser.add_argument(
        "--id",
        default="all",
        help="Scene ID to render, or 'all' (default: all)",
    )
    parser.add_argument(
        "--pet",
        help="Composite assets/pet/sprites/<pet>/idle_0.png",
    )
    parser.add_argument(
        "--scale",
        type=int,
        choices=(1, 2),
        help="Pet preview scale (default: 1 when --pet is given)",
    )
    parser.add_argument(
        "--backdrop-png",
        type=Path,
        help="Render an existing 320x170 PNG backdrop instead of a procedural scene",
    )
    parser.add_argument(
        "--horizon-y",
        type=int,
        help="Pet baseline row for --backdrop-png (default: 126)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"PNG output directory (default: {DEFAULT_OUT_DIR})",
    )
    args = parser.parse_args()

    if args.scale is not None and not args.pet:
        parser.error("--scale requires --pet")
    if args.backdrop_png is not None:
        if args.list:
            parser.error("--list cannot be combined with --backdrop-png")
        if args.id != "all":
            parser.error("--id cannot be combined with --backdrop-png")
        horizon_y = args.horizon_y if args.horizon_y is not None else 126
        if not 0 <= horizon_y < HEIGHT:
            parser.error("--horizon-y must be an integer from 0 to 169")
        try:
            image = load_backdrop_png(args.backdrop_png)
            pet_frame = load_pet_frame(args.pet) if args.pet else None
        except ValueError as exc:
            parser.error(str(exc))
        if pet_frame is not None:
            composite_pet(image, horizon_y, pet_frame, args.scale or 1)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        output_path = args.out_dir / f"{args.backdrop_png.stem}.png"
        image.save(output_path, format="PNG")
        print(output_path)
        return
    if args.horizon_y is not None:
        parser.error("--horizon-y requires --backdrop-png")
    try:
        scenes = load_scenes(args.scenes)
    except ValueError as exc:
        parser.error(str(exc))

    if args.list:
        for scene in scenes:
            print(f"{scene.scene_id}: {scene.pattern}")
        return

    if args.id == "all":
        selected = scenes
    else:
        selected = [scene for scene in scenes if scene.scene_id == args.id]
        if not selected:
            parser.error(f"Unknown scene id '{args.id}' in {args.scenes}")

    pet_frame = None
    if args.pet:
        try:
            pet_frame = load_pet_frame(args.pet)
        except ValueError as exc:
            parser.error(str(exc))
    scale = args.scale or 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for scene in selected:
        image = render_scene(scene)
        if pet_frame is not None:
            composite_pet(image, scene.horizon_y, pet_frame, scale)
        output_path = args.out_dir / f"{scene.scene_id}.png"
        image.save(output_path, format="PNG")
        print(output_path)


if __name__ == "__main__":
    main()
