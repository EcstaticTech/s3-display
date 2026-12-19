"""Build, leak-check, and package ronlab-display portable release artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BOARD_CONFIG = PROJECT_ROOT / "include" / "board_config.h"
BUILD_DIR = PROJECT_ROOT / ".pio" / "build" / "portable"
STAGED_FS_DIR = PROJECT_ROOT / ".pio" / "staged_fs" / "portable"
PAGES_MANIFEST = PROJECT_ROOT / "docs" / "flash" / "manifest.json"
SECRETS_HEADER = PROJECT_ROOT / "include" / "secrets.h"

# Verified from .pio/build/portable/partitions.bin (default_16MB.csv on ESP32-S3)
OFFSETS = {
    "bootloader.bin": 0x0000,   # 0
    "partitions.bin": 0x8000,   # 32768
    "boot_app0.bin": 0xE000,    # 57344 (otadata)
    "firmware.bin": 0x10000,    # 65536 (app0)
    "littlefs.bin": 0xC90000,   # 13172736 (spiffs / LittleFS, size 0x360000 = 3538944)
}

# Allowed public/AP literals that match RFC1918 or generic patterns
ALLOWED_PRIVATE_IPS = {
    "192.168.4.1",  # WiFiManager captive portal AP address
}

PRIVATE_IPV4_RE = re.compile(
    rb"(?<![0-9])("
    rb"10\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    rb"|172\.(?:1[6-9]|2\d|3[01])\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    rb"|192\.168\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    rb")(?![0-9])"
)

MAC_RE = re.compile(rb"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
ALLOWED_MACS = {
    "00:00:00:00:00:00",
    "FF:FF:FF:FF:FF:FF",
    "ff:ff:ff:ff:ff:ff",
}

FORBIDDEN_SUBSTRINGS = [
    b"homelab.local.json",
    b"homelab-dev.json",
    b"include/secrets.h",
]


def parse_fw_version() -> str:
    text = BOARD_CONFIG.read_text(encoding="utf-8")
    match = re.search(r'#define\s+FW_VERSION\s+"([^"]+)"', text)
    if not match:
        raise RuntimeError(f"Could not find FW_VERSION in {BOARD_CONFIG}")
    return match.group(1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_secret_values(secrets_path: Path) -> list[bytes]:
    if not secrets_path.is_file():
        return []
    values: list[bytes] = []
    text = secrets_path.read_text(encoding="utf-8", errors="ignore")
    for match in re.finditer(r'#define\s+\w+\s+"([^"]+)"', text):
        raw = match.group(1).strip()
        if len(raw) >= 4:
            values.append(raw.encode("utf-8"))
    return values


def find_boot_app0(explicit: str | None) -> Path | None:
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.is_file() else None

    pio_home = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
    candidates = [
        pio_home / "packages" / "framework-arduinoespressif32" / "tools" / "partitions" / "boot_app0.bin",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def scan_bytes_for_leaks(label: str, data: bytes, secret_values: list[bytes]) -> list[str]:
    findings: list[str] = []

    for match in PRIVATE_IPV4_RE.finditer(data):
        ip_str = match.group(1).decode("ascii", errors="ignore")
        if ip_str not in ALLOWED_PRIVATE_IPS:
            findings.append(f"{label}: private IPv4 literal found ({ip_str})")

    for match in MAC_RE.finditer(data):
        mac_str = match.group(0).decode("ascii", errors="ignore")
        if mac_str not in ALLOWED_MACS:
            findings.append(f"{label}: MAC address literal found ({mac_str})")

    for token in FORBIDDEN_SUBSTRINGS:
        if token in data:
            findings.append(f"{label}: forbidden reference found ({token.decode('ascii')})")

    for secret in secret_values:
        if secret in data:
            # Never print the secret value itself
            findings.append(f"{label}: value matching include/secrets.h macro detected")

    return findings


def run_leak_check(out_dir: Path, staged_dir: Path) -> None:
    secret_values = extract_secret_values(SECRETS_HEADER)
    targets: list[Path] = []

    if staged_dir.is_dir():
        targets.extend(sorted(p for p in staged_dir.rglob("*") if p.is_file()))

    for name in sorted(p for p in out_dir.iterdir() if p.is_file()):
        if name.suffix.lower() in {".bin", ".json", ".txt"}:
            targets.append(name)

    findings: list[str] = []
    for path in targets:
        data = path.read_bytes()
        findings.extend(scan_bytes_for_leaks(str(path.relative_to(PROJECT_ROOT)), data, secret_values))

    if findings:
        print("LEAK CHECK FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        raise SystemExit(1)

    print(f"Leak check passed across {len(targets)} artifact(s).")


def build_manifests(
    *,
    tag: str,
    version: str,
    repo: str,
    out_dir: Path,
    fw_name: str,
    fs_name: str,
    fw_sha: str,
    fs_sha: str,
    update_pages_manifest: bool,
) -> dict:
    base_url = f"https://github.com/{repo}/releases/download/{tag}"

    ota_manifest = {
        "schema": 1,
        "profile": "portable",
        "version": version,
        "url": f"{base_url}/{fw_name}",
        "sha256": fw_sha,
        "fw_version": version,
        "fw_url": f"{base_url}/{fw_name}",
        "fw_sha256": fw_sha,
        "fs_version": version,
        "fs_url": f"{base_url}/{fs_name}",
        "fs_sha256": fs_sha,
    }
    ota_path = out_dir / "ota-manifest.json"
    ota_path.write_text(json.dumps(ota_manifest, indent=2) + "\n", encoding="utf-8")

    flash_manifest = {
        "name": "ronlab-display (portable)",
        "version": version,
        "home_assistant_domain": "ronlab_display",
        "new_install_prompt_erase": False,
        "builds": [
            {
                "chipFamily": "ESP32-S3",
                "parts": [
                    {"path": f"{base_url}/bootloader.bin", "offset": OFFSETS["bootloader.bin"]},
                    {"path": f"{base_url}/partitions.bin", "offset": OFFSETS["partitions.bin"]},
                    {"path": f"{base_url}/boot_app0.bin", "offset": OFFSETS["boot_app0.bin"]},
                    {"path": f"{base_url}/{fw_name}", "offset": OFFSETS["firmware.bin"]},
                    {"path": f"{base_url}/{fs_name}", "offset": OFFSETS["littlefs.bin"]},
                ],
            }
        ],
    }
    flash_out_path = out_dir / "manifest.json"
    flash_out_path.write_text(json.dumps(flash_manifest, indent=2) + "\n", encoding="utf-8")

    # Same-origin relative paths for GitHub Pages to avoid cross-origin CORS blocks on ESP Web Tools.
    pages_flash_manifest = {
        "name": "ronlab-display (portable)",
        "version": version,
        "home_assistant_domain": "ronlab_display",
        "new_install_prompt_erase": False,
        "builds": [
            {
                "chipFamily": "ESP32-S3",
                "parts": [
                    {"path": "./bootloader.bin", "offset": OFFSETS["bootloader.bin"]},
                    {"path": "./partitions.bin", "offset": OFFSETS["partitions.bin"]},
                    {"path": "./boot_app0.bin", "offset": OFFSETS["boot_app0.bin"]},
                    {"path": f"./{fw_name}", "offset": OFFSETS["firmware.bin"]},
                    {"path": f"./{fs_name}", "offset": OFFSETS["littlefs.bin"]},
                ],
            }
        ],
    }

    if update_pages_manifest:
        PAGES_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        PAGES_MANIFEST.write_text(json.dumps(pages_flash_manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Updated {PAGES_MANIFEST.relative_to(PROJECT_ROOT)}")

    return ota_manifest


def package_companion(out_dir: Path, *, tag: str) -> Path:
    build_root = PROJECT_ROOT / "build" / "companion-pyinstaller"
    dist_root = out_dir / "companion-dist"
    if build_root.exists():
        shutil.rmtree(build_root)
    if dist_root.exists():
        shutil.rmtree(dist_root)

    sep = ";" if os.name == "nt" else ":"
    seed_deck = (PROJECT_ROOT / "decks" / "portable-seed.json").resolve()
    entry_script = (PROJECT_ROOT / "companion" / "tray_app.py").resolve()
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "ronlab-display-companion",
        "--workpath",
        str(build_root.resolve()),
        "--specpath",
        str(build_root.resolve()),
        "--distpath",
        str(dist_root.resolve()),
        "--add-data",
        f"{seed_deck}{sep}decks",
        str(entry_script),
    ]
    print("Running PyInstaller:", " ".join(cmd))
    subprocess.check_call(cmd, cwd=str(PROJECT_ROOT))

    exe_name = "ronlab-display-companion.exe" if os.name == "nt" else "ronlab-display-companion"
    exe_path = dist_root / exe_name
    if not exe_path.is_file():
        raise FileNotFoundError(f"Expected PyInstaller output not found: {exe_path}")

    archive_path = out_dir / "ronlab-display-companion-win64.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(exe_path, arcname=exe_name)
        zf.write(
            PROJECT_ROOT / "decks" / "portable-seed.json",
            arcname="decks/portable-seed.json",
        )
        zf.write(PROJECT_ROOT / "README.md", arcname="README.md")

    # Optional Inno Setup compile if an .iss file exists
    iss_files = sorted(PROJECT_ROOT.glob("companion/*.iss"))
    iscc = shutil.which("iscc")
    if iss_files and iscc:
        subprocess.check_call([iscc, f"/DMyAppVersion={tag.lstrip('v')}", str(iss_files[0])])

    shutil.rmtree(dist_root, ignore_errors=True)
    return archive_path


def write_checksums(out_dir: Path) -> None:
    lines: list[str] = []
    for path in sorted(p for p in out_dir.iterdir() if p.is_file() and p.name != "SHA256SUMS.txt"):
        lines.append(f"{sha256_file(path)}  {path.name}")
    (out_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Release tag (e.g. v0.2.1)")
    parser.add_argument("--repo", default="EcstaticTech/s3-display", help="GitHub owner/repo")
    parser.add_argument("--out-dir", default="dist/portable-release", help="Output artifact directory")
    parser.add_argument("--skip-build", action="store_true", help="Reuse existing .pio/build/portable binaries")
    parser.add_argument("--skip-companion", action="store_true", help="Skip PyInstaller companion packaging")
    parser.add_argument("--boot-app0", help="Explicit path to boot_app0.bin")
    parser.add_argument("--update-pages-manifest", action="store_true", help="Write docs/flash/manifest.json")
    parser.add_argument("--dry-run", action="store_true", help="Allow missing boot_app0.bin with warning")
    args = parser.parse_args()

    default_ver = parse_fw_version()
    tag = args.tag or f"v{default_ver}"
    version = tag.lstrip("v")
    out_dir = (PROJECT_ROOT / args.out_dir).resolve()

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    if not args.skip_build:
        pio = shutil.which("pio") or sys.executable
        base_cmd = [pio] if shutil.which("pio") else [sys.executable, "-m", "platformio"]
        subprocess.check_call([*base_cmd, "run", "-e", "portable"], cwd=str(PROJECT_ROOT))
        subprocess.check_call([*base_cmd, "run", "-e", "portable", "-t", "buildfs"], cwd=str(PROJECT_ROOT))

    fw_src = BUILD_DIR / "firmware.bin"
    fs_src = BUILD_DIR / "littlefs.bin"
    bl_src = BUILD_DIR / "bootloader.bin"
    pt_src = BUILD_DIR / "partitions.bin"
    for req in (fw_src, fs_src, bl_src, pt_src):
        if not req.is_file():
            raise FileNotFoundError(f"Missing required build output: {req}")

    fw_name = f"ronlab-display-portable-fw-{tag}.bin"
    fs_name = f"ronlab-display-portable-fs-{tag}.bin"

    shutil.copy2(fw_src, out_dir / fw_name)
    shutil.copy2(fs_src, out_dir / fs_name)
    shutil.copy2(bl_src, out_dir / "bootloader.bin")
    shutil.copy2(pt_src, out_dir / "partitions.bin")

    boot_app0_src = find_boot_app0(args.boot_app0)
    if boot_app0_src:
        shutil.copy2(boot_app0_src, out_dir / "boot_app0.bin")
    elif args.dry_run:
        print("Warning: boot_app0.bin not found locally; skipped in --dry-run mode.")
    else:
        raise FileNotFoundError(
            "Could not locate boot_app0.bin; pass --boot-app0 or install espressif32 framework."
        )

    fw_sha = sha256_file(out_dir / fw_name)
    fs_sha = sha256_file(out_dir / fs_name)

    build_manifests(
        tag=tag,
        version=version,
        repo=args.repo,
        out_dir=out_dir,
        fw_name=fw_name,
        fs_name=fs_name,
        fw_sha=fw_sha,
        fs_sha=fs_sha,
        update_pages_manifest=args.update_pages_manifest,
    )

    if not args.skip_companion:
        package_companion(out_dir, tag=tag)

    run_leak_check(out_dir, STAGED_FS_DIR)
    write_checksums(out_dir)

    print(f"Portable release artifacts ready in {out_dir}")
    for path in sorted(out_dir.iterdir()):
        if path.is_file():
            print(f"  {path.name} ({path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
