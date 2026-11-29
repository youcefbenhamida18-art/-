"""Export the in-code catalogue to JSON (for docs/tooling/CI)."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .library import CATALOGUE, validate_catalogue


def main() -> int:
    problems = validate_catalogue()
    payload = {
        "_comment": "Generated from studio/assets/library.py — do not edit by hand.",
        "policy": {"min_quality": 9, "note": "no entry below 9/10, licence must be documented"},
        "problems": problems,
        "entries": [asdict(e) for e in CATALOGUE],
    }
    Path(__file__).with_name("catalogue.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"exported {len(CATALOGUE)} entries · problems: {len(problems)}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
