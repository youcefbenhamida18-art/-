"""Pull a tool, use it, delete it. المستودع يبقى نظيفاً دائماً.

هذه هي الطريقة التي أمر بها المالك: لا تُنسخ الأدوات إلى المستودع.
المستودع يحمل **مؤشر** (submodule) فقط، والمحتوى يُسحب وقت الحاجة ويُحذف بعده.

    python -m studio.pull wan21             # سحب ~10MB من wan21
    python -m studio.pull wan21 --delete    # حذفه بعد العمل
    python -m studio.pull --all render      # كل أدوات مرحلة
    python -m studio.pull --status          # ما المسحوب الآن؟

لماذا لا `git submodule update` وحده؟
  لأن المستودعات الضخمة (Blender 1.4GB، ComfyUI 109MB) لا يجب أن تُسحب في CI
  بلا داعٍ. نحن نسحب فقط ما تحتاجه المرحلة التي نعمل عليها، ثم ننظّف.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from studio import tools

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"


def _run(cmd: list[str], cwd: Path | None = None) -> int:
    return subprocess.call(cmd, cwd=str(cwd) if cwd else None)


def pull(name: str, *, depth: int = 1, quiet: bool = False) -> Path:
    """يسحب المستودع إلى tools/<name> — بلا ضغط التاريخ (depth=1) للسرعة."""
    tool = tools.BY_NAME.get(name)
    if tool is None:
        raise KeyError(f"أداة غير معروفة: {name}")
    dest = TOOLS_DIR / name
    if dest.exists() and any(dest.iterdir()):
        if not quiet:
            print(f"  ↺ {name} موجود بالفعل ({sum(1 for _ in dest.rglob('*'))} عنصر)")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"{tool.url}.git"
    if not quiet:
        print(f"  ↓ {tool.name}: {tool.repo} → tools/{name} (depth {depth})")
    code = _run(["git", "clone", "--depth", str(depth), "--quiet", url, str(dest)])
    if code != 0:
        raise RuntimeError(f"فشل سحب {tool.repo} (رمز {code}) — قد يكون خاصاً أو محذوفاً")
    return dest


def drop(name: str, *, quiet: bool = False) -> bool:
    """يحذف المحتوى — هذه هي الخطوة التي تُبقي المستودع نظيفاً."""
    dest = TOOLS_DIR / name
    if not dest.exists():
        return False
    shutil.rmtree(dest, ignore_errors=True)
    if not quiet:
        print(f"  ✂ {name} محذوف")
    return True


LOCK = ROOT / "tools.lock.json"


def write_lock() -> dict:
    """يسجّل SHA كل أداة — مصدر الحقيقة الذي يُعاد به بناء المؤشرات."""
    rows = {}
    for tool in tools.TOOLS:
        if tool.kind != "submodule":
            continue
        out = subprocess.run(["git", "ls-tree", "HEAD", f"tools/{tool.name}"],
                             cwd=str(ROOT), capture_output=True, text=True)
        sha = out.stdout.split()[2] if out.stdout.strip() else None
        if sha is None:
            out = subprocess.run(["git", "ls-remote", tool.url + ".git", "HEAD"],
                                 capture_output=True, text=True)
            sha = out.stdout.split()[0] if out.stdout.strip() else None
        rows[tool.name] = {"repo": tool.repo, "sha": sha}
    LOCK.write_text(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return rows


def restore() -> int:
    """يعيد بناء gitlinks من tools.lock.json بعد أي `git add -A` يمسحها.

    السبب: ملف .gitignore يحتوي `tools/*` (كي لا يُلتزم محتوى الأدوات)، وgit
    يعامل المؤشرات كأنها محذوفة عند `git add -A`. القفل يعيدها بنفس SHA.
    """
    if not LOCK.exists():
        write_lock()
    rows = json.loads(LOCK.read_text(encoding="utf-8"))
    count = 0
    for name, row in rows.items():
        if not row.get("sha"):
            print(f"  ⚠ {name}: لا SHA في القفل")
            continue
        subprocess.run(["git", "update-index", "--add", "--cacheinfo",
                        f"160000,{row['sha']},tools/{name}"], cwd=str(ROOT), check=True)
        count += 1
    return count


def status() -> dict:
    rows = {}
    for tool in tools.TOOLS:
        if tool.kind != "submodule":
            continue
        dest = TOOLS_DIR / tool.name
        size = 0
        if dest.is_dir():
            size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
        rows[tool.name] = {"pulled": dest.is_dir() and any(dest.iterdir()), "bytes": size}
    return rows


def with_tool(name: str):
    """سياق: اسحب → اعمل → احذف. حتى لو حدث خطأ، لا يبقى شيء."""

    class _Ctx:
        path: Path | None = None

        def __enter__(self) -> Path:
            self.path = pull(name)
            return self.path

        def __exit__(self, *exc) -> None:
            if os.environ.get("STUDIO_KEEP_TOOLS") != "1":
                drop(name)
            else:
                print(f"  ⏸ {name} أُبقي (STUDIO_KEEP_TOOLS=1)")

    return _Ctx()


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--lock":
        rows = write_lock()
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if argv[0] == "--restore":
        print(f"أُعيدت {restore()} مؤشرات من {LOCK.name}")
        return 0
    if argv[0] == "--status":
        rows = status()
        pulled = [k for k, v in rows.items() if v["pulled"]]
        print(f"مسحوب: {len(pulled)}/{len(rows)}")
        for name, row in rows.items():
            if row["pulled"]:
                print(f"  {name:<18}{row['bytes'] / 1e6:8.1f} MB")
        return 0
    if argv[0] == "--all":
        stage = argv[1] if len(argv) > 1 else None
        picked = [t for t in tools.TOOLS if t.kind == "submodule"
                  and (stage is None or t.stage == stage)]
        print(f"سحب {len(picked)} أداة" + (f" من مرحلة {stage}" if stage else ""))
        for tool in picked:
            try:
                pull(tool.name)
            except RuntimeError as exc:
                print(f"  ⚠ {exc}")
        return 0
    name = argv[0]
    delete = "--delete" in argv
    keep = "--keep" in argv
    if delete:
        drop(name)
        return 0
    if keep:
        os.environ["STUDIO_KEEP_TOOLS"] = "1"
    try:
        pull(name)
    except (KeyError, RuntimeError) as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
