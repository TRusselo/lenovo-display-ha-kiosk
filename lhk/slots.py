"""Are both slots' firmware the same? Checked from the stock backup before flashing.

The tool flashes slot A and makes it active, unless the case below sends it to
slot B. It never writes the per-slot firmware below. On a display that was
running from slot B, slot A could still hold older firmware from before the
update that moved it to B, and the 2021 userdebug system might then fail to
boot on it. On healthy units both slots match: confirmed on two SD-8501F
backups.

Which slot gets flashed (GitHub issues 1, 5 and 9):
- Running slot A: slot A. Slot A's own firmware is what's starting it now.
- Running slot B, same bootloader chain in both: slot A. Different radio
  firmware alone (dsp, modem, drm, bluetooth) is only a note: one SD-8 running
  slot B with older radio firmware in A started and worked after flashing.
- Running slot B, different bootloader chain in A: slot B, whose chain is the
  one starting the display. Slot A keeps its stock system as the fallback
  (issue 9: slot A had the 2020 chain, slot B Lenovo's final 2021 one).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

# The A/B partitions the tool never flashes: the bootloader chain, then the
# firmware each display keeps (its own 8" stock dsp/modem/drm/bluetooth).
BOOT_CHAIN = ["sbl1", "aboot", "tz", "rpm", "keymaster", "cmnlib", "devcfg", "oem_bootloader"]
RADIO = ["dsp", "modem", "drm", "bluetooth"]
SLOT_FIRMWARE = BOOT_CHAIN + RADIO


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def has_slot_backup(parts_dir: Path) -> bool:
    return all((Path(parts_dir) / f"{b}_{s}.bin").exists() for b in SLOT_FIRMWARE for s in "ab")


def differing_slots(parts_dir: Path) -> list[str]:
    parts = Path(parts_dir)
    return [b for b in SLOT_FIRMWARE
            if _digest(parts / f"{b}_a.bin") != _digest(parts / f"{b}_b.bin")]
