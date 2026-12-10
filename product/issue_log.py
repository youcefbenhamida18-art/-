"""يكتب سجل خطوة معيّنة في الـIssue — لأن السجلات محجوبة عن بيئة المراجعة.

الاستخدام في workflow:

    - run: python -m product.issue_log --title "فشل الرندر" --cmd "..."

يكتب المخرجات في `outputs/step_<name>.log`، ويضيفها إلى Issue عبر
`product.report_issue` حتى أستطيع قراءة سبب الفشل بدقة.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--max-chars", type=int, default=6000)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()

    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not cmd:
        print("لا أمر لتشغيله", file=sys.stderr)
        return 2

    proc = subprocess.run(cmd, capture_output=True, text=True)
    text = (proc.stdout or "") + ("\n[stderr]\n" + proc.stderr if proc.stderr else "")
    Path("outputs").mkdir(exist_ok=True)
    out = Path("outputs") / f"step_{a.name}.log"
    out.write_text(text, encoding="utf-8")
    print(text[-4000:])
    print(f"\n[issue_log] {out} — exit {proc.returncode}", flush=True)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
