"""اسحب أداة → اعمل بها → احذفها. المستودع نظيف دائماً.

    python -m studio.pull wan21            # git clone --depth 1
    python -m studio.pull wan21 --delete   # يُمحى
    python -m studio.pull --status
    python -m studio.pull --restore        # يعيد المؤشرات بعد git add -A
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from studio import tools

ROOT = tools.ROOT
TOOLS_DIR = tools.TOOLS_DIR
LOCK = ROOT / "tools.lock.json"


def lock() -> dict:
    """SHA مثبّت لكل أداة — مصدر الحقيقة لإعادة بناء المؤشرات."""
    if LOCK.exists():
        return json.loads(LOCK.read_text(encoding="utf-8"))
    rows = {}
    for t in tools.SUBMODULES:
        out = subprocess.run(["git", "ls-tree", "HEAD", f"tools/{t.key}"], cwd=str(ROOT),
                             capture_output=True, text=True).stdout.split()
        rows[t.key] = {"repo": t.repo, "sha": out[2] if len(out) > 2 else None}
    return rows


def restore(*, unsafe: bool = False) -> int:
    """`.gitignore` فيه tools/* فتعامل git مع المؤشرات كأنها محذوفة عند `git add -A`.

    تحذير: هذا يكتب في فهرس git. إن كان الفهرس يحمل تعديلات غير مُلتزمة
    نرفض العمل — لأن استدعاءها قبل commit محا تعديلات فعلية مرة واحدة.
    """
    if not unsafe:
        staged = subprocess.run(["git", "diff", "--cached", "--name-only"],
                                cwd=str(ROOT), capture_output=True, text=True).stdout.split()
        changed = [p for p in staged if not p.startswith("tools/")]
        if changed:
            print("  ✋ رُفض --restore: الفهرس فيه تعديلات غير مُلتزمة "
                  f"({len(changed)} ملف). التزم أولاً، أو استخدم --unsafe.",
                  flush=True)
            return 0
    rows = lock()
    count = 0
    for key, row in rows.items():
        if row.get("sha"):
            subprocess.run(["git", "update-index", "--add", "--cacheinfo",
                            f"160000,{row['sha']},tools/{key}"], cwd=str(ROOT), check=True)
            count += 1
    return count


def pull(key: str, *, depth: int = 1, quiet: bool = False) -> Path:
    tool = tools.BY_KEY.get(key)
    if tool is None:
        raise KeyError(f"أداة غير معروفة: {key}")
    dest = TOOLS_DIR / key
    if dest.is_dir() and any(dest.iterdir()):
        if not quiet:
            print(f"  ↺ {key} موجود", flush=True)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    sha = (lock().get(key) or {}).get("sha")
    if not quiet:
        print(f"  ↓ {tool.repo} → tools/{key}", flush=True)
    cmd = ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout"]
    code = subprocess.call(cmd + [f"{tool.url}.git", str(dest)])
    if code == 0 and sha:
        # نثبّت على نفس الـSHA المسجّل في القفل — لا يفترض آخر إصدار
        subprocess.run(["git", "fetch", "--quiet", "--depth", str(depth),
                        "origin", sha], cwd=str(dest))
        if subprocess.call(["git", "checkout", "--quiet", sha], cwd=str(dest)) != 0:
            subprocess.call(["git", "checkout", "--quiet", "HEAD"], cwd=str(dest))
    if code != 0:
        raise RuntimeError(f"فشل سحب {tool.repo} (رمز {code})")
    return dest


def drop(key: str, *, quiet: bool = False) -> bool:
    dest = TOOLS_DIR / key
    if not dest.exists():
        return False
    shutil.rmtree(dest, ignore_errors=True)
    if not quiet:
        print(f"  ✂ {key} محذوف", flush=True)
    return True


def with_tool(key: str):
    """اسحب → اعمل → احذف، حتى لو حدث استثناء."""

    class _Ctx:
        path: Path | None = None

        def __enter__(self) -> Path:
            self.path = pull(key)
            return self.path

        def __exit__(self, *exc) -> None:
            if os.environ.get("STUDIO_KEEP_TOOLS") != "1":
                drop(key)
            else:
                print(f"  ⏸ {key} أُبقي (STUDIO_KEEP_TOOLS=1)", flush=True)

    return _Ctx()


def status() -> dict:
    rows = {}
    for t in tools.SUBMODULES:
        dest = TOOLS_DIR / t.key
        size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) if dest.is_dir() else 0
        rows[t.key] = {"pulled": dest.is_dir() and any(dest.iterdir()), "bytes": size}
    return rows


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--restore":
        count = restore(unsafe="--unsafe" in argv)
        print(f"أُعيدت {count} مؤشرات" if count else "لم يُغيَّر شيء")
        return 0
    if argv[0] == "--status":
        rows = status()
        pulled = [k for k, v in rows.items() if v["pulled"]]
        print(f"مسحوب {len(pulled)}/{len(rows)}")
        for k, v in rows.items():
            if v["pulled"]:
                print(f"  {k:<18}{v['bytes'] / 1e6:8.1f} MB")
        return 0
    if argv[0] == "--all":
        stage = argv[1] if len(argv) > 1 else None
        picked = [t for t in tools.SUBMODULES if stage is None or t.stage == stage]
        for t in picked:
            try:
                pull(t.key)
            except RuntimeError as exc:
                print(f"  ⚠ {exc}")
        return 0
    key = argv[0]
    if "--delete" in argv:
        drop(key)
        return 0
    if "--keep" in argv:
        os.environ["STUDIO_KEEP_TOOLS"] = "1"
    try:
        pull(key)
    except (KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
