"""Stage profile-specific LittleFS inputs before PlatformIO build tasks."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


Import("env")


def project_path(value):
    path = Path(value)
    if not path.is_absolute():
        path = project_dir / path
    return path.resolve()


project_dir = Path(env.subst("$PROJECT_DIR")).resolve()
profile = env.subst("$PIOENV")
staging_root = (project_dir / ".pio" / "staged_fs").resolve()
staged_dir = (staging_root / profile).resolve()
if staging_root not in staged_dir.parents:
    raise RuntimeError(f"Invalid staged filesystem path: {staged_dir}")

deck_source_value = env.GetProjectOption("custom_deck_source", "")
deck_fallback_value = env.GetProjectOption("custom_deck_fallback", "")
deck_source = project_path(deck_source_value) if deck_source_value else None
deck_fallback = project_path(deck_fallback_value) if deck_fallback_value else None

if deck_source and deck_source.is_file():
    resolved_deck = deck_source
elif deck_fallback and deck_fallback.is_file():
    resolved_deck = deck_fallback
else:
    choices = [str(path) for path in (deck_source, deck_fallback) if path]
    raise FileNotFoundError(
        "No profile deck found; checked: " + (", ".join(choices) or "(none configured)")
    )

if staged_dir.exists():
    shutil.rmtree(staged_dir)
staged_dir.mkdir(parents=True)
staged_cards = staged_dir / "cards.json"
shutil.copy2(resolved_deck, staged_cards)

pet_preset = env.GetProjectOption("custom_pet_preset", "none").strip()
staged_pet_dir = staged_dir / "pet"
if pet_preset.lower() != "none":
    pet_library = project_dir / "assets" / "pet"
    packer = project_dir / "scripts" / "pack_pet.py"
    subprocess.check_call(
        [
            sys.executable,
            str(packer),
            "--library",
            str(pet_library),
            "--out-dir",
            str(staged_pet_dir),
            "--cards-json",
            str(staged_cards),
            "--preset",
            pet_preset,
        ],
        cwd=str(project_dir),
    )
    pet_source_description = f"preset '{pet_preset}' from {pet_library}"
else:
    pet_source = project_dir / "data" / "pet"
    pet_files = sorted(pet_source.glob("*.bin")) if pet_source.is_dir() else []
    staged_pet_dir.mkdir(parents=True, exist_ok=True)
    for pet_file in pet_files:
        shutil.copy2(pet_file, staged_pet_dir / pet_file.name)
    pet_source_description = str(pet_source)
    if not pet_files:
        print(
            f"Warning: no .bin pet assets found in {pet_source}; "
            "the desk-pet card may be unpopulated."
        )

env.Replace(PROJECT_DATA_DIR=str(staged_dir))

# Define string macros OS-agnostically so Windows and Linux sh never strip quotes.
profile_name = env.GetProjectOption("custom_profile_name", "").strip()
if not profile_name:
    profile_name = "portable" if profile == "portable" else "homelab"
defines = [("FW_PROFILE_NAME", env.StringifyMacro(profile_name))]

fw_version = (
    os.environ.get("PLATFORMIO_FW_VERSION", "").strip()
    or env.GetProjectOption("custom_fw_version", "").strip()
)
if fw_version:
    fw_version = fw_version.lstrip("v")
    defines.append(("FW_VERSION", env.StringifyMacro(fw_version)))
env.Append(CPPDEFINES=defines)

# Generate flash-resident X.509 root CA bundle header for GitHub HTTPS OTA.
crt_out_dir = (project_dir / ".pio" / "generated").resolve()
crt_header = crt_out_dir / "x509_crt_bundle_data.h"
crt_gen = project_dir / "scripts" / "gen_crt_bundle.py"
if crt_gen.is_file():
    if not crt_header.is_file():
        subprocess.check_call(
            [sys.executable, str(crt_gen), "--out", str(crt_header)],
            cwd=str(project_dir),
        )
    env.Append(CPPPATH=[str(crt_out_dir)])
else:
    print(f"Warning: {crt_gen} not found; TLS CA bundle header not generated.")
staged_files = sorted(
    str(path.relative_to(staged_dir)).replace("\\", "/")
    for path in staged_dir.rglob("*")
    if path.is_file()
)
print(f"Resolved deck source: {resolved_deck}")
print(f"Pet asset source: {pet_source_description}")
print(f"Staged LittleFS directory: {staged_dir}")
print(f"Staged files: {', '.join(staged_files) if staged_files else '(none)'}")
