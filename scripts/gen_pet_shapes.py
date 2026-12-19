#!/usr/bin/env python3
"""Generate small, hard-pixel desk-pet sprites."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import TypeAlias

from PIL import Image, ImageDraw

FRAME_W = 48
FRAME_H = 48
FRAME_NAMES = ("idle_0", "idle_1", "walk_0", "walk_1", "burst_0", "burst_1")
PET_NAMES = ("slime", "bot", "cat")
TRANSPARENT = (0, 0, 0, 0)
Color: TypeAlias = tuple[int, int, int, int]
Palette: TypeAlias = dict[str, Color]

PALETTES: dict[str, Palette] = {
    "slime": {
        "outline": (25, 45, 59, 255),
        "body": (92, 207, 190, 255),
        "shade": (53, 156, 151, 255),
        "highlight": (190, 245, 220, 255),
        "accent": (240, 129, 158, 255),
    },
    "bot": {
        "outline": (31, 39, 57, 255),
        "body": (112, 150, 184, 255),
        "shade": (68, 96, 129, 255),
        "screen": (38, 57, 76, 255),
        "highlight": (163, 226, 231, 255),
        "accent": (246, 204, 112, 255),
    },
    "cat": {
        "outline": (43, 36, 48, 255),
        "body": (185, 133, 99, 255),
        "highlight": (244, 194, 146, 255),
        "accent": (238, 119, 133, 255),
    },
}

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "assets" / "pet" / "sprites"


def _frame_index(frame_name: str) -> int:
    return FRAME_NAMES.index(frame_name)


def _is_burst(frame_name: str) -> bool:
    return frame_name.startswith("burst_")


def _hop(frame_name: str) -> int:
    return 3 if _is_burst(frame_name) else 0


def _draw_sparkles(
    draw: ImageDraw.ImageDraw, color: Color, hop: int
) -> None:
    draw.point((7, 23 - hop), fill=color)
    draw.line((6, 31 - hop, 8, 31 - hop), fill=color)
    draw.line((7, 30 - hop, 7, 32 - hop), fill=color)
    draw.point((40, 16 - hop), fill=color)


def _draw_slime(frame_name: str) -> Image.Image:
    palette = PALETTES["slime"]
    index = _frame_index(frame_name)
    hop = _hop(frame_name)
    body_bob = -1 if index in (1, 3) else 0
    body_y = body_bob - hop
    walk = index in (2, 3)
    stride = 1 if index == 2 else (-1 if index == 3 else 0)
    image = Image.new("RGBA", (FRAME_W, FRAME_H), TRANSPARENT)
    draw = ImageDraw.Draw(image)

    left_foot = 16 + stride
    right_foot = 29 - stride
    for x in (left_foot, right_foot):
        draw.rectangle(
            (x, 40 - hop, x + 5, 46 - hop),
            fill=palette["shade"],
            outline=palette["outline"],
        )

    dome = [
        (9, 40 + body_y),
        (9, 34 + body_y),
        (11, 28 + body_y),
        (15, 23 + body_y),
        (20, 20 + body_y),
        (25, 18 + body_y),
        (30, 19 + body_y),
        (35, 23 + body_y),
        (38, 29 + body_y),
        (39, 35 + body_y),
        (39, 40 + body_y),
    ]
    draw.polygon(dome, fill=palette["body"], outline=palette["outline"])
    draw.polygon(
        [
            (12, 36 + body_y),
            (17, 38 + body_y),
            (33, 38 + body_y),
            (37, 35 + body_y),
            (37, 39 + body_y),
            (12, 39 + body_y),
        ],
        fill=palette["shade"],
    )
    draw.line(
        (15, 27 + body_y, 18, 24 + body_y, 21, 23 + body_y),
        fill=palette["highlight"],
        width=1,
    )

    eye_y = 29 + body_y
    if frame_name in ("idle_1", "walk_1"):
        draw.line((23, eye_y + 1, 25, eye_y + 1), fill=palette["outline"])
        draw.line((32, eye_y + 1, 34, eye_y + 1), fill=palette["outline"])
    else:
        draw.rectangle((23, eye_y, 25, eye_y + 2), fill=palette["outline"])
        draw.rectangle((32, eye_y, 35, eye_y + 2), fill=palette["outline"])
    draw.point((35, eye_y + 5), fill=palette["accent"])
    draw.point((36, eye_y + 5), fill=palette["accent"])

    if walk:
        draw.point((left_foot + 2, 44 - hop), fill=palette["highlight"])
    if _is_burst(frame_name):
        _draw_sparkles(draw, palette["accent"], hop)
    return image


def _draw_bot(frame_name: str) -> Image.Image:
    palette = PALETTES["bot"]
    index = _frame_index(frame_name)
    hop = _hop(frame_name)
    body_bob = -1 if index in (1, 3) else 0
    shift = body_bob - hop
    stride = 1 if index == 2 else (-1 if index == 3 else 0)
    image = Image.new("RGBA", (FRAME_W, FRAME_H), TRANSPARENT)
    draw = ImageDraw.Draw(image)

    left_foot = 14 + stride
    right_foot = 29 - stride
    for x in (left_foot, right_foot):
        draw.rectangle(
            (x, 39 - hop, x + 5, 46 - hop),
            fill=palette["shade"],
            outline=palette["outline"],
        )

    draw.line((24, 20 + shift, 24, 15 + shift), fill=palette["outline"], width=3)
    draw.line((24, 19 + shift, 24, 15 + shift), fill=palette["highlight"], width=1)
    draw.ellipse(
        (21, 11 + shift, 27, 17 + shift),
        fill=palette["accent"],
        outline=palette["outline"],
    )
    draw.rectangle(
        (10, 20 + shift, 37, 39 + shift),
        fill=palette["body"],
        outline=palette["outline"],
    )
    draw.rectangle(
        (13, 23 + shift, 34, 34 + shift),
        fill=palette["screen"],
        outline=palette["outline"],
    )
    draw.line(
        (15, 25 + shift, 18, 25 + shift),
        fill=palette["highlight"],
        width=1,
    )

    eye_y = 27 + shift
    if frame_name in ("idle_1", "walk_1"):
        draw.line((20, eye_y + 1, 23, eye_y + 1), fill=palette["accent"])
        draw.line((29, eye_y + 1, 33, eye_y + 1), fill=palette["accent"])
    else:
        draw.rectangle((20, eye_y, 23, eye_y + 2), fill=palette["accent"])
        draw.rectangle((29, eye_y, 33, eye_y + 2), fill=palette["accent"])
    draw.rectangle((29, 32 + shift, 32, 32 + shift), fill=palette["highlight"])
    draw.point((35, 24 + shift), fill=palette["highlight"])

    if _is_burst(frame_name):
        _draw_sparkles(draw, palette["accent"], hop)
    return image


def _draw_cat(frame_name: str) -> Image.Image:
    palette = PALETTES["cat"]
    index = _frame_index(frame_name)
    hop = _hop(frame_name)
    body_bob = -1 if index in (1, 3) else 0
    shift = body_bob - hop
    image = Image.new("RGBA", (FRAME_W, FRAME_H), TRANSPARENT)
    draw = ImageDraw.Draw(image)

    tail = [
        (15, 37 + shift),
        (10, 36 + shift),
        (8, 33 + shift),
        (8, 29 + shift),
        (10, 26 + shift),
        (14, 26 + shift),
        (16, 29 + shift),
    ]
    draw.line(tail, fill=palette["outline"], width=5, joint="curve")
    draw.line(tail, fill=palette["body"], width=3, joint="curve")

    if index == 2:
        paws = ((14, 40 - hop, 19, 46 - hop), (29, 38 - hop, 34, 44 - hop))
    elif index == 3:
        paws = ((14, 38 - hop, 19, 44 - hop), (29, 40 - hop, 34, 46 - hop))
    else:
        paws = ((14, 40 - hop, 19, 46 - hop), (29, 40 - hop, 34, 46 - hop))
    for box in paws:
        draw.rectangle(
            box, fill=palette["body"], outline=palette["outline"]
        )

    draw.rounded_rectangle(
        (11, 28 + shift, 36, 42 + shift),
        radius=6,
        fill=palette["body"],
        outline=palette["outline"],
    )
    head = [
        (20, 25 + shift),
        (23, 17 + shift),
        (29, 22 + shift),
        (34, 16 + shift),
        (39, 22 + shift),
        (40, 28 + shift),
        (38, 33 + shift),
        (33, 35 + shift),
        (26, 34 + shift),
        (21, 30 + shift),
    ]
    draw.polygon(head, fill=palette["body"], outline=palette["outline"])
    draw.polygon(
        [(24, 21 + shift), (25, 19 + shift), (28, 22 + shift)],
        fill=palette["accent"],
    )
    draw.polygon(
        [(34, 21 + shift), (35, 19 + shift), (37, 22 + shift)],
        fill=palette["accent"],
    )
    draw.line(
        (25, 26 + shift, 27, 26 + shift),
        fill=palette["outline"],
        width=2,
    )
    draw.rectangle(
        (33, 25 + shift, 35, 28 + shift), fill=palette["outline"]
    )
    draw.point((39, 29 + shift), fill=palette["accent"])
    draw.point((34, 30 + shift), fill=palette["accent"])
    draw.line(
        (14, 32 + shift, 17, 32 + shift),
        fill=palette["highlight"],
        width=1,
    )

    if _is_burst(frame_name):
        _draw_sparkles(draw, palette["accent"], hop)
    return image


DRAWERS = {
    "slime": _draw_slime,
    "bot": _draw_bot,
    "cat": _draw_cat,
}


def generate_frames(pet_name: str) -> list[Image.Image]:
    """Return the six named RGBA animation frames for one pet."""
    drawer = DRAWERS[pet_name]
    return [drawer(frame_name) for frame_name in FRAME_NAMES]


def _make_strip(frames: list[Image.Image]) -> Image.Image:
    strip = Image.new("RGBA", (FRAME_W * len(frames), FRAME_H), TRANSPARENT)
    for index, frame in enumerate(frames):
        strip.alpha_composite(frame, (index * FRAME_W, 0))
    return strip


def _write_preview(
    pet_name: str, frames: list[Image.Image], scale: int
) -> Path:
    native = _make_strip(frames)
    enlarged = native.resize(
        (native.width * scale, native.height * scale),
        resample=Image.Resampling.NEAREST,
    )
    gap = 8
    height = max(native.height, enlarged.height)
    sheet = Image.new(
        "RGBA", (native.width + gap + enlarged.width, height), TRANSPARENT
    )
    sheet.alpha_composite(native, (0, (height - native.height) // 2))
    sheet.alpha_composite(
        enlarged, (native.width + gap, (height - enlarged.height) // 2)
    )
    with tempfile.NamedTemporaryFile(
        prefix=f"ronlab-pet-{pet_name}-", suffix=f"-{scale}x.png", delete=False
    ) as preview_file:
        preview_path = Path(preview_file.name)
    sheet.save(preview_path)
    return preview_path


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate hard-pixel desk-pet sprite frames."
    )
    parser.add_argument(
        "--pet",
        choices=(*PET_NAMES, "all"),
        default="all",
        help="Pet to generate (default: all)",
    )
    parser.add_argument(
        "--format",
        choices=("frames", "strip", "both"),
        default="frames",
        help="Write named frames, a horizontal strip, or both (default: frames)",
    )
    parser.add_argument(
        "--scale",
        type=positive_int,
        help="Also write a side-by-side 1x/enlarged preview to the system temp directory",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Sprite library directory (default: {DEFAULT_OUTPUT_DIR})",
    )
    args = parser.parse_args()

    pet_names = PET_NAMES if args.pet == "all" else (args.pet,)
    for pet_name in pet_names:
        frames = generate_frames(pet_name)
        pet_dir = args.output_dir / pet_name
        if args.format in ("frames", "both"):
            pet_dir.mkdir(parents=True, exist_ok=True)
            for frame_name, frame in zip(FRAME_NAMES, frames):
                frame.save(pet_dir / f"{frame_name}.png")
        if args.format in ("strip", "both"):
            pet_dir.mkdir(parents=True, exist_ok=True)
            _make_strip(frames).save(pet_dir / "strip.png")
        print(f"Generated {pet_name} ({args.format}) in {pet_dir}")
        if args.scale is not None:
            print(f"Preview: {_write_preview(pet_name, frames, args.scale)}")


if __name__ == "__main__":
    main()
