// Xprinter print server web UI. Vanilla JS, no build step.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const store = {
  get(k, d) { try { const v = localStorage.getItem("xprinter:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("xprinter:" + k, JSON.stringify(v)); } catch { /* private mode */ } },
};

const TABS = ["note", "todo", "label", "image", "code", "history"];
const TEXT_FIELD = { note: "text", todo: "text", label: "text", code: "data" };
const HEAD_DOTS = 864;      // 108 mm print head: the preview is drawn relative to this
const SIDE = 16;            // 2 mm side margins (xprender.LEFT)
const LABEL_INSET = 16;     // 2 mm top inset on labels + 2 mm kept free at the bottom (server config)
const DEFAULTS = {};
const FULL = { x: 0, y: 0, w: 1, h: 1 };
const state = {
  tab: "note", previewCtl: null, previewUrl: null, timer: null, media: {}, loaded: null,
  image: null, view: null, rotate: 0, crop: { ...FULL },
};

// ------------------------------------------------------------------------------ helpers

function toast(msg, bad = false, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("bad", bad);
  t.classList.add("show");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.remove("show"), ms);
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { msg = (await r.json()).error || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return r;
}

function endpoint(tab) {
  if (tab === "note") return "markdown";
  if (tab === "code") return $('[data-panel="code"] [name="kind"]:checked').value;
  return tab;
}

const panel = (tab = state.tab) => $(`[data-panel="${tab}"]`);
const mediaSpec = () => state.media[$("#media").value];
const labelStock = () => { const m = mediaSpec(); return !!m && m.type !== "continuous"; };

function params(tab = state.tab) {
  const out = {};
  for (const el of $$("input, select, textarea", panel(tab))) {
    if (!el.name || el.type === "file" || (el.type === "radio" && !el.checked)) continue;
    out[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  if (tab === "code") delete out.kind;
  if (TEXT_FIELD[tab]) { out.text = out[TEXT_FIELD[tab]]; if (TEXT_FIELD[tab] !== "text") delete out[TEXT_FIELD[tab]]; }
  out.copies = Number($("#copies").value) || 1;
  out.media = $("#media").value;
  return out;
}

function hasContent(tab = state.tab) {
  if (tab === "image") return !!state.view;
  const f = TEXT_FIELD[tab];
  return f ? panel(tab)[f].value.trim() !== "" : false;
}

// ------------------------------------------------------------------------------ persistence

function formValues(tab) {
  const v = {};
  for (const el of $$("input, select, textarea", panel(tab))) {
    if (!el.name || el.type === "file") continue;
    if (el.type === "radio") { if (el.checked) v[el.name] = el.value; }
    else v[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  return v;
}

function saveForm(tab) { store.set("form:" + tab, formValues(tab)); }

function restoreForm(tab, v = store.get("form:" + tab, null)) {
  if (!v) return;
  for (const el of $$("input, select, textarea", panel(tab))) {
    if (!(el.name in v) || el.type === "file") continue;
    if (el.type === "radio") el.checked = el.value === v[el.name];
    else if (el.type === "checkbox") el.checked = !!v[el.name];
    else el.value = v[el.name];
  }
}

// ------------------------------------------------------------------------------ tabs

function syncControls() {
  const qr = endpoint("code") === "qr";
  for (const el of $$(".qr-only")) el.hidden = !qr;
  for (const el of $$(".bc-only")) el.hidden = qr;
  for (const el of $$(".label-stock-only")) el.hidden = !labelStock();
}

function select(tab) {
  if (!TABS.includes(tab)) tab = "note";
  if (state.previewCtl) state.previewCtl.abort();
  clearTimeout(state.timer);
  showPlaceholder("");
  state.tab = tab;
  for (const b of $$(".tabs button")) b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  for (const p of $$(".panel")) p.classList.toggle("active", p.dataset.panel === tab);
  document.body.className = "tab-" + tab;
  $(".preview").hidden = tab === "history";
  $(`.tabs [data-tab="${tab}"]`).scrollIntoView({ block: "nearest", inline: "nearest" });
  if (tab === "history") return loadJobs();
  if (tab === "image") return renderImage();
  schedulePreview(0);
}

function resetTab(tab) {
  restoreForm(tab, DEFAULTS[tab]);
  store.set("form:" + tab, null);
  if (tab === "image") {
    state.image = state.view = null;
    state.rotate = 0;
    state.crop = { ...FULL };
    $(".drop-text").innerHTML = "Choose a photo or picture<br><small>or drop it here</small>";
    $('[data-panel="image"] [name="file"]').value = "";
    $("#cropper").hidden = $("#crop-tools").hidden = true;
  }
  updateOutputs(panel(tab));
  syncControls();
  showPlaceholder("");
  schedulePreview(0);
}

// ------------------------------------------------------------------------------ preview

// The paper strip is drawn at its true width relative to the 108 mm head, so 80 mm, 110 mm and
// 75 mm media look as different as they are.
function sizePaper(dots) {
  const p = $("#paper");
  p.style.maxWidth = "none";
  p.style.width = `${Math.min(100, (dots / HEAD_DOTS) * 100)}%`;
}

function mediaDots() {
  const m = mediaSpec();
  return m ? Math.min(HEAD_DOTS, Math.round(m.width_mm * 8)) : 640;
}

function showPlaceholder(text, isError = false) {
  $("#preview").removeAttribute("src");
  $("#canvas").hidden = true;
  const ph = $("#placeholder");
  ph.hidden = false;
  ph.textContent = text;
  ph.classList.toggle("error", isError);
  $("#preview-meta").textContent = "";
  $("#paper").classList.remove("busy");
  sizePaper(mediaDots());
}

function showMeta(pages, mm) {
  const copies = Number($("#copies").value) || 1;
  const what = labelStock() ? `${pages} label${pages === 1 ? "" : "s"}` : `${Math.round(mm)} mm of paper`;
  $("#preview-meta").textContent = copies > 1 ? `${what} × ${copies} copies` : what;
}

function schedulePreview(delay = 400) {
  clearTimeout(state.timer);
  state.timer = setTimeout(updatePreview, delay);
}

async function updatePreview() {
  const tab = state.tab;
  if (tab === "image") return renderImage();
  if (tab === "history") return;
  if (!hasContent(tab)) return showPlaceholder("The preview appears here, at true print width.");
  if (state.previewCtl) state.previewCtl.abort();
  const ctl = state.previewCtl = new AbortController();
  $("#paper").classList.add("busy");
  try {
    const r = await api(`/api/print/${endpoint(tab)}/preview`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(params(tab)), signal: ctl.signal,
    });
    const pages = Number(r.headers.get("X-Pages") || 1), mm = Number(r.headers.get("X-Paper-Mm") || 0);
    const blob = await r.blob();
    if (ctl !== state.previewCtl || tab !== state.tab) return;
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = URL.createObjectURL(blob);
    const img = $("#preview");
    img.onload = () => { sizePaper(img.naturalWidth); showMeta(pages, mm); };
    img.src = state.previewUrl;
    $("#placeholder").hidden = true;
    $("#canvas").hidden = true;
    $("#paper").classList.remove("busy");
  } catch (e) {
    if (e.name !== "AbortError" && tab === state.tab) showPlaceholder(e.message, true);
  }
}

// ------------------------------------------------------------------------------ image tab

function loadImageFile(file) {
  if (!file || !file.type.startsWith("image/")) return toast("That isn't an image", true);
  const url = URL.createObjectURL(file);
  const img = new Image();
  img.onload = () => {
    state.image = img;
    state.rotate = 0;
    $(".drop-text").innerHTML = `${escapeHtml(file.name)}<br><small>tap to choose another</small>`;
    buildView();
  };
  img.onerror = () => toast("Couldn't read that image (HEIC? export it as JPEG)", true);
  img.src = url;
}

// Print size for the loaded media: full printable width, or narrower to fit one label.
function imageOptions() {
  const p = panel("image"), m = mediaSpec();
  const opts = {
    algo: p.algo.value, brightness: Number(p.brightness.value), contrast: Number(p.contrast.value),
    strip: p.strip.checked, width: mediaDots() - 2 * SIDE,
  };
  if (labelStock() && p.fit.checked) opts.maxHeight = Math.round(m.label_mm * 8) - 2 * LABEL_INSET;
  return opts;
}

function buildView() {
  state.view = Dither.makeView(state.image, state.rotate);
  state.crop = { ...FULL };
  const src = $("#crop-src");
  const k = Math.min(1, 900 / Math.max(state.view.width, state.view.height));
  src.width = Math.round(state.view.width * k);
  src.height = Math.round(state.view.height * k);
  src.getContext("2d").drawImage(state.view, 0, 0, src.width, src.height);
  $("#cropper").hidden = $("#crop-tools").hidden = false;
  drawCropBox();
  renderImage();
}

function drawCropBox() {
  const b = $("#crop-box").style, c = state.crop;
  b.left = c.x * 100 + "%";
  b.top = c.y * 100 + "%";
  b.width = c.w * 100 + "%";
  b.height = c.h * 100 + "%";
}

// drag a corner to resize, inside the frame to move it (pointer events: mouse and touch)
function initCropper() {
  const box = $("#crop-box"), area = $("#cropper");
  const MIN = 0.05;
  let drag = null, frame = 0;
  box.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const r = area.getBoundingClientRect();
    drag = { mode: e.target.dataset.h || "move", x: e.clientX, y: e.clientY, w: r.width, h: r.height, c: { ...state.crop } };
    box.setPointerCapture(e.pointerId);
  });
  box.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = (e.clientX - drag.x) / drag.w, dy = (e.clientY - drag.y) / drag.h;
    const c0 = drag.c;
    let { x, y, w, h } = c0;
    const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
    if (drag.mode === "move") {
      x = clamp(c0.x + dx, 0, 1 - c0.w);
      y = clamp(c0.y + dy, 0, 1 - c0.h);
    } else {
      let x0 = c0.x, y0 = c0.y, x1 = c0.x + c0.w, y1 = c0.y + c0.h;
      if (drag.mode.includes("w")) x0 = clamp(x0 + dx, 0, x1 - MIN);
      if (drag.mode.includes("e")) x1 = clamp(x1 + dx, x0 + MIN, 1);
      if (drag.mode.includes("n")) y0 = clamp(y0 + dy, 0, y1 - MIN);
      if (drag.mode.includes("s")) y1 = clamp(y1 + dy, y0 + MIN, 1);
      x = x0; y = y0; w = x1 - x0; h = y1 - y0;
    }
    state.crop = { x, y, w, h };
    drawCropBox();
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; renderImage(); });
  });
  const end = () => { drag = null; };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
}

// Dithered in the browser at print size, then shown on a paper-width canvas (with the side
// margins), so the preview matches the server's layout.
function renderImage() {
  if (state.tab !== "image") return;
  if (!state.view) return showPlaceholder("Choose an image: it is dithered here, in the browser.");
  const ink = Dither.render(state.view, state.crop, imageOptions());
  const paperDots = mediaDots();
  const c = $("#canvas");
  c.width = paperDots;
  c.height = ink.height;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, c.width, c.height);
  ctx.drawImage(ink, Math.floor((paperDots - ink.width) / 2), 0);
  c.hidden = false;
  $("#preview").removeAttribute("src");
  $("#placeholder").hidden = true;
  $("#paper").classList.remove("busy");
  sizePaper(paperDots);
  const m = mediaSpec();
  showMeta(labelStock() ? Math.ceil(ink.height / (m.label_mm * 8 - 2 * LABEL_INSET)) : 1, ink.height / 8 + 18);
}

// ------------------------------------------------------------------------------ printing

async function print() {
  const tab = state.tab;
  if (!hasContent(tab)) return toast(tab === "image" ? "Choose an image first" : "Nothing to print yet", true);
  const btn = $("#print");
  btn.disabled = true;
  try {
    let r;
    if (tab === "image") {
      const blob = await Dither.toBlob(Dither.render(state.view, state.crop, imageOptions()));
      const fd = new FormData();
      fd.append("file", blob, "image.png");
      fd.append("dither", "threshold");
      fd.append("fit", String(panel("image").fit.checked));
      fd.append("copies", Number($("#copies").value) || 1);
      fd.append("media", $("#media").value);
      r = await api("/api/print/image", { method: "POST", body: fd });
    } else {
      r = await api(`/api/print/${endpoint(tab)}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(params(tab)),
      });
    }
    const job = await r.json();
    toast(job.position > 0 ? `Queued, ${job.position} ahead` : "Printing…");
    followJob(job.id);
  } catch (e) {
    toast(e.message, true, 4000);
  } finally {
    btn.disabled = false;
  }
}

async function followJob(id) {
  const until = Date.now() + 5 * 60 * 1000;
  while (Date.now() < until) {
    await new Promise((res) => setTimeout(res, 1000));
    let job;
    try { job = await (await api(`/api/jobs/${id}`)).json(); } catch { continue; }
    if (job.state === "done") return toast("Printed ✓");
    if (job.state === "failed") return toast("Failed: " + (job.error || "unknown error"), true, 5000);
    if (job.state === "cancelled") return toast("Cancelled");
  }
}

// ------------------------------------------------------------------------------ status + media

async function refreshStatus() {
  const el = $("#status");
  try {
    const s = await (await api("/api/status")).json();
    let cls = "ok", text = s.summary;
    if (!s.online) cls = "bad";
    else if (s.queue > 0 || s.printing) cls = "warn";
    if (s.printing) text = "Printing: " + s.printing.title;
    else if (s.queue) text += ` · ${s.queue} queued`;
    el.className = "status " + cls;
    $(".status-text", el).textContent = text.charAt(0).toUpperCase() + text.slice(1);
    el.title = `${s.model || "XP-420B"} · ${s.media_name} loaded · xpd ${s.version}`;
    if (s.media !== state.loaded && state.media[s.media]) {  // someone else changed the loaded paper
      state.loaded = $("#media").value = s.media;
      mediaChanged();
    }
  } catch {
    el.className = "status bad";
    $(".status-text", el).textContent = "Server unreachable";
  }
}

async function loadMedia() {
  const sel = $("#media");
  try {
    const m = await (await api("/api/media")).json();
    state.media = m.available;
    sel.innerHTML = Object.entries(m.available).map(([k, v]) => `<option value="${k}">${escapeHtml(v.name)}</option>`).join("");
    state.loaded = sel.value = m.media;
  } catch (e) {
    toast(e.message, true);
  }
}

function mediaChanged() {
  syncControls();
  if (state.tab === "image") renderImage();
  else if (state.tab !== "history") schedulePreview(0);
}

async function changeMedia() {
  const name = $("#media").value;
  try {
    await api("/api/media", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ media: name }) });
    state.loaded = name;
    toast(`Paper: ${state.media[name].name}`);
  } catch (e) {
    toast(e.message, true);
  }
  mediaChanged();
}

// ------------------------------------------------------------------------------ history

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function ago(t) {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(t * 1000).toLocaleDateString();
}

const TYPE_NAMES = { markdown: "Note", todo: "To-do", label: "Label", image: "Image", qr: "QR", barcode: "Barcode" };
const TYPE_TAB = { markdown: "note", todo: "todo", label: "label", qr: "code", barcode: "code" };

async function loadJobs() {
  if (state.tab !== "history") return;
  let jobs;
  try { jobs = await (await api("/api/jobs")).json(); } catch (e) { return toast(e.message, true); }
  const ul = $("#jobs");
  const open = new Set($$(".job-preview", ul).map((d) => d.dataset.id));
  ul.innerHTML = jobs.map((j) => {
    const active = ["queued", "printing"].includes(j.state);
    const media = state.media[j.media] ? ` · <span class="media">${escapeHtml(state.media[j.media].name)}</span>` : "";
    return `<li class="job" data-id="${j.id}">
      <div class="job-head"><span class="job-title">${escapeHtml(j.title || TYPE_NAMES[j.type] || j.type)}</span>
        <span class="badge ${j.state}">${j.state}</span></div>
      <div class="job-meta">${TYPE_NAMES[j.type] || j.type}${media} · ${ago(j.created)}${j.error ? " · " + escapeHtml(j.error) : ""}</div>
      <div class="job-actions">
        <button class="btn ghost" data-act="reprint" title="Reprint on the paper loaded now">Reprint</button>
        ${TYPE_TAB[j.type] ? '<button class="btn ghost" data-act="edit">Edit</button>' : ""}
        <button class="btn ghost" data-act="preview">Preview</button>
        ${active ? '<button class="btn ghost" data-act="cancel">Cancel</button>' : ""}
        <button class="btn ghost danger" data-act="delete">Delete</button>
      </div></li>`;
  }).join("");
  $("#jobs-empty").hidden = jobs.length > 0;
  for (const id of open) togglePreview(id, true);
}

function togglePreview(id, forceOpen = false) {
  const li = $(`.job[data-id="${id}"]`);
  if (!li) return;
  const existing = $(".job-preview", li);
  if (existing && !forceOpen) return existing.remove();
  if (existing) return;
  const d = document.createElement("div");
  d.className = "job-preview";
  d.dataset.id = id;
  d.innerHTML = `<img alt="" src="/api/jobs/${id}/preview">`;
  li.append(d);
}

// Load a past job back into its editor (text + options), to tweak and print again.
async function editJob(id) {
  const j = await (await api(`/api/jobs/${id}`)).json();
  const tab = TYPE_TAB[j.type];
  if (!tab) return;
  const v = { ...formValues(tab), ...j.params, [TEXT_FIELD[tab]]: j.source || "" };
  if (tab === "code") v.kind = j.type;
  for (const k of ["size", "height"]) if (v[k] === null) delete v[k];
  restoreForm(tab, v);
  updateOutputs(panel(tab));
  saveForm(tab);
  select(tab);
  syncControls();
}

async function jobAction(e) {
  const btn = e.target.closest("[data-act]");
  if (!btn) return;
  const id = btn.closest(".job").dataset.id;
  try {
    if (btn.dataset.act === "preview") return togglePreview(id);
    if (btn.dataset.act === "edit") return await editJob(id);
    if (btn.dataset.act === "reprint") {
      const media = encodeURIComponent($("#media").value);
      const job = await (await api(`/api/jobs/${id}/reprint?media=${media}`, { method: "POST" })).json();
      toast("Reprinting…");
      followJob(job.id);
    }
    if (btn.dataset.act === "cancel") {
      await api(`/api/jobs/${id}/cancel`, { method: "POST" });
      toast("Cancelling…");
    }
    if (btn.dataset.act === "delete") {
      await api(`/api/jobs/${id}`, { method: "DELETE" });
      btn.closest(".job").remove();
    }
    setTimeout(loadJobs, 300);
  } catch (err) {
    toast(err.message, true);
  }
}

async function clearHistory() {
  if (!confirm("Delete the whole print history? Jobs still printing are kept.")) return;
  try {
    const r = await (await api("/api/jobs", { method: "DELETE" })).json();
    toast(`Deleted ${r.deleted} job${r.deleted === 1 ? "" : "s"}`);
    loadJobs();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------------------ init

async function loadFonts() {
  const sel = panel("label").font;
  const names = { rubik: "Rubik", handjet: "Handjet (dot matrix)", oswald: "Oswald", caveat: "Caveat",
                  "jetbrains-mono": "JetBrains Mono", "yanone-kaffeesatz": "Yanone Kaffeesatz" };
  try {
    const fonts = await (await api("/api/fonts")).json();
    sel.innerHTML = fonts.map((f) => `<option value="${f}">${names[f] || f}</option>`).join("");
  } catch {
    sel.innerHTML = '<option value="rubik">Rubik</option>';
  }
  const saved = store.get("form:label", {}).font;
  if (saved && [...sel.options].some((o) => o.value === saved)) sel.value = saved;
}

function updateOutputs(p) {
  for (const out of $$(".out", p)) {
    const v = Number(p[out.dataset.for].value);
    out.textContent = out.dataset.for === "scale" ? (v >= 100 ? "100% (fills the width)" : `${v}%`)
      : (v > 0 ? `+${v}` : `${v}`);
  }
}

async function init() {
  await Promise.all([loadMedia(), loadFonts()]);
  for (const t of TABS) if (t !== "history") { DEFAULTS[t] = formValues(t); restoreForm(t); }
  $("#copies").value = store.get("copies", 1);
  for (const p of $$(".panel")) updateOutputs(p);
  syncControls();

  $(".tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) select(b.dataset.tab); });
  for (const p of $$("form.panel")) {
    const tab = p.dataset.panel;
    p.addEventListener("submit", (e) => e.preventDefault());
    p.addEventListener("input", (e) => {
      updateOutputs(p);
      saveForm(tab);
      if (tab === "code") syncControls();
      if (tab === "image") return renderImage();
      schedulePreview(e.target.tagName === "TEXTAREA" || e.target.type === "text" ? 400 : 0);
    });
  }
  $("#copies").addEventListener("change", (e) => {
    store.set("copies", e.target.value);
    if (state.tab === "image") renderImage(); else schedulePreview(0);
  });
  $("#media").addEventListener("change", changeMedia);

  // image tab
  const fileInput = $('[data-panel="image"] [name="file"]');
  fileInput.addEventListener("change", () => loadImageFile(fileInput.files[0]));
  const drop = $("#drop");
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); loadImageFile(e.dataTransfer.files[0]); });
  $("#rotate").addEventListener("click", () => { if (state.image) { state.rotate = (state.rotate + 90) % 360; buildView(); } });
  $("#crop-reset").addEventListener("click", () => { state.crop = { ...FULL }; drawCropBox(); renderImage(); });
  initCropper();

  for (const b of $$("[data-reset]")) b.addEventListener("click", () => resetTab(b.closest(".panel").dataset.panel));
  $("#clear-history").addEventListener("click", clearHistory);
  $("#print").addEventListener("click", print);
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); print(); }
  });
  $("#jobs").addEventListener("click", jobAction);
  $("#status").addEventListener("click", () => { refreshStatus(); if (state.tab === "history") loadJobs(); });

  select("note");
  refreshStatus();
  setInterval(() => {
    if (document.hidden) return;
    refreshStatus();
    if (state.tab === "history") loadJobs();
  }, 3000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshStatus(); });
}

init();
