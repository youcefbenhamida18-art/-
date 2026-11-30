"""Kaggle T4 — دفع النواة وانتظارها وسحب المشاهد، عبر kaggle-api الرسمية.

السرّان اللذان في صفحتك: KAGGLE_USERNAME (اسم المستخدم) وـKAGGLE_API_TOKEN (توكّن).
Kaggle يقبل أيضاً KAGGLE_KEY؛ نكتب الشكل الذي وصل فعلاً ونقول أيّه.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KERNEL = ROOT / "kaggle" / "studio_kernel.py"
SLUG = (os.environ.get("KAGGLE_SLUG") or "aniforge-studio").strip() or "aniforge-studio"


def fresh_slug(base: str | None = None) -> str:
    """اسم نواة جديد تماماً — بديل عن نواة معلّقة في الطابور.

    تحذير: نواة جديدة لا تتجاوز المعلّقة، بل تقف خلفها في الطابور نفسه.
    المخرج الحقيقي هو حذف المعلّقة (clear_stale)، والاسم الجديد مجرد محاولة
    ثانية بعد الحذف. لذلك لا نُنشئ نواة جديدة إلا بعد التأكد من الحذف.
    """
    base = base or SLUG
    return f"{base}-{int(time.time()) % 100000}"


def creds_info() -> dict:
    user = (os.environ.get("KAGGLE_USERNAME") or "").strip()
    token = (os.environ.get("KAGGLE_API_TOKEN") or "").strip()
    key = (os.environ.get("KAGGLE_KEY") or "").strip()
    return {"username": user, "has_api_token": bool(token), "has_key": bool(key),
            "token_length": len(token or key)}


def write_credentials() -> dict:
    info = creds_info()
    home = Path(os.environ.get("KAGGLE_CONFIG_DIR", Path.home() / ".kaggle"))
    home.mkdir(parents=True, exist_ok=True)
    if info["has_api_token"]:
        path = home / "access_token"
        path.write_text((os.environ.get("KAGGLE_API_TOKEN") or "").strip())
        path.chmod(0o600)
        return {"written": str(path), "method": "access_token", **info}
    if info["has_key"] and info["username"]:
        path = home / "kaggle.json"
        path.write_text(json.dumps({"username": info["username"],
                                    "key": (os.environ.get("KAGGLE_KEY") or "").strip()}))
        path.chmod(0o600)
        return {"written": str(path), "method": "kaggle.json", **info}
    return {"written": None, "method": None, **info,
            "reason": "لا KAGGLE_API_TOKEN ولا (KAGGLE_USERNAME + KAGGLE_KEY)"}


def api():
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi  # type: ignore
    except ImportError as exc:
        raise RuntimeError("kaggle غير مثبّتة — pip install kaggle") from exc
    obj = KaggleApi()
    obj.authenticate()
    return obj


def token_shape() -> dict:
    """شكل التوكن: Kaggle يقبل KGAT (توكن جديد) أو kaggle.json بزوج user/key."""
    token = (os.environ.get("KAGGLE_API_TOKEN") or "").strip()
    user = (os.environ.get("KAGGLE_USERNAME") or "").strip()
    return {
        "username_present": bool(user),
        "username_length": len(user),
        "token_present": bool(token),
        "token_length": len(token),
        "prefix": token[:4] if token else "",
        "looks_like_kgat": token.startswith("KGAT_"),
        "has_dot": "." in token,
        "note": ("توكن KGAT_ يحتاج kaggle>=1.7 (كودنا يقرأه من ~/.kaggle/access_token)"
                 if token.startswith("KGAT_") else
                 "توكن كلاسيكي: يُقبل كـpassword مع KAGGLE_USERNAME"),
    }


def _probe_module() -> dict:
    """فحص ذاتي: هل مسار kagglesdk موجود في هذه النسخة؟ (يُرجع اسم الوحدة)"""
    for module_path in ("kagglesdk.security.types.oauth_service",
                        "kagglesdk.security.types.introspect_token_request"):
        try:
            module = __import__(module_path, fromlist=["IntrospectTokenRequest"])
        except ImportError:
            continue
        if getattr(module, "IntrospectTokenRequest", None):
            return {"ok": True, "module": module_path}
    return {"ok": False, "module": None}


def introspect() -> dict:
    """يفحص التوكن مباشرة بابتعاد عن sys.exit الذي في KaggleApi.authenticate.

    KaggleApi يطبع مساعدة ثم sys.exit عند الفشل، فيضيع سبب HTTP. هنا نستدعي
    IntrospectToken بنفسه ونعرض الحالة والسبب — هذا هو ما يحدد إن كان التوكن
    صالحاً أم لا، بلا أي تخمين.
    """
    token = (os.environ.get("KAGGLE_API_TOKEN") or "").strip()
    user = (os.environ.get("KAGGLE_USERNAME") or "").strip()
    if not token:
        return {"ok": False, "step": "no_token", "detail": "KAGGLE_API_TOKEN غير مرئي"}
    write_credentials()
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi  # type: ignore

        # المسار يختلف بين إصدارات kagglesdk — نبحث عنه بدل افتراضه
        IntrospectTokenRequest = None
        for module_path in ("kagglesdk.security.types.oauth_service",
                            "kagglesdk.security.types.introspect_token_request"):
            try:
                module = __import__(module_path, fromlist=["IntrospectTokenRequest"])
                IntrospectTokenRequest = getattr(module, "IntrospectTokenRequest", None)
                if IntrospectTokenRequest:
                    break
            except ImportError:
                continue
        if IntrospectTokenRequest is None:
            return {"ok": False, "step": "import",
                    "detail": "IntrospectTokenRequest غير موجود في هذه النسخة من kagglesdk"}
    except ImportError as exc:
        return {"ok": False, "step": "import", "detail": f"{type(exc).__name__}: {exc}"}

    try:
        # نبني العميل عبر KaggleApi نفسه حتى تُقرأ البيئة والاعتماد كما يقرأها هو
        api_obj = KaggleApi()
        api_obj._load_config()
        with api_obj.build_kaggle_client() as client:
            request = IntrospectTokenRequest()
            request.token = token
            response = client.security.oauth_client.introspect_token(request)
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "step": "introspect",
                "detail": f"{type(exc).__name__}: {exc}"[:400],
                "hint": ("KGAT_ منتهٍ أو مُبطَل أو من حساب آخر. أعد توليده من "
                         "kaggle.com/settings/api → Generate New Token، وتأكد أن "
                         "KAGGLE_USERNAME هو صاحب الحساب.")}
    active = bool(getattr(response, "active", False))
    username = getattr(response, "username", "") or ""
    ok = active and bool(username)
    out = {"ok": ok, "step": "introspect_ok" if ok else "introspect_inactive",
           "active": active, "token_username": username,
           "username_matches": (username == user) if username else False}
    if not ok:
        out["hint"] = "التوكن غير نشط (منتهٍ/مُلغى) — ولّد واحداً جديداً من إعدادات Kaggle."
    elif user and username != user:
        out["hint"] = (f"التوكن يخص '{username}' بينما KAGGLE_USERNAME='{user}'. "
                       "ثبّت الاسم الصحيح — كود Kaggle يستخدم اسم صاحب التوكن.")
    return out


def check_auth() -> dict:
    """مصادقة Kaggle الحقيقية: كتابة التوكن ثم api.authenticate() ثم قائمة نوايّ."""
    info = write_credentials()
    if not info["written"]:
        return {"ok": False, "step": "credentials", **info}
    try:
        obj = api()
    except SystemExit as exc:
        # kaggle 2.x يطبع رسالة المساعدة ثم sys.exit — وهي ليست استثناءً عادياً
        return {"ok": False, "step": "authenticate",
                "error": f"kaggle رفض التوكن وأنهى العملية (code={exc.code}) — "
                         "تأكد أن KAGGLE_API_TOKEN صادر من نفس الحساب KAGGLE_USERNAME",
                **info}
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "step": "authenticate",
                "error": f"{type(exc).__name__}: {exc}"[:300], **info}
    # الملاحظة: نطلب قائمة نوايانا فقط للتأكد أن التوكن مقبول
    try:
        mine = obj.kernels_list(mine=True, page=1)
        return {"ok": True, "step": "authenticated", "kernels_found": len(mine or []), **info}
    except SystemExit as exc:
        return {"ok": False, "step": "kernels_list",
                "error": f"sys.exit({exc.code}) أثناء سرد النوايّ", **info}
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "step": "kernels_list",
                "error": f"{type(exc).__name__}: {exc}"[:300], **info}


SQL_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{4,49}$")


def sql_slug(raw: str) -> str:
    """Kaggle يرفض الدفع (409) إن لم يكن العنوان مطابقاً للمعرّف بعد slugify.

    «aniforge-9430b948-repo-46456326517» عنواناً لا يتحول إلى المعرّف نفسه،
    فيرفض الخادم. النتيجة: معرّف من أحرف صغيرة وأرقام وشرطات فقط، والعنوان
    مشتقّ منه حرفياً — فيتطابقان دائماً.
    """
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(raw or "").lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)[:44].strip("-")
    if not cleaned:
        cleaned = SLUG
    if len(cleaned) < 5:
        cleaned = f"{cleaned}-studio".strip("-")
    return cleaned


def title_for(slug: str) -> str:
    """العنوان يُشتقّ من المعرّف حرفياً، فيعود إليه بعد slugify.

    إضافة كلمة «AniForge» قبله كانت تكسر التطابق: العنوان يصير
    aniforge-aniforge-… فيرفض الخادم بـ409 Conflict.
    """
    return " ".join(part.capitalize() for part in slug.split("-") if part)


def metadata(username: str, slug: str = SLUG) -> dict:
    """kernel-metadata.json — GPU مفعّل، إنترنت مفعّل (لتنزيل الأوزان)."""
    slug = sql_slug(slug)
    return {
        "id": f"{username}/{slug}", "title": title_for(slug),
        "code_file": "studio_kernel.py", "language": "python", "kernel_type": "script",
        "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [], "competition_sources": [], "kernel_sources": [],
        "model_sources": [],
    }


def verify_settings(slug: str = SLUG) -> dict:
    """ماذا سجّل Kaggle فعلاً لنواتنا؟ GPU والإنترنت.

    السبب الحقيقي للفشل: النواة نُفّذت و`gpu: null` و`nvidia-smi` غير موجود،
    و`github.com` غير قابل للحل — أي أن Kaggle تجاهل enable_gpu/enable_internet.
    هذه الدالة تقارن ما طلبناه بما سجّله Kaggle، فلا يبقى تخمين.
    """
    username = creds_info()["username"]
    try:
        kernels = api().kernels_list(mine=True, page=1, page_size=50) or []
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
    for k in kernels:
        ref = getattr(k, "ref", "") or ""
        if slug in ref:
            row = {attr: getattr(k, attr, None) for attr in
                   ("ref", "title", "enableGpu", "enable_gpu", "enableInternet",
                    "enable_internet", "isPrivate", "lastRunTime", "totalVotes")}
            gpu = row.get("enableGpu", row.get("enable_gpu"))
            net = row.get("enableInternet", row.get("enable_internet"))
            return {"ok": bool(gpu and net), "found": True,
                    "gpu": gpu, "internet": net, "raw": {k2: v for k2, v in row.items() if v is not None}}
    return {"ok": False, "found": False,
            "error": "النواة غير موجودة في حساب " + username,
            "hint": "إن كان KAGGLE_USERNAME لا يطابق صاحب التوكن فالنواة تُدفع لحساب آخر"}


def push(slug: str = SLUG) -> dict:
    info = write_credentials()
    username = info["username"]
    if not username:
        raise RuntimeError("KAGGLE_USERNAME غير مضبوط")
    slug = sql_slug(slug)
    if not KERNEL.exists():
        raise FileNotFoundError(KERNEL)
    work = ROOT / "kaggle" / "_push"
    work.mkdir(parents=True, exist_ok=True)
    (work / "studio_kernel.py").write_text(KERNEL.read_text(encoding="utf-8"), encoding="utf-8")
    (work / "kernel-metadata.json").write_text(json.dumps(metadata(username, slug), indent=2))
    api().kernels_push(str(work))
    return {"pushed": f"{username}/{slug}", "gpu": True, "auth": info["method"]}


TERMINAL_BAD = ("error", "failed", "cancelled", "cancelacknowledged",
                "cancelacknowledgement", "cancel_acknowledged")

_STATES = {
    "queued": {"queue", "queued", "queuedkernelworker", "queuedbutcancelrequested"},
    "running": {"running", "runningkernelworker"},
    "complete": {"complete", "completed", "success"},
    "error": {"error", "failed", "failure"},
    "cancelled": {"cancelled", "canceled", "cancelacknowledged",
                  "cancelacknowledgement", "cancelacknowledged"},
}


def norm_state(raw) -> str:
    """«KernelWorkerStatus.ERROR» ليست «error».

    هذا الخطأ بالذات جعل الحلقة Continue بعد الفشل: 181s ثم 226 ثم 271 …
    حتى 407s والنتيجة كانت محسومة منذ الثانية 181.
    """
    text = str(getattr(raw, "status", raw)).strip().lower()
    key = text.rsplit(".", 1)[-1].replace("_", "").replace("-", "").replace(" ", "")
    for name, variants in _STATES.items():
        if key in {v.replace("_", "").replace("-", "") for v in variants}:
            return name
    return key or "unknown"


QUEUE_HINT = (
    "النواة بقيت في طابور Kaggle. Kaggle يمنح جلسة T4 واحدة لكل مستخدم: "
    "إن كان تشغيل يدوي مفتوحاً في المتصفح (Run All) فلن تبدأ نواتنا. "
    "الحل: أغلق التشغيل اليدوي من Kaggle → ⋯ → Stop، أو أعد تشغيل الـworkflow "
    "وهو يلغي النوى النشِطة تلقائياً.")


def active_kernels() -> list[dict]:
    """كل نوى الحساب النشِطة — لأن Kaggle يمنح جلسة GPU واحدة لكل مستخدم.

    نواة واحدة تعمل في المتصفح تكفي لتجميد طابورنا إلى الأبد.
    """
    found: list[dict] = []
    page = 1
    while page <= 5:
        try:
            listing = api().kernels_list(mine=True, page=page, page_size=50)
        except BaseException as exc:  # noqa: BLE001
            return found + [{"error": f"{type(exc).__name__}: {exc}"[:160]}]
        items = listing if isinstance(listing, list) else getattr(listing, "kernels", [])
        if not items:
            break
        for item in items:
            ref = getattr(item, "ref", None) or f"{getattr(item, 'author', '')}/" \
                f"{getattr(item, 'slug', '')}"
            try:
                state = norm_state(api().kernels_status(ref))
            except BaseException as exc:  # noqa: BLE001
                state = f"unknown({type(exc).__name__})"
            if state in ("running", "queued"):
                found.append({"ref": ref, "state": state})
        page += 1
    return found


def clear_stale(slug: str = SLUG, *, delete_foreign: bool = False) -> dict:
    """يوقف النوى التي تحجز جلسة الـGPU قبل الدفع.

    Kaggle يمنح جلسة T4 واحدة لكل مستخدم. نواة معلّقة (queued/running) تمنع
    كل ما بعدها إلى الأبد — وقد حدث فعلاً: نواة بقيت queued عبر ست عمليات دفع.

    نواتنا تُلغى، وإن رُفض الإلغاء تُحذف. نوى أخرى تُلغى فقط ولا تُحذف
    (لا نمحو عمل صاحبه)، إلا إن طُلب ذلك صراحة.
    """
    ours = sql_slug(slug)
    busy = active_kernels()
    errors = [b["error"] for b in busy if b.get("error")]
    busy = [b for b in busy if not b.get("error")]
    handled: list[dict] = []
    for entry in busy:
        is_ours = entry["ref"].rsplit("/", 1)[-1] == ours
        actions = ("kernels_cancel", "kernels_delete") if (is_ours or delete_foreign) \
            else ("kernels_cancel",)
        ok = False
        for action in actions:
            try:
                getattr(api(), action)(entry["ref"])
                handled.append({**entry, "by": action})
                print(f"  ⌫ {action} على {entry['ref']} — كان «{entry['state']}» "
                      f"ويحجز جلسة الـGPU", flush=True)
                ok = True
                break
            except BaseException as exc:  # noqa: BLE001
                errors.append(f"{action} {entry['ref']}: {type(exc).__name__}: "
                              f"{exc}"[:160])
        if not ok:
            print(f"  ⚠ تعذّر إيقاف {entry['ref']} ({entry['state']}) — أوقفه من "
                  f"Kaggle → Your Work → ⋯ → Stop", flush=True)
    if not busy:
        print("  ✓ لا نواة نشِطة تحجز الجلسة", flush=True)
    return {"busy": busy, "handled": handled, "cancelled": bool(handled),
            "errors": errors}


def wait(slug: str = SLUG, *, timeout: float = 5 * 3600, poll: float = 45,
         queue_timeout: float | None = None) -> dict:
    if queue_timeout is None:
        queue_timeout = float(os.environ.get("KAGGLE_QUEUE_MINUTES", "45")) * 60
    """ينتظر النواة. إن ظلّت في الطابور مدة queue_timeout يُفشل صراحة بشرح السبب.

    الانتظار الصامت كان يعني خمس ساعات ثم فشل بلا سبب مفهوم.
    """
    obj = api()
    username = creds_info()["username"]
    ref = f"{username}/{slug}"
    start = time.time()
    end = start + timeout
    last = None
    queued_since = None
    while time.time() < end:
        try:
            status = obj.kernels_status(ref)
            state = norm_state(status)
        except BaseException as exc:  # noqa: BLE001
            print(f"  · تعذّر قراءة الحالة ({type(exc).__name__}) — نعيد المحاولة",
                  flush=True)
            time.sleep(poll)
            continue
        elapsed = int(time.time() - start)
        if state != last:
            print(f"  · Kaggle: {state} (بعد {elapsed}s)", flush=True)
            last = state
        elif state == "running" and elapsed % 300 < poll:
            print(f"  · {state} … {elapsed}s", flush=True)
        if state in ("complete", "error", "cancelled"):
            failure = getattr(status, "failure_message", None)
            if state != "complete":
                print(f"\n⛔ توقّف عند {elapsed}s — الحالة: {state}"
                      + (f" — {failure}" if failure else ""), flush=True)
            return {"status": state, "ok": state == "complete", "seconds": elapsed,
                    "failure": failure}
        if state == "queued":
            queued_since = queued_since or time.time()
            waited = (time.time() - queued_since) / 60
            if int(waited) and abs(int(waited) - int(getattr(wait, "_last_q", -1))) >= 5:
                wait._last_q = int(waited)  # type: ignore[attr-defined]
                print(f"  ⋯ في الطابور {int(waited)} دقيقة من "
                      f"{int(queue_timeout / 60)} — أغلق تشغيل المتصفح لتتحرّر الجلسة",
                      flush=True)
            if time.time() - queued_since > queue_timeout:
                return {"status": "queued_timeout", "ok": False, "seconds": elapsed,
                        "hint": QUEUE_HINT,
                        "queue_minutes": int((time.time() - queued_since) / 60)}
        else:
            queued_since = None
        time.sleep(poll)
    return {"status": "timeout", "ok": False, "seconds": int(time.time() - start)}


def fetch(slug: str = SLUG, dest: Path | None = None) -> Path:
    """يسحب ناتج النواة. عند الفشل يكون الناتج فارغاً — فنعتمد على السجلات."""
    dest = Path(dest or ROOT / "data" / "kaggle_out")
    dest.mkdir(parents=True, exist_ok=True)
    try:
        api().kernels_output(f"{creds_info()['username']}/{slug}", path=str(dest), force=True)
    except BaseException as exc:  # noqa: BLE001
        print(f"  ⚠ تعذّر سحب الناتج: {type(exc).__name__}: {exc}"[:300], flush=True)
    return dest


def kernel_logs(slug: str = SLUG, *, lines: int = 40) -> str:
    """سجلّات نواة Kaggle — الحقيقة الوحيدة عند فشل النواة.

    هذا ما كان غائباً: النواة فشلت بعد 41 ثانية ولم يكن أحد يعرف السبب.
    """
    try:
        api().kernels_output(f"{creds_info()['username']}/{slug}",
                             path=str(ROOT / "data" / "kaggle_logs"),
                             force=True, quiet=True)
        logs = sorted((ROOT / "data" / "kaggle_logs").rglob("*.log"))
        text = "\n".join(f"--- {p.name} ---\n" + p.read_text(errors="replace")[-4000:]
                         for p in logs[-3:])
        return text[-8000:]
    except BaseException as exc:  # noqa: BLE001
        return f"(تعذّر جلب السجلات: {type(exc).__name__}: {exc})"[:500]


def trace(slug: str = SLUG) -> dict:
    """آخر ما كتبته النواة في kernel_trace.json — يحدد الخطوة التي سقطت."""
    out = fetch(slug)
    path = out / "kernel_trace.json"
    if not path.exists():
        candidates = list(out.rglob("kernel_trace.json"))
        path = candidates[0] if candidates else None
    if not path or not path.exists():
        return {"found": False, "hint": "النواة لم تكتب أي تتبع — انهارت قبل السطر الأول"}
    try:
        return {"found": True, "steps": json.loads(path.read_text(encoding="utf-8"))}
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "hint": f"ملف تتبع تالف: {exc}"}


def list_kernels(limit: int = 25) -> list[dict]:
    """كل نواك: المعرّف والحالة — القائمة التي تُظهر النواة العالقة بالاسم."""
    rows: list[dict] = []
    try:
        listing = api().kernels_list(mine=True, page=1, page_size=50) or []
    except BaseException as exc:  # noqa: BLE001
        return [{"error": f"{type(exc).__name__}: {exc}"[:160]}]
    for item in list(listing)[:limit]:
        ref = getattr(item, "ref", "") or ""
        row = {"ref": ref, "title": getattr(item, "title", "")}
        try:
            row["state"] = norm_state(api().kernels_status(ref))
        except BaseException:  # noqa: BLE001
            row["state"] = "unknown"
        rows.append(row)
    return rows


def raw_status(slug: str = SLUG) -> dict:
    """كل حقول الحالة كما يعيدها Kaggle — لا نُخمّن لماذا الطابور."""
    ref = f"{creds_info()['username']}/{slug}"
    try:
        status = api().kernels_status(ref)
    except BaseException as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"[:200]
        if "Permission" in message or "denied" in message:
            return {"status": "not_created",
                    "detail": "النواة غير موجودة بعد (لم تُدفع بهذا الاسم) — " + message}
        return {"error": message}
    fields = {}
    for attr in dir(status):
        if attr.startswith("_") or attr in ("to_dict", "from_dict"):
            continue
        try:
            value = getattr(status, attr)
        except Exception:  # noqa: BLE001
            continue
        if not callable(value):
            fields[attr] = value
    return fields


def run_on(alt: str, shots: list[dict] | None = None) -> dict:
    """دفع + انتظار على نواة باسم آخر — مخرج من طابور عالق."""
    alt = sql_slug(alt)
    try:
        push(alt)
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "status": "push_failed", "hint": f"{type(exc).__name__}: {exc}"}
    state = wait(alt, queue_timeout=float(os.environ.get("KAGGLE_QUEUE_MINUTES", "45")) * 60)
    if not state.get("ok"):
        return {**state, "slug": alt}
    out = fetch(alt)
    files = [p for p in out.rglob("*") if p.suffix.lower() in (".mp4", ".webp", ".gif", ".png")]
    manifest = out / "render_manifest.json"
    if not files:
        return {**state, "ok": False, "status": "complete_no_media", "slug": alt}
    return {"ok": True, "files": [str(f) for f in files],
            "manifest": str(manifest) if manifest.exists() else None, **state, "slug": alt}


def pick_episode(files: list[Path]) -> Path | None:
    """الحلقة النهائية: episode.mp4 إن وُجد، وإلا أكبر فيديو حجماً.

    الأرتيفاكت كان 1207 بايت لأن الملفات نزلت في data/kaggle_out/ ولم يلتقطها
    upload-artifact. الآن نختار الحلقة صراحةً وننسخها إلى data/episode.mp4.
    """
    if not files:
        return None
    episodes = [f for f in files if f.name == "episode.mp4"]
    if episodes:
        return episodes[0]
    videos = [f for f in files if f.suffix.lower() in (".mp4", ".mkv")
              and not f.name.startswith(("clip_", "_"))]
    pool = videos or [f for f in files if f.suffix.lower() in (".mp4", ".mkv")]
    if not pool:
        return None
    return max(pool, key=lambda f: f.stat().st_size)


def diagnose_failure(slug: str, state: dict) -> dict:
    """سبب الفشل كاملاً — يُحفظ في ملف وعلى الشاشة في مكان واحد."""
    active = active_kernels()
    file_report = {"ours": state.get("status"), "slug": slug, "active": active,
                   "raw": raw_status(slug), "hint": state.get("hint"),
                   "failure": state.get("failure")}
    try:
        (ROOT / "data" / "kaggle_active.json").write_text(
            json.dumps(file_report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")
    except OSError:
        pass
    print("\n=== حالة Kaggle الخام ===", flush=True)
    print(json.dumps(file_report["raw"], ensure_ascii=False, indent=2, default=str)[:1500],
          flush=True)
    if active:
        print("=== نوى نشِطة على حسابك الآن ===", flush=True)
        for item in active:
            print(f"  · {item}", flush=True)
    logs = kernel_logs(slug)
    if logs and not logs.startswith("(تعذّر"):
        print("\n=== سجلّات نواة Kaggle (آخر سطور) ===", flush=True)
        print(logs[-3000:], flush=True)
    tr = trace(slug)
    if tr.get("found"):
        bad = [x for x in tr["steps"] if x["step"] in
               ("kernel_failed", "command_failed", "weight_download_failed",
                "comfy_died", "comfy_timeout")]
        print("\n=== آخر خطوة في التتبع ===", flush=True)
        print(json.dumps(bad[-2:] or tr["steps"][-3:], ensure_ascii=False,
                         indent=2)[:3000], flush=True)
    return {**file_report, "logs": logs[-4000:], "trace": tr}


def render(shots: list[dict] | None = None, *, slug: str = SLUG) -> dict:
    """دفع ← انتظار ← سحب. مخرج واحد لكل نهاية: نجاح، أو سبب مكتوب.

    كان فيه مسار فشل لا يُشخّص (النواة البديلة) — الآن كلاهما يمرّ بـ
    diagnose_failure فيصل السبب دائماً.
    """
    slug = sql_slug(slug)
    cleared = clear_stale(slug)
    if cleared.get("cancelled"):
        time.sleep(20)  # Kaggle يحتاج لحظة ليحرّر الجلسة

    pushed = push(slug)
    print(f"  ↑ {pushed['pushed']} (T4 مفعّل)", flush=True)
    state = wait(slug)
    tried = {slug: state.get("status")}

    # طابور لم يتحرك: لا ندفع نواة ثانية (تتكاثر وتُبطئ الطابور).
    # نحذف النواة المعلّقة أولاً — فإن نُفّذ الحذف فقط نجرّب اسماً جديداً.
    if state.get("status") == "queued_timeout":
        deleted = False
        try:
            api().kernels_delete(f"{creds_info()['username']}/{sql_slug(slug)}")
            deleted = True
            print("  ⌫ حُذفت النواة المعلّقة", flush=True)
        except BaseException as exc:  # noqa: BLE001
            print(f"  · تعذّر حذف النواة المعلّقة ({type(exc).__name__}) — "
                  f"أوقفها من Kaggle → Your Work → ⋯ → Stop", flush=True)
        if not deleted:
            state = {**state, "hint": (state.get("hint") or "") +
                     "\nنواة معلّقة تمنع الطابور ولا يمكن حذفها عبر API — "
                     "أوقفها من واجهة Kaggle."}
    if state.get("status") == "queued_timeout" and os.environ.get("KAGGLE_ALT_SLUG", "0") == "1":
        alt = sql_slug(fresh_slug(slug))
        print(f"  ↻ محاولة أخيرة باسم نواة جديد «{alt}»", flush=True)
        time.sleep(15)
        alt_state = run_on(alt, shots)
        tried[alt] = alt_state.get("status")
        if alt_state.get("ok"):
            return {**alt_state, "tried": tried}
        state = alt_state
        slug = alt

    if not state.get("ok"):
        if state.get("hint"):
            print(f"\n⚠ {state['hint']}", flush=True)
        report = diagnose_failure(slug, state)
        return {"ok": False, "tried": tried, **pushed, **state, **report}

    out = fetch(slug)
    files = [p for p in out.rglob("*")
             if p.suffix.lower() in (".mp4", ".webp", ".gif", ".png")]
    episode = pick_episode(files)
    manifest = out / "render_manifest.json"
    if not files:
        print(f"  ⚠ النواة «complete» لكن لا وسائط في {out}", flush=True)
        report = diagnose_failure(slug, {"status": "complete_no_media"})
        return {"ok": False, "tried": tried, **pushed, **report}
    if episode:
        try:
            target = ROOT / "data" / "episode.mp4"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(episode, target)
            episode = target
        except OSError as exc:
            print(f"  ⚠ تعذّر نسخ الحلقة إلى data/: {exc}", flush=True)
    return {"ok": True, "files": [str(f) for f in files],
            "episode": str(episode) if episode else None,
            "manifest": str(manifest) if manifest.exists() else None,
            **pushed, **state, "tried": tried}


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if "--credentials" in argv:
        print(json.dumps(write_credentials(), ensure_ascii=False, indent=2))
        return 0
    if "--introspect" in argv:
        print(json.dumps(introspect(), ensure_ascii=False, indent=2))
        return 0
    if "--shape" in argv:
        print(json.dumps(token_shape(), ensure_ascii=False, indent=2))
        return 0
    if "--check" in argv:
        result = check_auth()
        result["shape"] = token_shape()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 3
    if "--verify" in argv:
        print(json.dumps(verify_settings(), ensure_ascii=False, indent=2, default=str))
        return 0
    if "--status" in argv:
        ref = f"{creds_info()['username']}/{SLUG}"
        try:
            status = api().kernels_status(ref)
        except BaseException as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}[:300],
                             ensure_ascii=False))
            return 3
        state = norm_state(status)
        print(json.dumps({"slug": ref, "status": state,
                          "failure": getattr(status, "failure_message", None),
                          "hint": QUEUE_HINT if state == "queued" else None},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if "--cancel" in argv:
        try:
            api().kernels_cancel(f"{creds_info()['username']}/{SLUG}")
            print(json.dumps({"cancelled": True}, ensure_ascii=False))
        except BaseException as exc:  # noqa: BLE001
            print(json.dumps({"cancelled": False, "error": str(exc)[:200]},
                             ensure_ascii=False))
        return 0
    if "--push" in argv:
        print(json.dumps(push(), ensure_ascii=False, indent=2))
        return 0
    if "--wait" in argv:
        print(json.dumps(wait(), ensure_ascii=False, indent=2))
        return 0
    if "--fetch" in argv:
        print(fetch())
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
