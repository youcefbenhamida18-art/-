"""يعلّق تقرير اليوم على Issue #62 — قيم الأسرار لا تُطبع، أطوالها فقط."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

ISSUE = 62


def main() -> int:
    lines: list[str] = []

    # 1) وجود الأسرار (بلا قيم)
    for name in ("KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "YT_CLIENT_ID",
                 "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        val = os.environ.get(name, "")
        lines.append(f"- `{name}`: {'موجود' if val else '**غائب**'} (طول {len(val)})")

    # 2) فحص كاجل
    probe = pathlib.Path("data/probe.txt")
    if probe.exists():
        lines.append("- Kaggle: `" + probe.read_text(encoding="utf-8", errors="replace")[:300].replace("`", "'") + "`")

    # 3) فحص يوتيوب
    path = pathlib.Path("data/youtube_check.json")
    if path.exists():
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {"ok": None, "raw": raw[:400]}
        lines.append(f"- YouTube ok: {data.get('ok')} | قناة: {data.get('title')} "
                     f"| مشتركين: {data.get('subscribers')}")
        if data.get("error"):
            lines.append(f"- YouTube error: `{str(data['error'])[:400]}`")

    # 4) حالة كاجل من الـmanifest
    man = pathlib.Path("data/render_manifest.json")
    if man.exists():
        lines.append("```json\n" + man.read_text(encoding="utf-8")[:1500] + "\n```")

    body = f"### تشغيل `{os.environ.get('GITHUB_RUN_ID', '?')}`\n" + "\n".join(lines)
    print(body)
    subprocess.run(["gh", "issue", "comment", str(ISSUE), "--body", body], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
