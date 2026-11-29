"""Fetch the rigged fight characters the 3D engine needs.

``assets/characters/`` is git-ignored (assets are never committed), so a fresh
clone has no fighters and every ``fight3d`` shot would fall back to the NPR
preview. This script pulls the three Mixamo rigs from the three.js examples
(MIT licence) through the GitHub **blob API** — ``raw.githubusercontent.com`` is
blocked in some sandboxes, the blob API is not — verifies every byte against the
recorded git blob SHA, and unpacks them.

    python scripts/fetch_assets.py            # fetch what is missing
    python scripts/fetch_assets.py --verify   # only check what is on disk
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "assets" / "characters"

# repo path → (file name, git blob sha, size, role)
ASSETS = {
    "Soldier.glb": ("1788f122d03bec6c3c634e7625e6cdfa960eef49", 2160468, "البطل المدرّع — 49 مفصلاً، 4 مقاطع"),
    "Xbot.glb": ("3805d73e7c9cecef16f69dd0b0f1ce649f69c653", 2930032, "خصم رشيق — 67 مفصلاً، 7 مقاطع"),
    "Michelle.glb": ("d5ff31b73e59aa33505e14922f93bbbbb045a1a2", 3276888, "الحليف — 65 مفصلاً، لوحة نحاسية"),
}
# نموذج أنمي VRM (VRoid) من أمثلة three-vrm — مادة MToon، وجه وعيون وشعر منفصلون.
# يُجلب اختيارياً: النموذج عيّنة من pixiv/three-vrm، راجع شروط عيّنات VRoid قبل
# النشر التجاري. الافتراضي يبقى الأصول MIT من three.js.
ANIME = {
    "Aoi.vrm": ("pixiv/three-vrm",
                "packages/three-vrm/examples/models/VRM1_Constraint_Twist_Sample.vrm",
                "8ee8717df1af676c4ab89c2344d5bcd907d039f9", 10776032),
}

API = "https://api.github.com/repos/mrdoob/three.js"
LICENCE = ("MIT (three.js examples). Mixamo rigs, redistributed by three.js — "
           "free for commercial use under the three.js examples licence.")


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": "aniforge-fetch-assets",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def blob_sha(path: Path) -> str:
    """git blob hash: sha1('blob <size>\\0' + bytes) — this is what the API lists."""
    data = path.read_bytes()
    h = hashlib.sha1()
    h.update(b"blob %d\x00" % len(data))
    h.update(data)
    return h.hexdigest()


def fetch(name: str, sha: str, size: int, force: bool = False) -> Path:
    DEST.mkdir(parents=True, exist_ok=True)
    dest = DEST / name
    if dest.exists() and not force and blob_sha(dest) == sha:
        print(f"  {name}: already present ({size / 1e6:.2f} MB)")
        return dest
    print(f"  {name}: downloading {size / 1e6:.2f} MB …")
    doc = _get(f"{API}/git/blobs/{sha}")
    raw = base64.b64decode(doc["content"])
    if len(raw) != size:
        raise SystemExit(f"{name}: expected {size} bytes, got {len(raw)}")
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(raw)
    if blob_sha(tmp) != sha:
        raise SystemExit(f"{name}: checksum mismatch — refusing to install")
    tmp.replace(dest)
    print(f"  {name}: ok · sha256 {_sha256(dest)[:16]}")
    return dest


def fetch_anime(force: bool = False) -> Path | None:
    """جلب نموذج الأنمي (VRM) من مستودع three-vrm عبر blob API."""
    for name, (repo, path, sha, size) in ANIME.items():
        dest = DEST / name
        if dest.exists() and not force and blob_sha(dest) == sha:
            print(f"  {name}: already present ({size / 1e6:.2f} MB)")
            return dest
        print(f"  {name}: downloading {size / 1e6:.2f} MB from {repo} …")
        doc = _get(f"https://api.github.com/repos/{repo}/git/blobs/{sha}")
        raw = base64.b64decode(doc["content"])
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(raw)
        if blob_sha(tmp) != sha or len(raw) != size:
            raise SystemExit(f"{name}: checksum mismatch — refusing to install")
        tmp.replace(dest)
        print(f"  {name}: ok · sha256 {_sha256(dest)[:16]}")
        return dest
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true", help="only verify what is on disk")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--with-anime", action="store_true",
                    help="also fetch the VRM anime model (pixiv/three-vrm sample)")
    args = ap.parse_args()

    print(f"characters → {DEST}")
    missing = []
    for name, (sha, size, role) in ASSETS.items():
        dest = DEST / name
        if args.verify:
            ok = dest.exists() and blob_sha(dest) == sha
            print(f"  {'ok ' if ok else 'MISSING'} {name} ({role})")
            if not ok:
                missing.append(name)
            continue
        try:
            fetch(name, sha, size, force=args.force)
        except Exception as exc:  # noqa: BLE001
            print(f"  {name}: FAILED — {exc}")
            missing.append(name)

    if args.with_anime and not args.verify:
        try:
            fetch_anime(force=args.force)
        except Exception as exc:  # noqa: BLE001
            print(f"  anime rig: FAILED — {exc} (optional: fights fall back to the MIT rigs)")

    if missing:
        print("\nmissing: " + ", ".join(missing))
        print("The studio still runs: fight shots fall back to the NPR preview.")
        return 1
    print(f"\nAll rigs present. Licence: {LICENCE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
