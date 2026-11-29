# النشر التلقائي على يوتيوب — من refresh token إلى حلقة مباشرة

الهدف: بعد أن ينتهي المونتاج، **تذهب الحلقة إلى قناتك دون لمس أي زر**.

## 1. الفكرة التقنية

يوتيوب لا يقبل كلمة سر. يقبل **OAuth 2.0**، وللنشر غير المراقَب نحتاج
`refresh token` صالحاً (مرة واحدة) ثم كل عملية رفع تبادله بـ`access token` صالح ساعة.

```
refresh_token ──POST /token──▶ access_token (3600s)
      │                              │
      └── يبقى في .env               └── يُستخدم لفتح جلسة رفع resumable
```

### الرفع Resumable (لماذا؟)
الحلقة قد تبلغ مئات الميغابايت. البروتوكول:
1. `POST /upload/youtube/v3/videos?uploadType=resumable&part=snippet,status` → يستلم `Location` (جلسة).
2. نرسل الشرائح بـ`PUT` مع `Content-Range`.
3. أي رد **308** يعني «أكمل من حيث توقفت» — الاستوديو يقرأ `Range` ويستأنف بدقة.
4. النهاية: JSON فيه `id` → رابط الفيديو.

## 2. الحصول على refresh token (مرة واحدة)

1. في [Google Cloud Console](https://console.cloud.google.com):
   - أنشئ مشروعاً → **Enable APIs** → *YouTube Data API v3*.
   - **OAuth consent screen** → External → أضف نفسك كـ Test user.
   - **Credentials** → OAuth client ID → *Desktop app* → انسخ `Client ID` و`Client secret`.
2. في الطرفية:

```bash
export YT_CLIENT_ID=xxxx.apps.googleusercontent.com
export YT_CLIENT_SECRET=GOCSPX-xxxx

python -m studio.integrations.youtube --auth
# افتح الرابط، وافق على صلاحية youtube.upload، ثم انسخ ?code= من رابط الإرجاع

python -m studio.integrations.youtube --code=4/0AX...
# يطبع: YT_REFRESH_TOKEN=1//0g...
```

3. ضعه في `.env` ثم تحقق:

```bash
python -m studio.integrations.youtube --check
# {"channel": "...", "subscribers": "...", "videos": "..."}
```

> **لماذا لا يظهر الفيديو للعامة أحياناً؟** لأن القناة الجديدة (أو غير الموثّقة) يُفرض
> عليها الفيديو المرفوع عبر API أن يكون **private** حتى تُوثَّق. الاستوديو يحترم
> `YT_PRIVACY` لكن يوتيوب قد يفرض `private`. هذا قيد منصة لا خطأ في الكود.

## 3. النشر من الاستوديو

### الواجهة
تبويب **«المزرعة والنشر»** → اختر الخصوصية → **«نشر الحلقة»**.
يُرفع `episode.mp4` + الصورة المصغّرة + الوصف العربي المولّد آلياً (لوجلاين، عدد
اللقطات، الأسلوب، الشخصيات، وسم التقنيات).

### الطرفية
```bash
python scripts/studio_autopilot.py snow-moon-demo --skip-render --publish --privacy unlisted
```

### REST
```bash
curl -X POST localhost:8000/api/projects/snow-moon-demo/publish/youtube \
  -H 'Content-Type: application/json' \
  -d '{"privacy":"unlisted"}'
```

### جدولة إصدار (Premiere)
```bash
curl -X POST localhost:8000/api/projects/snow-moon-demo/publish/youtube \
  -H 'Content-Type: application/json' \
  -d '{"publish_at":"2026-12-01T18:00:00Z","privacy":"private"}'
```
هذا يرفع الفيديو **private** ويجعله عاماً تلقائياً في الوقت المحدد
(`status.publishAt`).

## 4. ما يُنشر تلقائياً

| العنصر | المصدر |
|---|---|
| الفيديو | `data/projects/<slug>/renders/episode.mp4` |
| العنوان | `project.title` (≤100 حرف) |
| الوصف | مولّد من اللوجلاين + اللقطات + الأسلوب + التقنيات (عربي) |
| الوسوم | 9 وسوم ثابتة + النوع |
| المصغّرة | `renders/poster.png` ← `thumbnails/set` |
| التصنيف | `YT_CATEGORY=1` (Film & Animation) |
| اللغة | `ar` |

## 5. سجل النشر
كل عملية نشر تُحفظ داخل المشروع نفسه:

```json
"publishing": {
  "youtube": [{"video_id": "...", "url": "https://youtu.be/...", "privacy": "unlisted", "at": 1764...}]
}
```

## 6. مشاكل شائعة

| الرسالة | السبب | الحل |
|---|---|---|
| `YouTube not configured` | متغيرات ناقصة | راجع `.env` |
| `invalid_grant` | refresh token أُبطل (غيّرت كلمة السر/أزلت الوصول) | أعد `--auth` |
| `quotaExceeded` | حصة يومية 10,000 وحدة (الرفع = 1600) | انتظر أو اطلب زيادة |
| `uploadLimitExceeded` | القناة وصلت حد الرفع اليومي | انشر غداً |
| `video is private` | قناة غير موثّقة | وثّق القناة |
