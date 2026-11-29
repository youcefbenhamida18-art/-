"""Kaggle integration — push/pull kernels, manage the 200 GB asset dataset.

Two ways to talk to Kaggle, both supported:

* **CLI** (`pip install kaggle`) with `KAGGLE_USERNAME` + `KAGGLE_KEY` — simplest,
  handles dataset upload chunking and kernel push/status/output for us.
* **REST** (`https://www.kaggle.com/api/v1`) for read-only status checks so the
  studio UI can show a worker/dataset card without the CLI installed.

Facts baked into the helpers (checked 2026-11):
    dataset  → 200 GB max per dataset, 200 GB per account for private datasets
    working  → 20 GB persisted output per session
    session  → 12 h GPU/CPU, 30 GPU-hours/week, 2×T4
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

API = "https://www.kaggle.com/api/v1"
WORKER_KERNEL = "youcefbenhamida/aniforge-kaggle-render-farm"
ASSET_DATASET = "youcefbenhamida/aniforge-asset-library"


def creds() -> dict[str, str | None]:
    return {"username": os.environ.get("KAGGLE_USERNAME"), "key": os.environ.get("KAGGLE_KEY")}


def configured() -> bool:
    c = creds()
    if c["username"] and c["key"]:
        return True
    return (Path.home() / ".kaggle" / "kaggle.json").exists()


def cli() -> str | None:
    return shutil.which("kaggle")


def _run(args: list[str], timeout: int = 120) -> dict[str, Any]:
    if not cli():
        raise RuntimeError("kaggle CLI missing: pip install kaggle  (and set KAGGLE_USERNAME/KAGGLE_KEY)")
    proc = subprocess.run([cli(), *args], capture_output=True, text=True, timeout=timeout)
    return {"ok": proc.returncode == 0, "code": proc.returncode,
            "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-4000:]}


# ---------------------------------------------------------------------------
# kernels
# ---------------------------------------------------------------------------
def status(kernel: str = WORKER_KERNEL) -> dict[str, Any]:
    if not cli():
        return {"available": False, "reason": "kaggle CLI not installed"}
    return _run(["kernels", "status", kernel])


def push_worker(kernel_dir: str | Path = "kaggle_kernel", message: str = "aniforge worker") -> dict[str, Any]:
    """Push the worker notebook so Kaggle can run it on a T4."""
    return _run(["kernels", "push", "-p", str(kernel_dir), "-m", message], timeout=600)


def start_worker(kernel: str = WORKER_KERNEL) -> dict[str, Any]:
    """A pushed script kernel runs immediately; this re-triggers a stopped one."""
    return _run(["kernels", "push", "-p", "kaggle_kernel", "-m", "restart"])


def worker_log(kernel: str = WORKER_KERNEL, tail: int = 120) -> dict[str, Any]:
    out = _run(["kernels", "output", kernel, "-p", "/tmp/aniforge_kaggle_out"], timeout=600)
    log = Path("/tmp/aniforge_kaggle_out") / "aniforge-kaggle-render-farm.log"
    if log.exists():
        out["log"] = "\n".join(log.read_text(errors="replace").splitlines()[-tail:])
    return out


def pull_output(kernel: str = WORKER_KERNEL, dest: str | Path = "data/kaggle_out") -> dict[str, Any]:
    Path(dest).mkdir(parents=True, exist_ok=True)
    return _run(["kernels", "output", kernel, "-p", str(dest)], timeout=900)


# ---------------------------------------------------------------------------
# the 200 GB asset dataset
# ---------------------------------------------------------------------------
def dataset_size_gb(folder: str | Path) -> float:
    total = 0
    for path in Path(folder).rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return round(total / 1e9, 2)


def pack_assets(folder: str | Path, *, limit_gb: float = 200.0, max_files: int = 50,
                dest: str | Path = "data/kaggle_asset_dataset") -> dict[str, Any]:
    """Zip assets into ≤50 top-level files (Kaggle's dataset limit), ≤200 GB total.

    Kaggle counts *top-level* files, so we create at most ``max_files`` archives
    grouped by kind (characters.zip, hdri.zip, …) — each may be tens of GB.
    """
    folder = Path(folder)
    if not folder.exists():
        raise FileNotFoundError(folder)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[Path]] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            groups.setdefault(path.suffix.lower().lstrip(".") or "misc", []).append(path)
    if len(groups) > max_files:
        merged: list[Path] = []
        for files in groups.values():
            merged.extend(files)
        groups = {"assets": merged}

    packed: list[dict[str, Any]] = []
    budget = int(limit_gb * 1e9)
    used = 0
    for kind, files in groups.items():
        zpath = dest / f"{kind}.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for f in files:
                if used + f.stat().st_size > budget:
                    break
                zf.write(f, f.relative_to(folder))
                used += f.stat().st_size
        packed.append({"zip": str(zpath), "kind": kind, "files": len(files),
                       "gb": round(zpath.stat().st_size / 1e9, 2)})
    meta = dest / "dataset-metadata.json"
    meta.write_text(json.dumps({
        "title": "AniForge Asset Library", "id": ASSET_DATASET,
        "licenses": [{"name": "other"}],
        "description": "Curated 9-10/10 anime production assets; see docs/ASSETS.md for attribution.",
    }, indent=2), encoding="utf-8")
    return {"packs": packed, "total_gb": round(used / 1e9, 2), "metadata": str(meta)}


def push_dataset(folder: str | Path = "data/kaggle_asset_dataset", *, create: bool = True,
                 update: bool = False, message: str = "assets") -> dict[str, Any]:
    if update:
        return _run(["datasets", "version", "-p", str(folder), "-m", message], timeout=1800)
    if create:
        return _run(["datasets", "create", "-p", str(folder)], timeout=1800)
    raise ValueError("nothing to do")
