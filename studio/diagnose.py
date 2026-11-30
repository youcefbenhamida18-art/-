"""تشخيص ما قبل الرندر — يُطبع كتعليقات مرئية، ولا يفشل الخط أبداً.

    python -m studio.diagnose --ci     # Kaggle + YouTube، مع ملخص وتعادلات
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def run() -> dict:
    from studio import cloud, publish

    out: dict = {"secrets": publish.secret_report()}
    try:
        out["kaggle"] = cloud.introspect()          # سبب HTTP الحقيقي
        if out["kaggle"].get("ok"):
            out["kaggle"] = {**out["kaggle"], **cloud.check_auth()}
    except BaseException as exc:  # noqa: BLE001 — لا شيء يوقف التشخيص
        out["kaggle"] = {"ok": False, "step": "crashed",
                         "error": f"{type(exc).__name__}: {exc}"[:300]}
    try:
        out["youtube"] = publish.diagnose()
    except BaseException as exc:  # noqa: BLE001
        out["youtube"] = {"token": "crashed", "step": "crashed",
                          "error": f"{type(exc).__name__}: {exc}"[:300]}
    return out


def annotate(data: dict) -> None:
    sec = data["secrets"]
    print("::notice title=الأسرار::" + ", ".join(
        f"{k}={'✓' if v['present'] else '✗'}({v['length']})" for k, v in sec.items()))
    for name, row in sec.items():
        if not row["present"]:
            print(f"::warning title=سر ناقص::{name} غير مرئي لهذا الجوب")
        elif row.get("warning"):
            print(f"::warning title=مسافة في سر::{name}: {row['warning']}")

    kag = data["kaggle"]
    shape = kag.get("shape") or {}
    if not shape:
        try:
            from studio import cloud
            shape = cloud.token_shape()
        except Exception:  # noqa: BLE001
            shape = {}
    if shape:
        print(f"::notice title=شكل توكن Kaggle::prefix={shape.get('prefix') or '—'} "
              f"len={shape.get('token_length')} kgat={shape.get('looks_like_kgat')} "
              f"user_len={shape.get('username_length')}")
    if kag.get("ok"):
        print(f"::notice title=Kaggle::✅ مصادقة ناجحة — {kag.get('kernels_found')} نواة")
    else:
        detail = kag.get("error") or kag.get("detail") or ""
        print(f"::error title=Kaggle::{kag.get('step')}: {str(detail)[:500]}")
        if kag.get("hint"):
            print(f"::error title=Kaggle العلاج::{kag['hint'][:500]}")
        if shape.get("looks_like_kgat"):
            print("::error title=Kaggle العلاج::التوكن من نوع KGAT_ ويحتاج kaggle>=1.7 "
                  "وقراءة ~/.kaggle/access_token. تحقق أن KAGGLE_USERNAME يطابق صاحب التوكن.")

    yt = data["youtube"]
    if yt.get("token") == "ok":
        print("::notice title=YouTube::✅ التوكن صالح — الرفع سيعمل")
    else:
        print(f"::error title=YouTube::{str(yt.get('error'))[:400]}")
        if yt.get("hint"):
            print(f"::error title=العلاج::{yt['hint'][:600]}")


def summary(data: dict) -> None:
    lines = ["## تشخيص ما قبل الرندر", ""]
    kag, yt = data["kaggle"], data["youtube"]
    lines += [f"| الخدمة | الحالة |", "|---|---|",
              f"| Kaggle | {'✅ ' + str(kag.get('step')) if kag.get('ok') else '✖ ' + str(kag.get('step'))} |",
              f"| YouTube | {'✅ صالح' if yt.get('token') == 'ok' else '✖ ' + str(yt.get('step'))} |", ""]
    if kag.get("error"):
        lines += ["**Kaggle**: " + str(kag["error"])[:600], ""]
    if yt.get("hint"):
        lines += ["**YouTube**: " + yt["hint"][:600], ""]
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        Path(path).write_text("\n".join(lines), encoding="utf-8")
    Path("data").mkdir(exist_ok=True)
    Path("data/diagnose.json").write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                                    default=str), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    data = run()
    if "--json" in argv:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return 0
    annotate(data)
    summary(data)
    if "--ci" in argv:
        return 0          # التشخيص لا يُسقط التشغيل
    return 0 if (data["kaggle"].get("ok") and data["youtube"].get("token") == "ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
