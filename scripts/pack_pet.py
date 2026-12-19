#!/usr/bin/env python3
"""Manage named pet sprites, backdrops, and presets for LittleFS builds."""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw

BG_W, BG_H = 320, 170
FRAME_W, FRAME_H, FRAME_COUNT = 48, 48, 6
TRANSPARENT_KEY = 0xF81F
FRAME_NAMES = ("idle_0", "idle_1", "walk_0", "walk_1", "burst_0", "burst_1")


def image_pixels(img: Image.Image):
    if hasattr(img, "get_flattened_data"):
        return img.get_flattened_data()
    return img.getdata()


def rgb888_to_rgb565(r: int, g: int, b: int) -> int:
    value = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return 0xF81E if value == TRANSPARENT_KEY else value


def pack_backdrop(img: Image.Image, out_path: Path) -> None:
    rgb = img.convert("RGB")
    if rgb.size != (BG_W, BG_H):
        rgb = rgb.resize((BG_W, BG_H), Image.Resampling.NEAREST)

    buf = bytearray(BG_W * BG_H * 2)
    idx = 0
    for r, g, b in image_pixels(rgb):
        struct.pack_into("<H", buf, idx, rgb888_to_rgb565(r, g, b))
        idx += 2
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(buf)


def load_sprite_folder(
    folder: Path, frame_w: int = FRAME_W, frame_h: int = FRAME_H
) -> Image.Image:
    strip_path = folder / "strip.png"
    if strip_path.is_file():
        with Image.open(strip_path) as image:
            return image.convert("RGBA")

    strip = Image.new("RGBA", (frame_w * FRAME_COUNT, frame_h), (0, 0, 0, 0))
    for index, name in enumerate(FRAME_NAMES):
        frame_path = folder / f"{name}.png"
        if not frame_path.is_file():
            numeric_path = folder / f"{index}.png"
            if numeric_path.is_file():
                frame_path = numeric_path
            else:
                raise FileNotFoundError(
                    f"Missing frame '{name}.png' (or '{index}.png' / "
                    f"'strip.png') in {folder}"
                )

        with Image.open(frame_path) as image:
            frame = image.convert("RGBA")
        if frame.size != (frame_w, frame_h):
            frame = frame.resize((frame_w, frame_h), Image.Resampling.NEAREST)
        strip.paste(frame, (index * frame_w, 0))
    return strip


def pack_sprite_strip(
    img: Image.Image,
    out_path: Path,
    frame_w: int = FRAME_W,
    frame_h: int = FRAME_H,
) -> None:
    expected_size = (frame_w * FRAME_COUNT, frame_h)
    rgba = img.convert("RGBA")
    if rgba.size != expected_size:
        rgba = rgba.resize(expected_size, Image.Resampling.NEAREST)

    buf = bytearray(expected_size[0] * expected_size[1] * 2)
    idx = 0
    for r, g, b, alpha in image_pixels(rgba):
        pixel = (
            TRANSPARENT_KEY
            if alpha < 128
            else rgb888_to_rgb565(r, g, b)
        )
        struct.pack_into("<H", buf, idx, pixel)
        idx += 2
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(buf)


def update_card_title(
    cards_path: Path, title: str, card_id: str = "desk-pet"
) -> bool:
    if not cards_path.is_file():
        return False
    payload = json.loads(cards_path.read_text(encoding="utf-8"))
    for card in payload.get("cards", []):
        if card.get("id") == card_id:
            card["title"] = title
            cards_path.write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
            return True
    return False


def _draw_demo_backdrop(
    sky: tuple[int, int, int],
    hill: tuple[int, int, int],
    ground: tuple[int, int, int],
    line: tuple[int, int, int],
) -> Image.Image:
    image = Image.new("RGB", (BG_W, BG_H), sky)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 118, BG_W, 144], fill=hill)
    draw.rectangle([0, 144, BG_W, BG_H], fill=ground)
    draw.line([(0, 144), (BG_W, 144)], fill=line, width=2)
    return image


def _draw_demo_pet(
    body: tuple[int, int, int, int],
    accent: tuple[int, int, int, int],
    tall_ears: bool = True,
) -> list[Image.Image]:
    frames = []
    eye = (25, 25, 30, 255)
    for index in range(FRAME_COUNT):
        image = Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        bob = -2 if index in (1, 3, 5) else 0
        if tall_ears:
            draw.rectangle([12, 10 + bob, 17, 18 + bob], fill=accent)
            draw.rectangle([30, 10 + bob, 35, 18 + bob], fill=accent)
        else:
            draw.polygon(
                [(11, 18 + bob), (15, 11 + bob), (19, 18 + bob)], fill=accent
            )
            draw.polygon(
                [(29, 18 + bob), (33, 11 + bob), (37, 18 + bob)], fill=accent
            )
        draw.rounded_rectangle([10, 16 + bob, 38, 40 + bob], radius=6, fill=body)
        draw.rectangle([26, 23 + bob, 28, 26 + bob], fill=eye)
        draw.rectangle([33, 23 + bob, 35, 26 + bob], fill=eye)
        stride = 3 if index in (2, 4) else (-3 if index in (3, 5) else 0)
        draw.rectangle([14 + stride, 40, 20 + stride, 46], fill=accent)
        draw.rectangle([28 - stride, 40, 34 - stride, 46], fill=accent)
        frames.append(image)
    return frames


def scaffold_library(library_dir: Path) -> None:
    backdrop_dir = library_dir / "backdrops"
    sprite_dir = library_dir / "sprites"
    backdrop_dir.mkdir(parents=True, exist_ok=True)
    sprite_dir.mkdir(parents=True, exist_ok=True)

    backdrops = {
        "plains": _draw_demo_backdrop(
            (110, 185, 245), (125, 195, 110), (72, 152, 68), (45, 105, 45)
        ),
        "beach": _draw_demo_backdrop(
            (95, 195, 250), (45, 145, 215), (235, 210, 145), (195, 170, 110)
        ),
        "night": _draw_demo_backdrop(
            (18, 24, 48), (34, 48, 78), (28, 62, 52), (18, 42, 36)
        ),
    }
    for name, image in backdrops.items():
        path = backdrop_dir / f"{name}.png"
        if not path.exists():
            image.save(path)

    pets = {
        "buddy": _draw_demo_pet(
            (245, 190, 95, 255), (180, 110, 55, 255), tall_ears=True
        ),
        "cat": _draw_demo_pet(
            (115, 125, 145, 255), (65, 72, 88, 255), tall_ears=False
        ),
    }
    for pet_name, frames in pets.items():
        folder = sprite_dir / pet_name
        folder.mkdir(parents=True, exist_ok=True)
        for frame_name, frame in zip(FRAME_NAMES, frames):
            path = folder / f"{frame_name}.png"
            if not path.exists():
                frame.save(path)

    presets_path = library_dir / "presets.json"
    if not presets_path.exists():
        presets = {
            "sunny-buddy": {
                "pet": "buddy",
                "backdrop": "plains",
                "title": "Buddy",
            },
            "beach-buddy": {
                "pet": "buddy",
                "backdrop": "beach",
                "title": "Buddy",
            },
            "midnight-cat": {
                "pet": "cat",
                "backdrop": "night",
                "title": "Shadow",
            },
        }
        presets_path.write_text(
            json.dumps(presets, indent=2) + "\n", encoding="utf-8"
        )


def load_presets(library_dir: Path) -> dict[str, dict[str, str]]:
    presets_path = library_dir / "presets.json"
    if not presets_path.is_file():
        return {}
    presets = json.loads(presets_path.read_text(encoding="utf-8"))
    if not isinstance(presets, dict):
        raise ValueError(f"Expected a JSON object in {presets_path}")
    return presets


def list_library(library_dir: Path) -> None:
    backdrop_dir = library_dir / "backdrops"
    sprite_dir = library_dir / "sprites"
    presets = load_presets(library_dir)
    backdrops = (
        sorted(path.stem for path in backdrop_dir.glob("*.png"))
        if backdrop_dir.is_dir()
        else []
    )
    pets = (
        sorted(path.name for path in sprite_dir.iterdir() if path.is_dir())
        if sprite_dir.is_dir()
        else []
    )

    print(f"Library: {library_dir}")
    print(f"  Presets  : {', '.join(presets) or '(none)'}")
    print(f"  Pets     : {', '.join(pets) or '(none)'}")
    print(f"  Backdrops: {', '.join(backdrops) or '(none)'}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pack named pet sprites and backdrops into LittleFS binaries."
    )
    parser.add_argument(
        "--library",
        type=Path,
        default=Path("assets/pet"),
        help="Asset library root (default: assets/pet)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/pet"),
        help="LittleFS output directory (default: data/pet)",
    )
    parser.add_argument(
        "--cards-json",
        type=Path,
        default=Path("data/cards.json"),
        help="Card configuration for optional title sync",
    )
    parser.add_argument(
        "--init-library",
        action="store_true",
        help="Create starter backdrops, sprite folders, and presets",
    )
    parser.add_argument("--list", action="store_true", help="List library contents")
    parser.add_argument("--preset", help="Named preset from presets.json")
    parser.add_argument("--pet", help="Named sprite folder under sprites/")
    parser.add_argument("--backdrop", help="Named backdrop PNG under backdrops/")
    parser.add_argument("--title", help="Override the pet card title")
    parser.add_argument(
        "--no-title-sync",
        action="store_true",
        help="Do not update the desk-pet title in cards.json",
    )
    args = parser.parse_args()

    if args.init_library:
        scaffold_library(args.library)
        print(f"Initialized asset library in {args.library}")
        if not (args.list or args.preset or args.pet or args.backdrop):
            list_library(args.library)
            return

    if args.list:
        list_library(args.library)
        return

    pet_name = args.pet
    backdrop_name = args.backdrop
    title = args.title
    if args.preset:
        presets = load_presets(args.library)
        if args.preset not in presets:
            available = ", ".join(presets) or "none"
            parser.error(
                f"Unknown preset '{args.preset}'. Available: {available}"
            )
        preset = presets[args.preset]
        pet_name = pet_name or preset.get("pet")
        backdrop_name = backdrop_name or preset.get("backdrop")
        if title is None:
            title = preset.get("title")

    if not pet_name or not backdrop_name:
        parser.error(
            "Specify --preset NAME or both --pet NAME and --backdrop NAME "
            "(use --list to inspect the library)."
        )

    backdrop_path = args.library / "backdrops" / f"{backdrop_name}.png"
    sprite_folder = args.library / "sprites" / pet_name
    if not backdrop_path.is_file():
        parser.error(f"Backdrop not found: {backdrop_path}")
    if not sprite_folder.is_dir():
        parser.error(f"Pet sprite folder not found: {sprite_folder}")

    with Image.open(backdrop_path) as image:
        backdrop = image.convert("RGB")
    sprite = load_sprite_folder(sprite_folder)
    bg_output = args.out_dir / "bg.bin"
    sprite_output = args.out_dir / "sprite.bin"
    pack_backdrop(backdrop, bg_output)
    pack_sprite_strip(sprite, sprite_output)

    message = (
        f"Packed pet='{pet_name}' + backdrop='{backdrop_name}' -> "
        f"{args.out_dir}"
    )
    if title and not args.no_title_sync:
        if update_card_title(args.cards_json, title):
            message += f" (updated card title='{title}')"
        else:
            print(
                f"Warning: desk-pet card not found in {args.cards_json}; "
                "title was not updated.",
                file=sys.stderr,
            )
    print(message)


if __name__ == "__main__":
    main()
