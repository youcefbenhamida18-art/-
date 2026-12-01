"""يكتب نتيجة الحلقة على Issue #62 — القناة الوحيدة التي أقرأها (الأرتيفاكت محجوب)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ISSUE = 62


def main() -> int:
    lines = [f"### حلقة {os.environ.get('SERIES', '?')} "
             f"#{os.environ.get('EPISODE_N', '?')} · تشغيل "
             f"`{os.environ.get('GITHUB_RUN_ID', '?')}`"]
    for series_dir in sorted(Path("data").glob("*_*")):
        verdict = series_dir / "verdict.txt"
        if verdict.exists():
            ok = "✅ جاهز" if "جاهز للإنتاج" in verdict.read_text(encoding="utf-8") \
                else "⛔ مرفوض"
            lines.append(f"- الحماية: **{ok}**")
        report = series_dir / "shots" / "archive_report.json"
        if report.exists():
            data = json.loads(report.read_text(encoding="utf-8"))
            lines.append(f"- أرشيف: نُزّل **{data.get('fetched', 0)}** · "
                         f"فشل {len(data.get('failed', []))}")
        gen = series_dir / "shots" / "gen_report.json"
        if gen.exists():
            g = json.loads(gen.read_text(encoding="utf-8"))
            lines.append(f"- توليد: {g.get('provider') or 'بلا مزوّد'} · "
                         f"نجح {len(g.get('made', []))} · فشل {len(g.get('failed', []))}")
            if not g.get("provider"):
                lines.append(f"  - السبب: {g.get('reason')}")
        count = len(list((series_dir / "shots").glob("*.jpg")))
        lines.append(f"- صور على القرص: **{count}**")
    body = "\n".join(lines)
    print(body)
    subprocess.run(["gh", "issue", "comment", str(ISSUE), "--body", body], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
