// Color Light & Scene Manager (Ltek): the integration's page (sidebar → Color Lights & Scenes, or Settings → Devices &
// services → Color Light & Scene Manager → Configure). Scene copies: find the scenes HA can't read, Play & record
// them into scenes.yaml, compare each with its copy, and keep the results. Plain JS, no build step.
// Version: v2026.12.16.3

const DOMAIN = "color_light_manager";
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const VERDICT_KINDS = new Set(["record", "compare"]);
const time = (iso) => { try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }); } catch (_) { return ""; } };
const day = (iso) => { try { return new Date(iso).toLocaleDateString(); } catch (_) { return ""; } };

class ColorLightManagerPanel extends HTMLElement {
  constructor() {
    super();
    this._state = null;
    this._open = new Set();   // scenes whose light list is open
    this._msg = null;
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first && this._root) this._reload();
  }
  get hass() { return this._hass; }
  set narrow(v) { this._narrow = v; if (this._root) this._render(); }
  set panel(_) {}

  connectedCallback() {
    for (const prop of ["hass", "narrow", "panel"]) {
      if (Object.prototype.hasOwnProperty.call(this, prop)) { const v = this[prop]; delete this[prop]; this[prop] = v; }
    }
    if (!this._root) {
      this._root = this.attachShadow({ mode: "open" });
      this._root.innerHTML = `<style>${STYLE}</style><div id="main"></div>`;
      this._main = this._root.getElementById("main");
      this._root.addEventListener("click", (e) => this._onClick(e));
    }
    this._render();
    if (this._hass) this._reload();
    this._schedule();
  }

  disconnectedCallback() { clearTimeout(this._timer); this._timer = null; }

  _schedule() {
    clearTimeout(this._timer);
    const ms = this._state?.running ? 1000 : 8000;
    this._timer = setTimeout(async () => { if (!document.hidden) await this._reload(); this._schedule(); }, ms);
  }

  async _reload() {
    if (!this._hass) return;
    try {
      this._state = await this._hass.callWS({ type: `${DOMAIN}/state` });
    } catch (err) {
      this._state = { error: err?.message || String(err) };
    }
    this._render();
  }

  async _send(msg) {
    try {
      this._state = await this._hass.callWS({ type: `${DOMAIN}/${msg.type}`, ...msg.data });
      this._msg = null;
    } catch (err) {
      this._msg = { err: true, text: err?.message || String(err) };
    }
    this._render();
    this._schedule();
  }

  _onClick(e) {
    const b = e.target.closest("[data-act]");
    if (!b || b.disabled) return;
    const { act, scene, entry, v } = b.dataset;
    if (act === "menu") { this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })); return; }
    if (act === "lights") { this._open.has(scene) ? this._open.delete(scene) : this._open.add(scene); this._render(); return; }
    if (act === "msg-close") { this._msg = null; this._render(); return; }
    if (act === "run") { this._send({ type: "run", data: { action: v, ...(scene ? { scene } : {}) } }); return; }
    if (act === "verdict") {
      const cur = (this._state?.results || []).find((r) => r.id === entry)?.verdict;
      this._send({ type: "verdict", data: { entry, verdict: cur === v ? null : v } });
      return;
    }
    if (act === "clear") { if (confirm("Clear every result?")) this._send({ type: "clear", data: {} }); return; }
    if (act === "copy") { this._copyReport(); return; }
  }

  _report() {
    const st = this._state || {};
    const lines = [`Color Light & Scene Manager v${st.version} — scene copies`, ""];
    let lastDay = "";
    for (const r of st.results || []) {
      const d = day(r.at);
      if (d !== lastDay) { lines.push(`— ${d}`); lastDay = d; }
      const verdict = r.verdict === "pass" ? "  ✓ Pass" : r.verdict === "fail" ? "  ✗ Fail" : "";
      lines.push(`${time(r.at)} ${r.ok ? "" : "✗ "}${r.title}${verdict}`);
      for (const dl of r.details || []) lines.push(`    ${dl}`);
    }
    return lines.join("\n");
  }

  async _copyReport() {
    const text = this._report();
    try {
      await navigator.clipboard.writeText(text);
      this._msg = { text: "The report is on the clipboard. Paste it into the chat." };
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      this._root.appendChild(ta); ta.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (_) {}
      ta.remove();
      this._msg = ok ? { text: "The report is on the clipboard. Paste it into the chat." }
        : { err: true, text: "The browser didn't allow copying. Select the results and copy them by hand." };
    }
    this._render();
  }

  _render() {
    if (!this._main) return;
    const st = this._state;
    const busy = !!(st?.running || st?.busy);
    let body;
    if (!st) body = `<div class="muted pad">Loading…</div>`;
    else if (st.error) body = `<div class="hc"><div class="pad">${esc(st.error)}</div></div>`;
    else body = this._renderRunning(st) + this._renderScenes(st, busy) + this._renderResults(st);
    const msg = this._msg ? `<div class="msg ${this._msg.err ? "err" : ""}"><span>${esc(this._msg.text)}</span>
      <button class="icon" data-act="msg-close" title="Close">✕</button></div>` : "";
    this._main.innerHTML = `
      <div class="top">
        <div class="lead">${this._narrow ? `<button class="icon" data-act="menu" title="Menu"><svg viewBox="0 0 24 24" width="24" height="24"><path fill="currentColor" d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg></button>` : ""}
          <div class="title">Color Lights &amp; Scenes</div></div>
        <div class="tabs"><button class="tab on">Scene copies</button></div>
        <div></div>
      </div>
      ${msg}
      <div class="body">${body}
        <div class="foot"><a href="https://github.com/Ltek/color-light-scene-manager" target="_blank" rel="noopener">⭐ Star on GitHub</a>
          <a href="https://github.com/Ltek/color-light-scene-manager/issues" target="_blank" rel="noopener">🐛 Report an issue</a>
          ${st?.version ? `<span class="ver">v${esc(st.version)}</span>` : ""}</div>
      </div>`;
  }

  _renderRunning(st) {
    if (!st.running) return "";
    return `<div class="running"><span class="spin"></span><div><b>${esc(st.running)}</b>${st.step ? `<div class="muted">${esc(st.step)}</div>` : ""}</div>
      <button class="btn small" data-act="run" data-v="cancel">Stop</button></div>`;
  }

  _renderScenes(st, busy) {
    const scenes = st.scenes || [];
    const anyCopy = scenes.some((s) => s.copy_entity_id);
    const dis = busy ? "disabled" : "";
    const rows = scenes.map((s) => {
      const open = this._open.has(s.source_scene);
      const copy = s.copy_entity_id
        ? `<code>${esc(s.copy_entity_id)}</code>${s.recorded_at ? `<div class="muted">${s.recorded_lights} lights, ${esc(day(s.recorded_at))} ${esc(time(s.recorded_at))}</div>` : ""}`
        : `<span class="muted">No copy yet</span>`;
      return `<div class="srow scene">
        <div class="sinfo"><div class="stitle">${esc(s.name)}</div><div class="sdesc"><code>${esc(s.source_scene)}</code></div>
          <button class="link" data-act="lights" data-scene="${esc(s.source_scene)}">${s.lights.length} lights ${open ? "▴" : "▾"}</button>
          ${open ? `<div class="sdesc lights">${s.lights.map((l) => `<code>${esc(l)}</code>`).join(" ")}</div>` : ""}
          ${s.skipped?.length ? `<div class="sdesc warntxt">Didn't report last time: ${s.skipped.map(esc).join(", ")}</div>` : ""}</div>
        <div class="copy">${copy}</div>
        <div class="acts">
          <button class="btn small" data-act="run" data-v="record" data-scene="${esc(s.source_scene)}" ${dis}>${s.copy_entity_id ? "Record again" : "Play &amp; record"}</button>
          <button class="btn small" data-act="run" data-v="compare" data-scene="${esc(s.source_scene)}" ${dis || (s.copy_entity_id ? "" : "disabled")}
            title="${s.copy_entity_id ? "Play the Z2M scene, then the HA copy" : "Play & record it first"}">Compare</button>
        </div></div>`;
    }).join("");
    return `<div class="hc">
      <div class="fold-title">Scenes to copy</div>
      <div class="fold-intro muted">Scenes your Color Light Manager cards use that Home Assistant can't read (a Zigbee2MQTT
        scene is stored in the bulbs). <b>Play &amp; record</b> plays one and saves what the lights do to
        <code>${esc(st.scenes_file)}</code> as "… (HA)". <b>Compare</b> plays the scene, then its copy, and logs how far apart
        the lights started. Every play turns the scene's lights off first.</div>
      <div class="bar">
        <button class="btn" data-act="run" data-v="check" ${dis}>Check</button>
        <button class="btn accent" data-act="run" data-v="record_all" ${dis || (scenes.length ? "" : "disabled")}>Play &amp; record all</button>
        <button class="btn" data-act="run" data-v="rounds" ${dis || (anyCopy ? "" : "disabled")} title="All scenes both ways, 3 times (2–3 minutes)">Compare all, 3 rounds</button>
      </div>
      <div class="rowsbox">${rows || `<div class="pad muted">No scenes to copy. Every scene your cards use is readable, or no card uses one.</div>`}</div>
    </div>`;
  }

  _renderResults(st) {
    const res = [...(st.results || [])].reverse();
    const rows = res.map((r) => {
      const verdict = VERDICT_KINDS.has(r.kind) && r.ok ? `<div class="verdict">
        <button class="btn small pass ${r.verdict === "pass" ? "on" : ""}" data-act="verdict" data-entry="${r.id}" data-v="pass" title="${r.kind === "compare" ? "The HA copy started as together as the Z2M scene" : "The scene looked as usual"}">✓ Pass</button>
        <button class="btn small fail ${r.verdict === "fail" ? "on" : ""}" data-act="verdict" data-entry="${r.id}" data-v="fail">✗ Fail</button></div>` : "";
      return `<div class="res ${r.ok ? "" : "bad"} ${r.kind}">
        <div class="when">${esc(time(r.at))}<div class="muted">${esc(day(r.at))}</div></div>
        <div class="what"><div>${esc(r.title)}</div>
          ${(r.details || []).map((d) => `<div class="det">${esc(d)}</div>`).join("")}</div>
        ${verdict}</div>`;
    }).join("");
    return `<div class="hc">
      <div class="fold-title">Results <span class="grow"></span>
        <button class="btn small" data-act="copy" ${res.length ? "" : "disabled"}>Copy report</button>
        <button class="btn small" data-act="clear" ${res.length ? "" : "disabled"}>Clear</button></div>
      <div class="fold-intro muted">Newest first. For Play &amp; record, <b>Pass</b> = the scene looked as usual; for Compare,
        <b>Pass</b> = the HA copy started as together as the Z2M scene. Times are when HA heard from each light.</div>
      ${rows || `<div class="pad muted">Nothing yet. Start with Check.</div>`}
    </div>`;
  }
}

const STYLE = `
  :host { display: block; min-height: 100vh; background: var(--primary-background-color); color: var(--primary-text-color);
    font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); font-size: 14px; }
  .top { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 16px; padding: 0 16px; min-height: 56px;
    background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff);
    position: sticky; top: 0; z-index: 5; box-sizing: border-box; }
  .lead { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .title { font-size: 20px; white-space: nowrap; }
  .tabs { display: flex; gap: 4px; justify-self: center; }
  .tab { background: none; border: 0; color: inherit; padding: 8px 12px; font: inherit; font-size: 14px; border-bottom: 2px solid currentColor; }
  @media (max-width: 700px) { .top { grid-template-columns: 1fr; padding: 8px 16px 0; } .tabs { justify-self: start; } }
  .icon { background: none; border: 0; color: inherit; cursor: pointer; padding: 4px 8px; font: inherit; }
  .icon svg { display: block; }
  .body { max-width: 1000px; margin: 0 auto; padding: 16px 16px 90px; }
  .muted { color: var(--secondary-text-color); font-size: 13px; }
  .pad { padding: 16px; }
  a { color: var(--primary-color); }
  code { font-family: var(--code-font-family, monospace); font-size: 12px; background: var(--secondary-background-color); border-radius: 4px; padding: 1px 4px; }
  .msg { display: flex; align-items: center; gap: 10px; background: var(--card-background-color); border: 1px solid var(--divider-color);
    border-left: 4px solid var(--success-color, #4caf50); padding: 10px 12px; margin: 12px auto 0; max-width: 968px; border-radius: 6px; }
  .msg.err { border-left-color: var(--error-color, #f44336); }
  .msg .icon { margin-left: auto; }
  .warntxt { color: var(--warning-color, #ff9800) !important; }
  .hc { background: var(--ha-card-background, var(--card-background-color)); border-radius: var(--ha-card-border-radius, 12px);
    box-shadow: var(--ha-card-box-shadow, none); border: var(--ha-card-border-width, 1px) solid var(--ha-card-border-color, var(--divider-color));
    margin: 0 0 16px; padding: 8px 0 4px; }
  .fold-title { font-size: var(--ha-card-header-font-size, 24px); font-weight: 400; margin: 12px 16px 8px; display: flex; align-items: center; gap: 8px; }
  .fold-title .grow { flex: 1; }
  .fold-intro { font-size: 14px; line-height: 1.5; margin: 0 16px 12px; }
  .bar { display: flex; gap: 8px; flex-wrap: wrap; padding: 0 16px 12px; }
  .srow { display: grid; grid-template-columns: minmax(0, 1fr) minmax(160px, 30%) auto; gap: 6px 16px; align-items: center;
    padding: 12px 16px; border-top: 1px solid var(--divider-color); }
  .stitle { font-size: 15px; }
  .sdesc { font-size: 13px; color: var(--secondary-text-color); margin-top: 2px; line-height: 1.4; }
  .sdesc code, .copy code { overflow-wrap: anywhere; }
  .lights code { display: inline-block; margin: 2px 2px 0 0; }
  .acts { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
  @media (max-width: 700px) { .srow { grid-template-columns: 1fr; } .acts { justify-content: flex-start; } }
  .link { background: none; border: 0; padding: 0; margin-top: 4px; color: var(--primary-color); font: inherit; font-size: 13px; cursor: pointer; }
  .btn { background: none; color: var(--primary-text-color); border: 1px solid var(--divider-color); border-radius: 6px; padding: 6px 12px;
    font: inherit; font-size: 14px; cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; gap: 6px; }
  .btn:hover { border-color: var(--primary-color); background: color-mix(in srgb, var(--primary-color) 8%, transparent); }
  .btn.accent { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .btn.small { padding: 4px 10px; font-size: 13px; }
  .btn[disabled] { opacity: .4; cursor: default; pointer-events: none; }
  .btn.pass.on { background: var(--success-color, #43a047); border-color: var(--success-color, #43a047); color: #fff; }
  .btn.fail.on { background: var(--error-color, #db4437); border-color: var(--error-color, #db4437); color: #fff; }
  .running { display: flex; align-items: center; gap: 12px; padding: 12px 16px; margin: 0 0 16px; border-radius: 12px;
    background: color-mix(in srgb, var(--primary-color) 12%, var(--card-background-color)); border: 1px solid var(--primary-color); }
  .running .btn { margin-left: auto; }
  .spin { width: 18px; height: 18px; border-radius: 50%; border: 2px solid var(--primary-color); border-top-color: transparent;
    animation: spin 0.9s linear infinite; flex: none; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .res { display: grid; grid-template-columns: 76px minmax(0, 1fr) auto; gap: 12px; padding: 10px 16px; border-top: 1px solid var(--divider-color); align-items: start; }
  .res.bad .what > div:first-child { color: var(--error-color, #f44336); }
  .res.summary .what > div:first-child { font-weight: 600; }
  .when { font-size: 13px; font-variant-numeric: tabular-nums; }
  .what { line-height: 1.4; min-width: 0; overflow-wrap: break-word; }
  .det { font-size: 12.5px; color: var(--secondary-text-color); }
  .verdict { display: flex; flex-direction: column; gap: 4px; }
  @media (max-width: 700px) { .res { grid-template-columns: 1fr; } .verdict { flex-direction: row; } }
  .foot { display: flex; gap: 16px; align-items: center; justify-content: center; margin-top: 24px; font-size: 13px; }
  .foot a { text-decoration: none; }
  .ver { color: var(--secondary-text-color); }
`;

if (!customElements.get("color-light-manager-panel")) customElements.define("color-light-manager-panel", ColorLightManagerPanel);
