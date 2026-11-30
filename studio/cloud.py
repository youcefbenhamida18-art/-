"""Kaggle: دفع نواة الرندر، انتظارها، وسحب المشاهد. عبر kaggle-api الرسمية.

لا محاكاة: النواة (`kaggle/studio_kernel.py`) تثبّت ComfyUI الرسمي وتشغّل
Wan2.1-1.3B على T4، ثم تُخرج المشاهد. هذا الملف يدفعها ويتابعها ويسحب ناتجها.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KERNEL_SRC = ROOT / "kaggle" / "studio_kernel.py"
DEFAULT_SLUG = "aniforge-studio-render"


def write_credentials() -> dict:
    """Kaggle يقبل أربعة أشكال؛ نكتب الشكل الذي وصل فعلياً ونقول أيّه."""
    user = os.environ.get("KAGGLE_USERNAME")
    key = os.environ.get("KAGGLE_KEY")
    token = os.environ.get("KAGGLE_API_TOKEN")
    home = Path(os.environ.get("KAGGLE_CONFIG_DIR", Path.home() / ".kaggle"))
    home.mkdir(parents=True, exist_ok=True)
    if user and key:
        (home / "kaggle.json").write_text(json.dumps({"username": user, "key": key}))
        os.chmod(home / "kaggle.json", 0o600)
        return {"written": "kaggle.json", "username": user, "key_length": len(key)}
    if token:
        (home / "access_token").write_text(token)
        os.chmod(home / "access_token", 0o600)
        return {"written": "access_token", "token_length": len(token)}
    return {"written": None, "reason": "لا KAGGLE_USERNAME/KAGGLE_KEY ولا KAGGLE_API_TOKEN"}


def _api():
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi  # type: ignore
    except ImportError as exc:
        raise RuntimeError("kaggle غير مثبّتة — pip install kaggle") from exc
    api = KaggleApi()
    api.authenticate()
    return api


def build_metadata(username: str, slug: str, *, shots: list[dict] | None = None,
                   frames: int = 49, steps: int = 25) -> dict:
    """kernel-metadata.json بالشكل الذي يقرأه kaggle-api."""
    return {
        "id": f"{username}/{slug}",
        "title": "AniForge Studio Render",
        "code_file": "studio_kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }


def push(*, slug: str = DEFAULT_SLUG, shots: list[dict] | None = None,
         frames: int = 49, steps: int = 25, username: str | None = None) -> dict:
    creds = write_credentials()
    username = username or creds.get("username") or os.environ.get("KAGGLE_USERNAME")
    if not username:
        raise RuntimeError("لا اسم مستخدم Kaggle — اضبط KAGGLE_USERNAME")
    if not KERNEL_SRC.exists():
        raise FileNotFoundError(f"سكربت النواة مفقود: {KERNEL_SRC}")
    work = ROOT / "kaggle" / "_push"
    work.mkdir(parents=True, exist_ok=True)
    (work / "studio_kernel.py").write_text(KERNEL_SRC.read_text(encoding="utf-8"), encoding="utf-8")
    meta = build_metadata(username, slug, shots=shots, frames=frames, steps=steps)
    (work / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    api = _api()
    api.kernels_push(str(work))
    return {"pushed": meta["id"], "gpu": True, "credentials": creds.get("written")}


def wait(*, slug: str = DEFAULT_SLUG, username: str | None = None,
         timeout: float = 3 * 3600, poll: float = 60) -> dict:
    """ينتظر انتهاء النواة ويعيد حالتها. Kaggle يعطي: queued/running/complete/error."""
    api = _api()
    username = username or os.environ.get("KAGGLE_USERNAME")
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        status = api.kernels_status(f"{username}/{slug}")
        state = getattr(status, "status", str(status))
        if state != last:
            print(f"  · Kaggle: {state}", flush=True)
            last = state
        if state.lower() in ("complete", "error", "cancel_acknowledged"):
            return {"status": state, "ok": state.lower() == "complete",
                    "failure": getattr(status, "failure_message", None)}
        time.sleep(poll)
    return {"status": "timeout", "ok": False}


def fetch(*, slug: str = DEFAULT_SLUG, username: str | None = None,
          dest: Path | None = None) -> Path:
    """يسحب ناتج النواة (مشاهد + render_manifest.json)."""
    api = _api()
    username = username or os.environ.get("KAGGLE_USERNAME")
    dest = Path(dest or ROOT / "data" / "kaggle_out")
    dest.mkdir(parents=True, exist_ok=True)
    api.kernels_output(f"{username}/{slug}", path=str(dest), force=True)
    return dest


def render_remote(shots: list[dict], *, frames: int = 49, steps: int = 25,
                  dest: Path | None = None) -> dict:
    """الرحلة الكاملة: دفع → انتظار → سحب. تُستخدم من مرحلة render في المنسّق."""
    pushed = push(shots=shots, frames=frames, steps=steps)
    print(f"  ↑ {pushed['pushed']} (GPU مفعّل)")
    result = wait()
    if not result["ok"]:
        return {"ok": False, **pushed, **result}
    out = fetch(dest=dest)
    manifest = out / "render_manifest.json"
    files = [p for p in out.rglob("*") if p.suffix.lower() in (".webp", ".mp4", ".gif")]
    return {"ok": bool(files), "files": [str(f) for f in files],
            "manifest": str(manifest) if manifest.exists() else None, **pushed, **result}


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if "--credentials" in argv:
        print(json.dumps(write_credentials(), ensure_ascii=False, indent=2))
        return 0
    if "--push" in argv:
        print(json.dumps(push(), ensure_ascii=False, indent=2))
        return 0
    if "--wait" in argv:
        print(json.dumps(wait(), ensure_ascii=False, indent=2))
        return 0
    if "--status" in argv:
        api = _api()
        u = os.environ.get("KAGGLE_USERNAME")
        print(json.dumps({"kaggle": str(api.kernels_list(mine=True)[:5])} if u else
                         {"error": "KAGGLE_USERNAME غير مضبوط"}, ensure_ascii=False))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
