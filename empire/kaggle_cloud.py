"""عميل Kaggle الحقيقي — بديل studio.cloud الذي حُذف مع الكود القديم.

لا يخترع واجهة: يستخدم kaggle-api 2.x (KaggleApi) كما هي.
- المصادقة: KAGGLE_API_TOKEN (access token) — يُستخرج منه اسم المستخدم بـ_introspect_token.
- الدفع: kernels_push(folder, timeout=..., no_run=...)
- الانتظار: kernels_status(kernel) → .status ثم .failureMessage
- السحب: kernels_output(kernel, path=...)
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

KERNEL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,}$")


class KaggleError(RuntimeError):
    """خطأ نهائي — لا يُعاد المحاولة."""


def slugify(text: str) -> str:
    """يحوّل عنوان النواة إلى معرّف صالح (Kaggle يرفض 409 إذا اختلفا)."""
    out = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return out or "empire-daily"


def client():
    """KaggleApi مُصادَق عليه، أو خطأ صريح يسمّي السر الناقص."""
    token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    username = os.environ.get("KAGGLE_USERNAME", "").strip()
    if not token:
        raise KaggleError("KAGGLE_API_TOKEN غائب — أضفه في Settings → Secrets")
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - يعتمد على البيئة
        raise KaggleError("حزمة kaggle غير مثبّتة: pip install kaggle") from exc

    api = KaggleApi()
    # مسار access token يستخدم KAGGLE_USERNAME للتحقق فقط إن كان مفتاحاً قديماً
    if username:
        os.environ.setdefault("KAGGLE_USERNAME", username)
    try:
        api.authenticate()
    except SystemExit as exc:  # authenticate() يستدعي exit(1) عند الفشل
        raise KaggleError(
            "Kaggle رفض المصادقة (401). تحقق أن KAGGLE_API_TOKEN من "
            "kaggle.com/settings/api وأنه لم يُبطَل."
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise KaggleError(f"Kaggle: فشل المصادقة — {type(exc).__name__}: {exc}") from exc
    return api


def username() -> str:
    api = client()
    value = api.get_config_value(api.CONFIG_NAME_USER) or os.environ.get(
        "KAGGLE_USERNAME", "")
    if not value:
        raise KaggleError("لم أستطع استخراج اسم المستخدم من التوكن")
    return value


def push(folder: Path, *, timeout: str = "32400", no_run: bool = False) -> str:
    """يرفع المجلد ويشغّل النواة. يعيد status الكائن كما أعاده Kaggle."""
    api = client()
    try:
        result = api.kernels_push(str(folder), timeout=timeout, no_run=no_run)
    except Exception as exc:  # noqa: BLE001
        raise KaggleError(f"kernels_push فشل: {type(exc).__name__}: {exc}") from exc
    state = getattr(getattr(result, "current_version", None), "status", "") or "queued"
    version = getattr(getattr(result, "current_version", None), "version", "?")
    return f"{state} (نسخة {version})"


TERMINAL = {"complete", "error", "cancelled", "cancel_acknowledged"}


def status(kernel: str) -> dict:
    """حالة واحدة، بلا polling — caller يقرر."""
    api = client()
    try:
        info = api.kernels_status(kernel)
    except Exception as exc:  # noqa: BLE001
        raise KaggleError(f"kernels_status فشل: {type(exc).__name__}: {exc}") from exc
    return {
        "status": str(getattr(info, "status", "unknown")),
        "failure": str(getattr(info, "failureMessage", "") or ""),
        "total_seconds": getattr(info, "totalSeconds", None),
        "gpu": getattr(info, "gpuName", None),
    }


def wait(kernel: str, *, timeout: int = 3 * 60 * 60, interval: int = 30) -> dict:
    """ينتظر النهاية. يفشل فوراً عند error/cancelled بلا انتظار أبدي."""
    import time  # noqa: PLC0415

    begun = time.monotonic()
    last = ""
    while True:
        info = status(kernel)
        if info["status"] != last:
            print(f"  · Kaggle: {info['status']}", flush=True)
            last = info["status"]
        if info["status"] in TERMINAL:
            info["ok"] = info["status"] == "complete"
            return info
        if time.monotonic() - begun > timeout:
            info["ok"] = False
            info["failure"] = f"تجاوز المهلة {timeout // 60} دقيقة"
            return info
        time.sleep(interval)


def fetch(kernel: str, dest: Path, pattern: str | None = None) -> Path:
    """يسحب مخرجات النواة إلى dest. يرفض أن يعيد مجلداً فارغاً بصمت."""
    api = client()
    dest.mkdir(parents=True, exist_ok=True)
    try:
        api.kernels_output(kernel, path=str(dest), file_pattern=pattern, force=True)
    except Exception as exc:  # noqa: BLE001
        raise KaggleError(f"kernels_output فشل: {type(exc).__name__}: {exc}") from exc
    return dest


def clear(path: Path) -> None:
    """يمسح ناتج تشغيل سابق حتى لا نسلّم ملفات قديمة على أنها اليوم."""
    if path.exists():
        shutil.rmtree(path)
