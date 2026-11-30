"""هل اعتماد Kaggle صالح؟ يستخدم مكتبة kaggle نفسها التي يستخدمها runner.

درس من تشغيل حقيقي: KAGGLE_API_TOKEN الحالي يبدأ بـKGAT — أي أنه **access
token** جديد لا مفتاح API قديم (32 حرفاً). الفحص بـBasic auth كان يعطي 401
ويوهم بأن التوكن تالف. المكتبة تعرف كيف تتعامل مع النوعين.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

print(json.dumps({"user_present": bool(os.environ.get("KAGGLE_USERNAME")),
                  "key_present": bool(os.environ.get("KAGGLE_API_TOKEN")),
                  "key_len": len(os.environ.get("KAGGLE_API_TOKEN", "")),
                  "key_prefix": os.environ.get("KAGGLE_API_TOKEN", "")[:4]},
                 ensure_ascii=False))

try:
    from empire import kaggle_cloud  # noqa: PLC0415

    api = kaggle_cloud.client()
    who = api.get_config_value(api.CONFIG_NAME_USER)
    print("المصادقة نجحت · المستخدم:", who)
    kernels = api.kernels_list(mine=True, page_size=5) or []
    print("أنوية على الحساب:", len(kernels))
    for kernel in kernels[:5]:
        print("  ·", getattr(kernel, "ref", getattr(kernel, "title", "?")))
except Exception as exc:  # noqa: BLE001
    print("فشل:", type(exc).__name__, str(exc)[:300])
    print("::error title=Kaggle::" + f"{type(exc).__name__}: {str(exc)[:200]}")
