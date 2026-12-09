"""Well names and layouts for a standard 96-well plate (8 rows x 12 columns)."""

from __future__ import annotations

import hashlib
import random

ROWS = "ABCDEFGH"
COLUMNS = tuple(range(1, 13))
# Column-major (A1, B1, ... H1, A2, ...), the order an 8-channel head fills a plate.
WELLS: tuple[str, ...] = tuple(f"{row}{col}" for col in COLUMNS for row in ROWS)


def is_edge(well: str) -> bool:
    """Outer ring of the plate: these wells lose water fastest (the edge effect)."""
    row, col = well[0], int(well[1:])
    return row in (ROWS[0], ROWS[-1]) or col in (COLUMNS[0], COLUMNS[-1])


def randomised_layout(logical: list[str], *, seed: str) -> dict[str, str]:
    """Map logical well IDs to physical wells, shuffled reproducibly per plate.

    Why: conditions laid out in order (replicates side by side, low to high
    nitrate across the plate) line up with the edge effect, so a plate effect
    looks like a treatment effect. Shuffling breaks that link. The seed names
    the plate (e.g. "campaign-7:plate-3"), so the map can be rebuilt and is
    recorded with the plate's data.
    """
    if len(logical) > len(WELLS):
        raise ValueError(f"a plate has {len(WELLS)} wells, asked for {len(logical)}")
    if len(set(logical)) != len(logical):
        raise ValueError("logical well IDs must be unique")
    rng = random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))
    physical = list(WELLS)
    rng.shuffle(physical)
    return dict(zip(logical, physical, strict=False))
