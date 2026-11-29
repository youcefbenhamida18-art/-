/* AniForge 3D Studio — front-end (vanilla JS, no build step) */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n, d = 1) => Number(n ?? 0).toFixed(d);

  const state = {
    presets: null,
    project: null,
    projects: [],
    integrations: [],
    stages: [],
    system: null,
    styleDraft: null,
    activeJobIds: new Set(),
    drawerShot: null,
  };

  // ---------------------------------------------------------------- api
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!res.ok) throw new Error((data && (data.detail || data.error)) || `HTTP ${res.status}`);
    return data;
  }

  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), kind === "error" ? 6500 : 3800);
  }

  // ---------------------------------------------------------------- boot
  async function boot() {
    try {
      const [presets, projects, system] = await Promise.all([
        api("/api/presets"), api("/api/projects"), api("/api/system"),
      ]);
      state.presets = presets;
      state.projects = projects.projects;
      state.system = system;
      buildStyleSelect();
      buildActionSelect();
      renderSystem();
      renderProjectsPicker();
      if (state.projects.length) {
        await openProject(state.projects[0].slug);
      } else {
        setEmptyStudio();
      }
      refreshIntegrations();
      bindGlobal();
      pollJobs();
    } catch (err) {
      toast(`فشل الاتصال بالخادم: ${err.message}`, "error");
    }
  }

  function setEmptyStudio() {
    $("#heroStats").innerHTML = `<div class="stat"><b>0</b><span>مشاريع</span></div><div class="stat"><b>—</b><span>لقطات</span></div>`;
    $("#shotGrid").innerHTML = `<div class="empty"><b>لا يوجد مشروع بعد</b>أنشئ مشروعاً جديداً أو اكتب فكرة في الأعلى ثم اضغط «توليد الحلقة».</div>`;
  }

  // ---------------------------------------------------------------- selects
  function buildStyleSelect() {
    $("#styleSelect").innerHTML = Object.entries(state.presets.styles)
      .map(([k, v]) => `<option value="${k}">${esc(v.label)}</option>`).join("");
    $("#actionSelect").innerHTML = Object.entries(state.presets.actions)
      .map(([k, v]) => `<option value="${k}">${esc(v.label)}</option>`).join("");
  }

  function renderProjectsPicker() {
    if (!state.projects.length) {
      $("#projectPicker").innerHTML = "";
      return;
    }
    $("#projectPicker").innerHTML = `<select id="projectSelect">${state.projects
      .map((p) => `<option value="${p.slug}" ${state.project && p.slug === state.project.slug ? "selected" : ""}>${esc(p.title)} · ${p.shots} لقطة</option>`)
      .join("")}</select>`;
    $("#projectSelect").onchange = (e) => openProject(e.target.value);
  }

  // ---------------------------------------------------------------- project
  async function openProject(slug) {
    state.project = await api(`/api/projects/${slug}`);
    state.styleDraft = null;
    $("#brief").value = state.project.logline || "";
    $("#runtime").value = state.project.episode?.runtime_s || 45;
    $("#charCount").value = Math.max(1, state.project.characters.length);
    $("#styleSelect").value = state.project.style.preset;
    $("#countShots").textContent = state.project.stats.shots;
    $("#countCast").textContent = state.project.stats.characters;
    $("#fps").value = state.project.engine.fps;
    $("#resX").value = state.project.engine.resolution[0];
    $("#resY").value = state.project.engine.resolution[1];
    renderHero();
    renderStylePanel();
    renderPlan();
    renderShots();
    renderCast();
    renderTimeline();
    renderEpisode();
    renderEngine();
    renderProjectsPicker();
  }

  function renderHero() {
    const s = state.project.stats;
    $("#heroStats").innerHTML = `
      <div class="stat"><b>${s.shots}</b><span>لقطة</span></div>
      <div class="stat"><b>${s.rendered}</b><span>مُصيّرة</span></div>
      <div class="stat"><b>${fmt(s.runtime_s)}s</b><span>مدة</span></div>
      <div class="stat"><b>${s.characters}</b><span>شخصية</span></div>`;
  }

  function currentStyle() {
    return state.styleDraft || state.project.style.preset;
  }

  function renderStylePanel() {
    const presetKey = currentStyle();
    const preset = state.presets.styles[presetKey];
    $("#styleSelect").value = presetKey;
    $("#styleName").textContent = preset.label;
    $("#styleCards").innerHTML = Object.entries(state.presets.styles).map(([k, v]) => `
      <button class="style-card ${k === presetKey ? "active" : ""}" data-style="${k}">
        <div class="swatch" style="background:linear-gradient(120deg, ${v.palette[0]}, ${v.palette[2]}, ${v.palette[4]})"></div>
        <b>${esc(v.label.split("—")[1] || v.label)}</b>
        <small>${esc(v.summary)}</small>
      </button>`).join("");
    $$("#styleCards .style-card").forEach((b) => {
      b.onclick = async () => {
        state.styleDraft = b.dataset.style;
        renderStylePanel();
        await api(`/api/projects/${state.project.slug}`, {
          method: "PUT",
          body: { style: { ...state.project.style, preset: b.dataset.style, summary: state.presets.styles[b.dataset.style].summary, palette: state.presets.styles[b.dataset.style].palette, lut: state.presets.styles[b.dataset.style].grade_lut } },
        });
        await openProject(state.project.slug);
      };
    });
    $("#stylePalette").innerHTML = preset.palette.map((c) => `<span style="background:${c}" title="${c}"></span>`).join("");
    $("#styleSpecs").innerHTML = [
      ["Key", `${preset.key_temp}K`],
      ["Rim", `${preset.rim_color} ×${preset.rim_strength}`],
      ["Exposure", preset.exposure],
      ["Bloom", preset.bloom],
      ["Outline", `${preset.outline_px}px`],
      ["Cel steps", preset.cel_steps],
      ["Fog", `${preset.fog_color} @ ${preset.fog_density}`],
      ["FX", preset.fx],
      ["LUT", preset.grade_lut],
    ].map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  }

  function renderPlan() {
    const plan = state.project.plan;
    if (!plan) {
      $("#planBody").className = "plan-body muted";
      $("#planBody").textContent = "لم يتم التخطيط بعد. اكتب فكرة واضغط «توليد الحلقة».";
      return;
    }
    $("#planBody").className = "plan-body";
    const shots = state.project.shots;
    $("#planBody").innerHTML = `
      <div class="plan-block">
        <div><h4>الملخص</h4><ul>
          <li>الأسلوب: ${esc(plan.style)}</li>
          <li>نمط الحركة: ${esc(plan.action)}</li>
          <li>عدد اللقطات: ${plan.shot_count}</li>
          <li>المدة التقديرية: ${fmt(plan.estimated_runtime_s)}s</li>
          <li>Seed: ${plan.seed}</li>
        </ul></div>
        <div><h4>أهداف التصدير</h4><ul>${(plan.render_targets || []).map((t) => `<li>${esc(t)}</li>`).join("")}${(plan.ai_targets || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>
        <div><h4>الاستمرارية</h4><ul>${(plan.continuity || []).map((t) => `<li>${esc(t)}</li>`).join("") || "<li>—</li>"}</ul></div>
        <div><h4>قائمة التنفيذ</h4><ul>${(plan.checklist || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>
      </div>
      <div class="row"><span class="hint">اضغط على أي لقطة لتحرير الوصف، الكاميرا، الحوار أو تصديرها.</span></div>`;
    $("#countShots").textContent = shots.length;
  }

  // ---------------------------------------------------------------- shots
  const STATUS_LABEL = { draft: "مسودة", planned: "مخططة", queued: "في الطابور", rendered: "مُصيّرة", approved: "معتمدة" };

  function renderShots() {
    const shots = state.project.shots;
    $("#shotsHint").textContent = `${shots.length} لقطة · ${fmt(state.project.stats.runtime_s)} ثانية`;
    if (!shots.length) {
      $("#shotGrid").innerHTML = `<div class="empty"><b>لا لقطات</b>ولّد الحلقة من تبويب الاستوديو.</div>`;
      return;
    }
    $("#shotGrid").innerHTML = shots.map((s) => {
      const r = s.renders?.preview;
      const thumb = r ? (r.poster ? `<div class="shot-thumb" style="background-image:url('${r.poster}')"><span class="badge status-${s.status}">${s.code}</span><span class="badge" style="inset-inline-start:auto;inset-inline-end:8px">${fmt(s.duration_s)}s</span></div>`
        : `<video class="shot-thumb" src="${r.url}" muted loop playsinline preload="metadata"></video>`) : `<div class="shot-thumb"><span class="placeholder">☾</span><span class="badge status-${s.status}">${s.code}</span></div>`;
      return `<article class="shot-card" data-shot="${s.id}">
        ${thumb}
        <div class="shot-meta">
          <b>${esc(s.title || s.code)}</b>
          <small>${esc(s.beat || "—")}</small>
          <div class="chiprow">
            <span class="chip">${esc(s.camera.shot_size)}</span>
            <span class="chip">${esc(s.camera.move)}</span>
            <span class="chip">${s.frames}f / ${s.fps}fps</span>
            <span class="chip">${STATUS_LABEL[s.status] || s.status}</span>
            ${r && r.renderer ? `<span class="chip">${esc(r.renderer)}</span>` : ""}
          </div>
        </div>
        <div class="shot-actions">
          <button class="btn small" data-act="render" data-id="${s.id}">تصدير</button>
          <button class="btn small ghost" data-act="edit" data-id="${s.id}">تحرير</button>
          ${r ? `<a class="btn small ghost" href="${r.url}" target="_blank">تشغيل</a>` : ""}
        </div>
      </article>`;
    }).join("");
    $$("#shotGrid [data-act]").forEach((b) => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        if (b.dataset.act === "render") renderShot(b.dataset.id);
        else openDrawer(b.dataset.id);
      };
    });
    $$("#shotGrid .shot-card").forEach((card) => { card.onclick = () => openDrawer(card.dataset.shot); });
    $$("#shotGrid video").forEach((v) => {
      v.onmouseenter = () => v.play().catch(() => {});
      v.onmouseleave = () => { v.pause(); v.currentTime = 0; };
    });
  }

  async function renderShot(id) {
    const job = await api(`/api/projects/${state.project.slug}/shots/${id}/render`, { method: "POST", body: {} });
    watchJob(job);
    toast("تم إرسال اللقطة إلى المُصيّر…");
  }

  function openDrawer(id) {
    const shot = state.project.shots.find((s) => s.id === id);
    if (!shot) return;
    state.drawerShot = shot;
    $("#drawerCode").textContent = shot.code;
    $("#drawerTitle").textContent = shot.title || shot.code;
    const r = shot.renders?.preview;
    $("#drawerBody").innerHTML = `
      ${r ? `<div class="mini-player">${r.poster ? `<img src="${r.poster}" />` : ""}<video src="${r.url}" controls playsinline poster="${r.poster || ""}"></video></div>` : ""}
      <label>العنوان<input id="dTitle" value="${esc(shot.title)}" /></label>
      <label>البيت الدرامي (beat)<input id="dBeat" value="${esc(shot.beat)}" /></label>
      <div class="row">
        <label>الأسلوب<select id="dStyle">${Object.entries(state.presets.styles).map(([k, v]) => `<option value="${k}" ${k === shot.style ? "selected" : ""}>${esc(v.label)}</option>`).join("")}</select></label>
        <label>الحركة<select id="dAction">${Object.entries(state.presets.actions).map(([k, v]) => `<option value="${k}" ${k === shot.action ? "selected" : ""}>${esc(v.label)}</option>`).join("")}</select></label>
      </div>
      <div class="row">
        <label>حجم اللقطة<select id="dSize">${["extreme_wide", "wide", "medium", "close", "extreme_close", "over_shoulder"].map((v) => `<option ${v === shot.camera.shot_size ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label>حركة الكاميرا<select id="dMove">${Object.entries(state.presets.camera_moves).map(([k, v]) => `<option value="${k}" ${k === shot.camera.move ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
        <label>عدسة (mm)<input type="number" id="dLens" value="${shot.camera.focal_mm}" /></label>
      </div>
      <div class="row">
        <label>الإطارات<input type="number" id="dFrames" value="${shot.frames}" /></label>
        <label>FPS<input type="number" id="dFps" value="${shot.fps}" /></label>
        <label>Shake/Motion<input type="number" step="0.05" min="0" max="1" id="dMotion" value="${shot.motion}" /></label>
        <label>Seed<input type="number" id="dSeed" value="${shot.seed}" /></label>
      </div>
      <label>الحوار (نص المتحدث)<textarea id="dDialogue" rows="2">${esc(shot.dialogue?.text || "")}</textarea></label>
      <label>الوصف الإنتاجي (Prompt)<textarea id="dPrompt" rows="6" dir="ltr">${esc(shot.prompt)}</textarea></label>
      <div class="row">
        <button class="btn primary" id="dSave">حفظ</button>
        <button class="btn" id="dRender">تصدير اللقطة</button>
        <button class="btn ghost" id="dVoice">توليد الصوت</button>
        <button class="btn ghost" id="dPkg">حزمة Blender</button>
        <button class="btn ghost" id="dCopy">نسخ الوصف</button>
      </div>
      <details><summary>حالة الإنتاج</summary><pre class="code-block">${esc(JSON.stringify({ status: shot.status, renders: shot.renders, job_ids: shot.job_ids }, null, 2))}</pre></details>
      <details><summary>بيانات اللقطة</summary><pre class="code-block">${esc(JSON.stringify(shot, null, 2))}</pre></details>`;

    $("#dSave").onclick = async () => {
      const patch = {
        title: $("#dTitle").value,
        beat: $("#dBeat").value,
        style: $("#dStyle").value,
        action: $("#dAction").value,
        frames: +$("#dFrames").value,
        fps: +$("#dFps").value,
        seed: +$("#dSeed").value,
        motion: +$("#dMotion").value,
        prompt: $("#dPrompt").value,
        camera: { shot_size: $("#dSize").value, move: $("#dMove").value, focal_mm: +$("#dLens").value },
        dialogue: { text: $("#dDialogue").value, speaker: shot.dialogue?.speaker || shot.characters[0] },
      };
      await api(`/api/projects/${state.project.slug}/shots/${shot.id}`, { method: "PUT", body: patch });
      closeDrawer();
      await openProject(state.project.slug);
      toast("تم حفظ اللقطة", "ok");
    };
    $("#dRender").onclick = () => { renderShot(shot.id); closeDrawer(); };
    $("#dVoice").onclick = async () => {
      try {
        const info = await api(`/api/projects/${state.project.slug}/shots/${shot.id}/voice`, { method: "POST", body: {} });
        toast(`الصوت جاهز (${info.backend}, ${fmt(info.duration_s)}s)`, "ok");
      } catch (e) { toast(e.message, "error"); }
    };
    $("#dPkg").onclick = async () => {
      const info = await api(`/api/projects/${state.project.slug}/shots/${shot.id}/blender-package`, { method: "POST", body: {} });
      $("#drawerBody").insertAdjacentHTML("beforeend", `<div class="panel"><h3>حزمة Blender</h3><pre class="code-block">${esc(info.run)}</pre></div>`);
      toast("تم إنشاء حزمة Blender", "ok");
    };
    $("#dCopy").onclick = () => { navigator.clipboard.writeText($("#dPrompt").value); toast("تم نسخ الوصف"); };
    $("#drawer").classList.add("show");
    $("#drawerBackdrop").classList.add("show");
  }

  function closeDrawer() {
    $("#drawer").classList.remove("show");
    $("#drawerBackdrop").classList.remove("show");
  }

  // ---------------------------------------------------------------- cast
  const HAIR_STYLES = ["long_layer", "short_spiky", "twin_tails", "ponytail"];
  const OUTFITS = ["haori_uniform", "demon_armor", "kimono", "traveler_cloak", "slayer_corp"];
  function renderCast() {
    const cast = state.project.characters;
    if (!cast.length) {
      $("#castGrid").innerHTML = `<div class="empty"><b>لا شخصيات</b>ولّد الحلقة أو أضف شخصية.</div>`;
      return;
    }
    $("#castGrid").innerHTML = cast.map((c) => `
      <article class="cast-card" data-cid="${c.id}">
        <div class="cast-top">
          <div class="avatar" style="background:linear-gradient(140deg, ${c.outfit.primary}, ${c.outfit.accent})">${esc((c.name || "?").slice(0, 2))}</div>
          <div><b>${esc(c.name)}</b><br><small class="hint">${esc(c.role)} · ${esc(c.fx_affinity)} · ${fmt(c.height_m, 2)}m</small></div>
        </div>
        <div class="row">
          <label>الاسم<input data-f="name" value="${esc(c.name)}" /></label>
          <label>الدور<select data-f="role">${["lead", "rival", "mentor", "creature", "crowd"].map((r) => `<option ${r === c.role ? "selected" : ""}>${r}</option>`).join("")}</select></label>
        </div>
        <div class="row">
          <label>تسريحة الشعر<select data-f="hair.style">${HAIR_STYLES.map((h) => `<option ${h === c.hair.style ? "selected" : ""}>${h}</option>`).join("")}</select></label>
          <label>لون الشعر<input type="color" data-f="hair.color" value="${c.hair.color}" /></label>
        </div>
        <div class="row">
          <label>نوع الزي<select data-f="outfit.type">${OUTFITS.map((o) => `<option ${o === c.outfit.type ? "selected" : ""}>${o}</option>`).join("")}</select></label>
          <label>زي رئيسي<input type="color" data-f="outfit.primary" value="${c.outfit.primary}" /></label>
          <label>زي ثانوي<input type="color" data-f="outfit.secondary" value="${c.outfit.secondary}" /></label>
          <label>لون مميز<input type="color" data-f="outfit.accent" value="${c.outfit.accent}" /></label>
        </div>
        <div class="row">
          <label>لون القزحية<input type="color" data-f="eyes.iris_color" value="${c.eyes.iris_color}" /></label>
          <label>شكل البؤبؤ<select data-f="eyes.pupil_shape">${["round", "slit"].map((p) => `<option ${p === c.eyes.pupil_shape ? "selected" : ""}>${p}</option>`).join("")}</select></label>
          <label>توهج العين<input type="number" step="0.05" min="0" max="1" data-f="eyes.glow" value="${c.eyes.glow}" /></label>
        </div>
        <div class="row">
          <label>صوت<select data-f="voice.speaker">${["male_hero", "male_rival", "female_hero", "female_rival", "child", "creature", "narrator"].map((v) => `<option ${v === c.voice.speaker ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <label>طبقة الصوت (semitones)<input type="number" step="1" data-f="voice.pitch" value="${c.voice.pitch}" /></label>
          <label>سرعة الكلام<input type="number" step="0.05" data-f="voice.speed" value="${c.voice.speed}" /></label>
        </div>
        <div class="row">
          <label>سيف<select data-f="sword.present">${["true", "false"].map((v) => `<option value="${v}" ${String(!!c.sword.present) === v ? "selected" : ""}>${v === "true" ? "نعم" : "لا"}</option>`).join("")}</select></label>
          <label>طاقة/عنصر<select data-f="fx_affinity">${["flame", "water", "thunder", "wind", "moon", "shadow"].map((v) => `<option ${v === c.fx_affinity ? "selected" : ""}>${v}</option>`).join("")}</select></label>
          <label>موديل 3D<input data-f="model_path" placeholder="path/to/char.vrm" value="${esc(c.model_path || "")}" /></label>
        </div>
        <div class="row"><button class="btn small" data-save="${c.id}">حفظ</button><button class="btn small ghost" data-del="${c.id}">حذف</button></div>
      </article>`).join("");

    $$("#castGrid [data-save]").forEach((b) => {
      b.onclick = async () => {
        const card = b.closest(".cast-card");
        const patch = {};
        $$("[data-f]", card).forEach((inp) => {
          const path = inp.dataset.f.split(".");
          let val = inp.value;
          if (inp.type === "number") val = Number(val);
          if (path[0] === "sword") val = { ...(patch.sword || {}), present: val === "true" };
          let target = patch;
          path.forEach((k, i) => {
            if (i === path.length - 1) target[k] = val;
            else target = (target[k] = target[k] || {});
          });
        });
        await api(`/api/projects/${state.project.slug}/characters/${b.dataset.save}`, { method: "PUT", body: patch });
        await openProject(state.project.slug);
        toast("تم تحديث الشخصية", "ok");
      };
    });
    $$("#castGrid [data-del]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("حذف هذه الشخصية؟")) return;
        await api(`/api/projects/${state.project.slug}/characters/${b.dataset.del}`, { method: "DELETE" });
        await openProject(state.project.slug);
      };
    });
  }

  // ---------------------------------------------------------------- edit
  function renderTimeline() {
    $("#timeline").innerHTML = state.project.shots.map((s) => `<li><b>${s.code}</b> — ${esc(s.title || "")} <small>(${fmt(s.duration_s)}s · ${s.frames}f)</small></li>`).join("");
  }

  function renderEpisode() {
    const url = state.project.episode_url;
    $("#episodeBox").innerHTML = url
      ? `<video src="${url}?t=${Date.now()}" controls playsinline></video><div class="row"><a class="btn small ghost" href="${url}" download>تنزيل MP4</a></div>`
      : `<span class="muted">لم يتم التجميع بعد — اضغط «تجميع الحلقة» بعد تصدير اللقطات.</span>`;
  }

  // ---------------------------------------------------------------- engine
  const RENDERERS = [
    ["aniforge_preview", "AniForge Preview (مدمج)", "مُصيّر NPR داخلي سريع: cel-shading، خطوط حبر، ضباب، جزيئات، LUT — يعمل بدون GPU."],
    ["fight3d", "Fight 3D (شخصيات مُهيكلة)", "قتال حقيقي: شخصيات GLB بمفاصل وعظام + سيوف + كاميرا سينمائية + سماء مرسومة، فوقه حبر بأنمي — يعمل بدون GPU."],
    ["blender", "Blender EEVEE (headless)", "يبني .blend فعلي لكل لقطة (Toon Node Group + Rigify + Freestyle) ويصيّره عبر Blender CLI."],
    ["goo_engine", "Goo Engine (NPR fork)", "نفس مسار Blender لكن بمحرك Goo Engine المتخصص في الأنمي عند تثبيته."],
    ["anisora", "Index-AniSora V3 (I2V)", "يصيّر الإطار المفتاحي ثم يمرّره لنموذج AniSora لتوليد الحركة (يتطلب GPU و$ANISORA_HOME)."],
    ["comfyui", "ComfyUI AnimateDiff", "يرسل الإطار المفتاحي لـ ComfyUI مع workflow جاهز (يتطلب $COMFYUI_URL)."],
  ];
  function renderEngine() {
    const current = state.project.engine.renderer;
    $("#rendererCards").innerHTML = RENDERERS.map(([k, label, desc]) => `
      <button class="renderer-card ${k === current ? "active" : ""}" data-renderer="${k}"><b>${esc(label)}</b><small>${esc(desc)}</small></button>`).join("");
    $$("#rendererCards .renderer-card").forEach((b) => {
      b.onclick = async () => {
        await api(`/api/projects/${state.project.slug}`, { method: "PUT", body: { engine: { ...state.project.engine, renderer: b.dataset.renderer } } });
        await openProject(state.project.slug);
        toast(`المُصيّر: ${b.dataset.renderer}`, "ok");
      };
    });
  }

  function renderSystem() {
    const s = state.system;
    if (!s) return;
    $("#systemSpecs").innerHTML = [
      ["الإصدار", s.version], ["Python", s.python], ["المنصّة", s.platform],
      ["Blender", s.blender || "غير مثبت"], ["Goo Engine", s.goo || "غير مثبت"],
      ["ffmpeg", s.ffmpeg], ["TTS", Object.entries(s.audio_backends).filter(([, v]) => v).map(([k]) => k).join(", ")],
      ["مجلد البيانات", s.home], ["المشاريع", s.projects],
    ].map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
    $("#systemRaw").textContent = JSON.stringify(s, null, 2);
  }

  // ---------------------------------------------------------------- integrations
  async function refreshIntegrations() {
    const data = await api("/api/integrations");
    state.integrations = data.integrations;
    state.stages = data.stages;
    const STAGE_AR = { direction: "الإخراج", character: "الشخصيات", animation: "التحريك", render: "التصيير", ai_video: "فيديو AI", audio: "الصوت", lipsync: "مزامنة الشفاه", edit: "المونتاج", manage: "الإدارة" };
    $("#stageReport").innerHTML = state.stages.map((s) => `
      <div class="stage"><b>${STAGE_AR[s.stage] || s.stage}</b>
        <div class="bar"><i style="width:${Math.round((s.available / Math.max(1, s.tools)) * 100)}%"></i></div>
        <small>${s.available}/${s.tools} أداة مثبتة · بديل مدمج ✓</small></div>`).join("");
    $("#integrationList").innerHTML = state.integrations.map((i) => `
      <article class="integration">
        <header>
          <h4>${esc(i.name)} ${i.available ? `<span class="tag ok">مثبت</span>` : `<span class="tag off">غير مثبت</span>`}
            <span class="tag lic">${esc(i.license)}</span>
            <span class="tag">${esc(i.commercial_ok)}</span></h4>
          <a href="${i.repo}" target="_blank" rel="noopener">GitHub ↗</a>
        </header>
        <p>${esc(i.role)}</p>
        <small class="hint">${esc(i.detail)}</small>
        <details><summary>التثبيت والأوامر</summary><pre class="code-block">${esc(i.install.join("\n"))}${i.env.length ? `\n\n# متغيرات البيئة\n${i.env.map((e) => `export ${e}=...`).join("\n")}` : ""}${i.caveats ? `\n\n# ملاحظة ترخيص\n${i.caveats}` : ""}</pre></details>
      </article>`).join("");
  }


  // ---------------------------------------------------------------- assets
  let lastCatalogue = null;
  async function refreshAssets() {
    const data = await api("/api/assets/catalogue");
    lastCatalogue = data;
    $("#assetCatalogue").innerHTML = data.entries.map((e) => `
      <article class="integration">
        <header>
          <h4>${esc(e.name)} <span class="quality">${e.quality}/10</span>
            <span class="tag ${e.commercial_ok === "no" ? "off" : "ok"}">${esc(e.commercial_ok)}</span>
            <span class="tag lic">${esc(e.kind)}</span></h4>
          <a href="${e.url}" target="_blank" rel="noopener">المصدر ↗</a>
        </header>
        <p>${esc(e.role)}</p>
        <small class="hint">الرخصة: ${esc(e.license)}${e.size_hint ? " · الحجم: " + esc(e.size_hint) : ""}</small>
        <details><summary>كيف يُدمج في الاستوديو</summary><pre class="code-block">${esc(e.install)}${e.notes ? "\n\n# ملاحظة\n" + esc(e.notes) : ""}</pre></details>
      </article>`).join("");
    $("#assetStats").innerHTML = `<div class="stat"><b>${data.entries.length}</b><span>مصدر معتمد</span></div>
      <div class="stat"><b>${data.entries.filter((e) => e.quality === 10).length}</b><span>بجودة 10/10</span></div>
      <div class="stat"><b>${data.entries.filter((e) => e.commercial_ok === "yes").length}</b><span>تجاري بالكامل</span></div>`;
    if (data.problems.length) toast(`تحذير الأصول: ${data.problems[0]}`, "error");
    const idx = await api("/api/assets/index");
    renderCoverage(idx.coverage, idx.indexed ? idx : null);
  }

  function renderCoverage(cov, idx) {
    if (!cov) return;
    const have = idx ? idx.by_kind : {};
    $("#assetCoverage").innerHTML = `
      <div class="coverage-bar"><i style="width:${cov.readiness}%"></i></div>
      <p class="hint">${idx ? `${idx.files} ملف · ${idx.total_gb} GB · ${esc(idx.root)}` : "لا فهرس على القرص بعد — افحص مجلد الأصول."}</p>
      <div class="asset-grid">
        ${Object.entries(have).map(([k, v]) => `<div class="asset-card"><b>${esc(k)}</b><small>${v.count} ملف · ${v.gb} GB</small></div>`).join("") || ""}
      </div>
      ${cov.missing.length ? `<p class="hint" style="margin-top:10px">نواقص: ${cov.missing.map((m) => esc(m.label)).join(" · ")}</p>` : `<p class="hint" style="margin-top:10px">كل الفئات مغطّاة ✓</p>`}`;
  }

  async function scanAssets() {
    const root = $("#assetRoot").value.trim();
    if (!root) { toast("اكتب مسار مجلد الأصول", "error"); return; }
    toast("جارٍ فحص القرص…");
    try {
      const data = await api("/api/assets/scan", { method: "POST", body: { root, max_files: +$("#assetMaxFiles").value } });
      renderCoverage(data.coverage, { files: data.files, total_gb: data.total_gb, root: data.root, by_kind: data.by_kind });
      toast(`فُحص ${data.files} ملف (${data.total_gb} GB)`, "ok");
    } catch (err) { toast(err.message, "error"); }
  }

  // ---------------------------------------------------------------- farm + publish
  async function refreshFarm() {
    const [farm, yt, dv] = await Promise.all([
      api("/api/farm"), api("/api/youtube/status"), api("/api/demo-vid/status"),
    ]);
    $("#farmJoin").textContent = farm.enabled
      ? farm.join_command
      : "المزرعة معطّلة — ثبّت ANIFORGE_FARM_TOKEN في .env ثم أعد تشغيل الخادم.";
    const q = farm.queue || {};
    $("#farmWorkers").innerHTML = farm.workers.length
      ? farm.workers.map((w) => `<div class="worker-row">
          <div><span class="dot ${esc(w.status)}"></span><b>${esc(w.name)}</b>
            <small>${esc(w.kind)} · ${esc(w.gpu || "cpu")} · ${w.jobs_done} ناجحة / ${w.jobs_failed} فاشلة</small></div>
          <small>${Math.round((Date.now() / 1000 - w.last_seen))}s</small></div>`).join("")
      : `<p class="muted">لا يوجد عمّال. شغّل دفتر Kaggle ثم ألصق أمر الانضمام.</p>`;
    $("#farmJobs").innerHTML = `<p class="hint">قيد الانتظار ${q.queued || 0} · قيد التنفيذ ${q.claimed || 0} · مكتملة ${q.done || 0} · فاشلة ${q.error || 0}</p>`
      + (farm.jobs || []).slice(0, 12).map((j) => `<div class="job-row">
          <div><b>${esc(j.shot_code)}</b> <small>${esc(j.renderer)} · ${esc(j.worker || "—")} · ${esc(j.message || j.status)}</small></div>
          <small>${Math.round(j.progress * 100)}%</small></div>`).join("");
    $("#ytStatus").innerHTML = yt.configured
      ? (yt.ok ? `<b>${esc(yt.channel)}</b><br><small class="hint">${esc(yt.subscribers ?? "?")} مشترك · ${esc(yt.videos ?? "?")} فيديو</small>`
               : `<span class="tag off">خطأ</span> <small>${esc(yt.error)}</small>`)
      : `<span class="tag off">غير مربوط</span><small class="hint">${esc(yt.hint)}</small>`;
    $("#trailerStatus").innerHTML = dv.available
      ? `<span class="tag ok">متاح</span>`
      : `<span class="tag off">غير مثبت</span><small class="hint">${esc(dv.install)}</small>`;
  }

  async function publishEpisode() {
    if (!state.project) return;
    if (!confirm(`نشر «${state.project.title}» على يوتيوب (${$("#ytPrivacy").value})؟`)) return;
    toast("جارٍ الرفع إلى يوتيوب…");
    try {
      const res = await api(`/api/projects/${state.project.slug}/publish/youtube`, {
        method: "POST", body: { privacy: $("#ytPrivacy").value },
      });
      toast(`نُشر: ${res.url}`, "ok");
      refreshFarm();
    } catch (err) { toast(err.message, "error"); }
  }

  async function makeTrailer() {
    if (!state.project) return;
    toast("demo-vid-mcp يعمل… قد يأخذ دقائق");
    try {
      const res = await api(`/api/projects/${state.project.slug}/trailer`, {
        method: "POST", body: { base_url: $("#trailerBase").value },
      });
      toast("تم توليد الإعلان", "ok");
      $("#trailerStatus").innerHTML = `<pre class="code-block">${esc(JSON.stringify(res.result, null, 2).slice(0, 1200))}</pre>`;
    } catch (err) { toast(err.message, "error"); }
  }

  async function enqueueFarm() {
    if (!state.project) return;
    try {
      const data = await api(`/api/projects/${state.project.slug}/farm/enqueue`, { method: "POST", body: {} });
      toast(`أُرسلت ${data.enqueued} لقطة إلى المزرعة`, "ok");
      refreshFarm();
    } catch (err) { toast(err.message, "error"); }
  }

  // ---------------------------------------------------------------- jobs
  function watchJob(job) {
    state.activeJobIds.add(job.id);
    renderJobBar();
  }

  async function pollJobs() {
    setInterval(async () => {
      if (!state.activeJobIds.size) return;
      let anyDone = false;
      for (const id of [...state.activeJobIds]) {
        try {
          const j = await api(`/api/jobs/${id}`);
          if (["done", "error", "cancelled"].includes(j.status)) {
            state.activeJobIds.delete(id);
            anyDone = true;
            if (j.status === "done") toast(`انتهى: ${j.kind} ${j.shot || ""}`, "ok");
            else toast(`فشل: ${j.result?.error || j.message}`, "error");
          }
        } catch { state.activeJobIds.delete(id); }
      }
      renderJobBar();
      if (anyDone && state.project) await openProject(state.project.slug);
    }, 1500);
  }

  async function renderJobBar() {
    const bar = $("#jobbar");
    if (!state.activeJobIds.size) { bar.innerHTML = `<span class="hint">لا مهام قيد التنفيذ</span>`; return; }
    const jobs = await Promise.all([...state.activeJobIds].map((id) => api(`/api/jobs/${id}`).catch(() => null)));
    bar.innerHTML = jobs.filter(Boolean).map((j) => `
      <div class="job ${j.status}"><span>${esc(j.kind)}${j.shot ? ` · ${esc(j.shot)}` : ""}</span>
        <div class="bar"><i style="width:${Math.round((j.progress || 0) * 100)}%"></i></div>
        <small>${esc(j.message || j.status)}</small></div>`).join("");
  }

  // ---------------------------------------------------------------- actions
  async function planProject(replaceShots = true) {
    const brief = $("#brief").value.trim();
    if (!brief) { toast("اكتب الفكرة أولاً", "error"); return; }
    if (!state.project) {
      const body = {
        title: brief.slice(0, 40),
        brief,
        runtime_s: +$("#runtime").value,
        characters: +$("#charCount").value,
        style: $("#styleSelect").value,
      };
      const p = await api("/api/projects", { method: "POST", body });
      state.projects = (await api("/api/projects")).projects;
      await openProject(p.slug);
      toast("تم إنشاء المشروع وتوليد اللقطات", "ok");
      return;
    }
    const p = await api(`/api/projects/${state.project.slug}/plan`, {
      method: "POST",
      body: {
        brief,
        runtime_s: +$("#runtime").value,
        characters: +$("#charCount").value,
        style: $("#styleSelect").value || null,
        action: $("#actionSelect").value || null,
        replace_shots: replaceShots,
      },
    });
    state.projects = (await api("/api/projects")).projects;
    await openProject(p.slug);
    toast("تم التخطيط", "ok");
  }

  async function assemble() {
    if (!state.project) return;
    const job = await api(`/api/projects/${state.project.slug}/assemble`, { method: "POST", body: {} });
    watchJob(job);
    toast("بدأ تجميع الحلقة…");
  }

  async function addShot() {
    if (!state.project) return;
    const shot = await api(`/api/projects/${state.project.slug}/shots`, { method: "POST", body: { title: "لقطة جديدة", frames: 48 } });
    await openProject(state.project.slug);
    openDrawer(shot.id);
  }

  async function addCharacter() {
    if (!state.project) return;
    const name = prompt("اسم الشخصية:", "Ronin");
    if (!name) return;
    await api(`/api/projects/${state.project.slug}/characters`, { method: "POST", body: { name, role: "lead" } });
    await openProject(state.project.slug);
  }

  // ---------------------------------------------------------------- events
  function bindGlobal() {
    $$("#tabs button").forEach((b) => {
      b.onclick = () => {
        $$("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
        $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${b.dataset.tab}`));
        if (b.dataset.tab === "pipeline") refreshIntegrations();
        if (b.dataset.tab === "assets") refreshAssets();
        if (b.dataset.tab === "farm") refreshFarm();
      };
    });
    $("#btnPlan").onclick = () => planProject(true);
    $("#btnPlanOnly").onclick = () => planProject(false);
    $("#btnAddShot").onclick = addShot;
    $("#btnAddChar").onclick = addCharacter;
    $("#btnAssemble").onclick = assemble;
    $("#btnAssembleTop").onclick = assemble;
    $("#btnRenderAll").onclick = async () => {
      if (!state.project) return;
      const data = await api(`/api/projects/${state.project.slug}/render-all`, { method: "POST", body: {} });
      data.jobs.forEach(watchJob);
      toast(`تم إرسال ${data.jobs.length} لقطة للتصيير`);
    };
    $("#btnDelete").onclick = async () => {
      if (!state.project || !confirm(`حذف المشروع «${state.project.title}» نهائياً؟`)) return;
      await api(`/api/projects/${state.project.slug}`, { method: "DELETE" });
      state.project = null;
      state.projects = (await api("/api/projects")).projects;
      renderProjectsPicker();
      if (state.projects.length) await openProject(state.projects[0].slug); else setEmptyStudio();
      toast("تم حذف المشروع");
    };
    $("#btnSaveEngine").onclick = async () => {
      await api(`/api/projects/${state.project.slug}`, {
        method: "PUT",
        body: { engine: { ...state.project.engine, fps: +$("#fps").value, resolution: [+$("#resX").value, +$("#resY").value] } },
      });
      await openProject(state.project.slug);
      toast("تم حفظ إعدادات المحرك", "ok");
    };
    $("#btnRefreshIntegrations").onclick = refreshIntegrations;
    $("#btnScanAssets").onclick = scanAssets;
    $("#btnFarmRefresh").onclick = refreshFarm;
    $("#btnFarmEnqueue").onclick = enqueueFarm;
    $("#btnPublish").onclick = publishEpisode;
    $("#btnTrailer").onclick = makeTrailer;
    $("#drawerClose").onclick = closeDrawer;
    $("#drawerBackdrop").onclick = closeDrawer;
    $("#brief").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) planProject(true);
    });
    $("#btnNew").onclick = () => $("#modalBackdrop").classList.add("show");
    $("#modalClose").onclick = () => $("#modalBackdrop").classList.remove("show");
    $("#npEmpty").onclick = async () => {
      const title = $("#npTitle").value.trim() || "Untitled Project";
      const p = await api("/api/projects", { method: "POST", body: { title } });
      $("#modalBackdrop").classList.remove("show");
      state.projects = (await api("/api/projects")).projects;
      await openProject(p.slug);
    };
    $("#npCreate").onclick = async () => {
      const title = $("#npTitle").value.trim();
      const brief = $("#npBrief").value.trim();
      if (!brief) { toast("اكتب الفكرة", "error"); return; }
      const p = await api("/api/projects", {
        method: "POST",
        body: { title: title || brief.slice(0, 40), brief, runtime_s: +$("#npRuntime").value, characters: +$("#npChars").value },
      });
      $("#modalBackdrop").classList.remove("show");
      state.projects = (await api("/api/projects")).projects;
      await openProject(p.slug);
      toast("تم إنشاء المشروع", "ok");
    };
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeDrawer(); $("#modalBackdrop").classList.remove("show"); } });
  }

  boot();
})();
