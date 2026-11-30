"""يعرض آخر ما جرى في التشغيل — في صفحة التشغيل وفي ملخصها.

سجلّات Actions لا تُقرأ دائماً من الخارج، وملخص التشغيل يُقرأ. لذلك نضع آخر
الأسطر في الاثنين: السجل نفسه والملخص.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def active_kernels_text() -> str:
    """من يحتجز جلسة الـGPU؟ الحقيقة بدل التخمين."""
    path = Path("data") / "kaggle_active.json"
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    rows = payload.get("active") or []
    if not rows:
        return "\n### نوى نشِطة\nلا شيء — الجلسة كانت حرّة والنواة لم تُشغَّل رغم ذلك.\n"
    lines = ["\n### نوى نشِطة على حسابك", "| النواة | الحالة |", "|---|---|"]
    lines += [f"| `{r.get('ref')}` | {r.get('state')} |" for r in rows]
    lines.append("\n> Kaggle يمنح جلسة T4 واحدة. أوقف ما هو `running` من Kaggle → Stop.\n")
    return "\n".join(lines)


def kaggle_status_text() -> str:
    """ملخص حالة Kaggle كتعليقات مرئية داخل التشغيل."""
    path = Path("data/kaggle_status.json")
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    lines = []
    for key, value in data.items():
        if key == "active" or str(key).startswith("_"):
            continue
        lines.append(f"{key}={value}")
    print("::notice title=حالة Kaggle::" + " | ".join(lines)[:900], flush=True)
    for item in data.get("active") or []:
        if isinstance(item, dict) and item.get("ref"):
            print(f"::notice title=نواة نشِطة::{item['ref']} = {item.get('state')}",
                  flush=True)
    return "\n".join([f"- `{k}`: {v}" for k, v in (json.loads(path.read_text(encoding='utf-8')).items()) if k != "active"])


def collect(lines: int = 50) -> dict:
    out: dict = {"log": [], "trace": [], "failure": None, "renders": [],
                 "active": active_kernels_text()}
    log = Path("studio_run.log")
    if log.exists():
        text = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        out["log"] = text[-lines:]

    for path in Path("data").rglob("kernel_trace.json") if Path("data").exists() else []:
        try:
            steps = json.loads(path.read_text(encoding="utf-8"))
            out["trace"] = steps[-6:]
        except Exception as exc:  # noqa: BLE001
            out["trace"] = [{"step": "trace_unreadable", "error": str(exc)}]
    if Path("data/failure_report.txt").exists():
        out["failure"] = Path("data/failure_report.txt").read_text(encoding="utf-8")[:1500]
    for path in Path("data").rglob("*") if Path("data").exists() else []:
        if path.suffix.lower() in (".mp4", ".webp", ".png", ".gif"):
            out["renders"].append(f"{path} ({path.stat().st_size / 1e6:.1f} MB)")
    return out


def render(data: dict) -> str:
    md = ["## آخر ما جرى", ""]
    if data.get("active"):
        md += [data["active"]]
    status_md = kaggle_status_text()
    if status_md:
        md += ["### حالة نواة Kaggle", status_md, ""]
    if data["failure"]:
        md += ["### سبب التوقف", "```", data["failure"], "```", ""]
    if data["trace"]:
        md += ["### تتبع نواة Kaggle (آخر خطوات)", "```json",
               json.dumps(data["trace"], ensure_ascii=False, indent=2)[:2500], "```", ""]
    if data["renders"]:
        md += ["### مخرجات", *[f"- `{r}`" for r in data["renders"]], ""]
    if data["log"]:
        md += ["### آخر السجل", "```", "\n".join(data["log"][-40:]), "```", ""]
    return "\n".join(md)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    count = 50
    if "--lines" in argv:
        count = int(argv[argv.index("--lines") + 1])
    data = collect(count)
    if "--json" in argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    md = render(data)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        Path(summary).write_text(md[:60000], encoding="utf-8")
    print(md[-4000:])
    if data["failure"]:
        print("::error title=سبب التوقف::" + data["failure"][:900])
    elif data["trace"]:
        print("::notice title=تتبع النواة::" +
              json.dumps(data["trace"][-1], ensure_ascii=False)[:800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
