# Desk Pet Asset Specification

## Supported files

- **Backdrops:** `assets/pet/backdrops/<name>.png`, a 320 x 170 PNG.
- **Sprites:** `assets/pet/sprites/<pet>/strip.png`, a 288 x 48 PNG containing
  six horizontal 48 x 48 frames; **or** six 48 x 48 PNGs named `idle_0.png`,
  `idle_1.png`, `walk_0.png`, `walk_1.png`, `burst_0.png`, and `burst_1.png`.

## Sprite standards

- Use transparent RGBA (`#00000000`) backgrounds and hard integer pixels; do
  not anti-alias.
- Characters face right by default. Firmware flips them horizontally during
  `PATROL`.
- Anchor the feet/base at **y = 46** in `idle_*` and `walk_*` frames, leaving
  1-2 px of bottom padding within the 48 x 48 canvas.
  `burst_*` frames may hop upward by 2-4 px.

## Storage and packing

A raw 320 x 170 RGB565 backdrop uses about 108.8 KB (106.3 KiB) in LittleFS;
keep the flash budget in mind. Procedural scene configs are the preferred
direction for upcoming scenes.

## Procedural scene JSON

Scene presets are compact, deterministic descriptions intended for native
320 x 170 rendering instead of storing a raw RGB565 backdrop. Keep each
serialized scene around 100-200 bytes. `assets/pet/scenes.json` is a JSON array
of scene objects:

| Field | Type | Meaning |
| --- | --- | --- |
| `version` | integer | Required schema version `1` |
| `id` | string | Required short lowercase slug, unique within the file |
| `pattern` | string | Required: `solid`, `dither_grad`, `hills`, `starfield`, or `checker` |
| `colors` | object | Required `sky`, `horizon`, and `ground`; optional `accent`; values are `#RRGGBB` |
| `seed` | integer | Optional deterministic layout seed; default `0` |
| `horizon_y` | integer | Optional ground/horizon row from `0` through `169`; default `126` |
| `cell_size` | integer | Optional positive checker cell size; default `16` |

`horizon_y` is the first ground row for `solid`, `dither_grad`, `starfield`,
and `checker`. `hills` uses it as the reference height for the two hill
silhouettes. `hills` and `starfield` require `colors.accent`; the other patterns
do not use it.

The renderer uses these portable rules:

- `solid` fills with `sky`, then fills rows `horizon_y` through `169` with
  `ground`.
- `dither_grad` uses the 4 x 4 Bayer matrix
  `[[0,8,2,10],[12,4,14,6],[3,11,1,9],[15,7,13,5]]`. Above the horizon,
  calculate `level = floor(y * 16 / horizon_y)`; use `horizon` when
  `Bayer[y mod 4][x mod 4] < level`, otherwise `sky`. Rows at or below the
  horizon are `ground`. If `horizon_y` is zero, the canvas is all ground.
- `hills` draws an `accent` far hill and a `ground` near hill over `sky`.
  Their sampled sine/cosine contours use `phase = 2*pi*(seed mod 360)/360`;
  the far row is
  `floor(horizon_y - 20 + 9*sin(2*pi*x/320 + phase) + 0.5)` and the near
  row is `floor(horizon_y - 8 + 12*cos(2*pi*x/320 + phase) + 0.5)`. Clamp
  both rows to `0..169`.
- `starfield` starts its 32-bit LCG state at `seed mod 2^32`. For each of 48
  stars, advance with
  `state = (1664525 * state + 1013904223) mod 2^32`; take
  `x = (state >> 16) mod 320`, advance again, and take
  `y = (state >> 16) mod horizon_y`. Stars use `accent`; rows from the horizon
  down use `ground`. No stars are drawn when `horizon_y` is zero.
- `checker` alternates `sky` and `horizon` using
  `((x // cell_size + y // cell_size) mod 2)` above the `ground` floor.

For a larger future on-screen pet, prefer integer 2x rendering (96 x 96 on
screen) while keeping stored frames at 48 x 48. This avoids uneven pixel
scaling from non-integer factors such as 1.5x or 2.5x.

See `python scripts/pack_pet.py --help` for current options. The help command
was smoke-checked with `.venv\Scripts\python.exe scripts\pack_pet.py --help`.
For example, `python scripts/pack_pet.py --preset midnight-cat` writes
`data/pet/bg.bin` and `data/pet/sprite.bin` by default.
