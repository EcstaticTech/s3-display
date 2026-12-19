# ronlab-display — Hot-Start Cheat Sheet

Quick PowerShell commands for daily dev, desk-pet customization, and flashing.

## 1. Environment & Companion App

    .\.venv\Scripts\Activate.ps1                # Activate Python venv
    python companion\tray_app.py                # Launch Windows tray companion (Desk Pet switcher + serial)

## 2. Desk-Pet Assets (No Firmware Touch)

    python scripts\gen_pet_shapes.py --pet all --scale 2          # Regenerate bot/cat/slime + 2x preview
    python scripts\render_scene.py --list                         # List procedural scenes
    python scripts\render_scene.py --id all --pet bot --scale 2   # Render all 5 scene previews to %TEMP%
    python scripts\pack_pet.py --list                             # List available pets & legacy backdrops
    python scripts\pack_pet.py --pet slime --backdrop plains      # Stage pet + backdrop into data\pet\*.bin

## 3. Flash to T-Display-S3

    pio run -t uploadfs     # Push data\pet\*.bin (LittleFS only — use after staging a pet/scene)
    pio run -t upload       # Flash C++ firmware (only needed when src\ or include\ changes)

## 4. Tests

    python -m unittest discover -s tests -v     # Run companion & desk-pet unit tests

## Wipes NVS + flash completely so portable boots with zero saved Wi-Fi
pio run -e portable -t erase
pio run -e portable -t upload
pio run -e portable -t uploadfs