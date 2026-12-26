# Z50II-C103-slim — Z50II Plugin Slim Build

> **Target**: Nikon Z50II stock firmware **C1.03**.
> **Package**: pure differential SAPLUGIN v6 artifact, built from clean-room `AGPL-3.0-or-later` source — contains no Nikon firmware bytes, keys, or third-party model weights.

## Artifact

- **File**: `Z50II-C103-slim.zplugin`
- **Size**: `98,025 B`
- **SHA-256**: `55bbc2a5dd84e6a45bb7693a7da48e369bc857ca02c3866d7e796ffbb391acfd`
- **Replay result SHA-256**: `d6de8449ce1af12f4f353ad9e75bc2d16904fc64c164c2ec0adf26c53c7667e6`
- **Payload**: `91,704 / 261,888 B` pure read-only, `19` hooks, `9` native bilingual menus

## Included Features

- `gate` + `fwver`: native menu gate, firmware page status badge and shutter count
- `shutter_sound`: custom electronic shutter sounds, SD WAV scanning and shutter volume
- `force_es`: forced electronic shutter
- `high_speed_raw`: `(C15/C30)RAW Saving` and pre-release duration extension
- `battery_pct`: battery percentage / bars HUD
- `ai_models`: dynamic SD bird model scanning and other subject detection models

The experimental C60/C120 high-speed burst path was abandoned and is not included.

## Verification

- Offline build, replay and release audit passed; reproduced package hash matches the artifact above.
- Flashed over COM10 via `revert -> check -> install -> status`, with the camera reporting the same forward SHA-256.
- User confirmed after power-off/restart on Z50II C1.03 on 2026-12-27 that menu display and all included functions work normally.

## Flashing Reminder

1. Confirm the camera runs **Z50II C1.03**.
2. Always revert any active plugin first; never stack `.zplugin` packages.
3. Keep battery above 50%, flash, power off, unplug USB, then power on and verify.