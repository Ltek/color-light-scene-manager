// Color Light & Scene Manager (Ltek): the integration's page (sidebar → Color Lights & Scenes, or Settings → Devices &
// services → Color Light & Scene Manager → Configure). Migration: find the scenes HA can't read, Play & record
// them into scenes.yaml, compare each with its copy, and keep the results. Scene Groups: a set of lights and the
// scenes that replace each other on them; the page edits them and shows which scene each is in, and why. Plain JS,
// no build step.
// Version: v2026.12.16.11

const DOMAIN = "color_light_manager";
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TABS = [["groups", "Scene Groups"], ["migration", "Migration"]];
const STATUS = { off: "Off", none: "No scene", scene: "In a scene", applying: "Starting…" };
const POLICY = { tolerant: "Past the tolerances (default)", strict: "Any change", sticky: "Only when a light turns on or off" };
const OFF_SHARED = { if_unused: "Leave them on while another group is in a scene (default)", always: "Turn them off anyway", never: "Never turn them off" };
const clone = (v) => JSON.parse(JSON.stringify(v ?? null));
/** An action icon (design guide §2): neutral idle, brighter on hover, red on hover for delete. */
const ICON_BTN = (act, icon, title, group = "", cls = "", extra = "") =>
  `<button class="iconbtn ${cls}" data-act="${act}" ${group ? `data-group="${esc(group)}"` : ""} title="${esc(title)}" aria-label="${esc(title)}" ${extra}><ha-icon icon="${icon}"></ha-icon></button>`;
const GROUP_KEYS = ["id", "name", "area_id", "members", "scenes", "off_scene", "off_shared", "policy", "tolerances", "grace", "transition", "priority"];
const EXPORT_TYPE = "color_light_manager.scene_groups";
const groupConfig = (g) => Object.fromEntries(GROUP_KEYS.filter((k) => g[k] !== undefined && g[k] !== null).map((k) => [k, clone(g[k])]));
const blankGroup = () => ({ name: "", area_id: null, members: [], scenes: [], off_scene: null, off_shared: "if_unused", policy: "tolerant", tolerances: { brightness_pct: 3, xy: 0.02, kelvin: 150 }, grace: 2, transition: null });
const VERDICT_KINDS = new Set(["record", "compare"]);
const time = (iso) => { try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }); } catch (_) { return ""; } };
const day = (iso) => { try { return new Date(iso).toLocaleDateString(); } catch (_) { return ""; } };

class ColorLightManagerPanel extends HTMLElement {
  constructor() {
    super();
    this._state = null;
    this._open = new Set();   // scenes whose light list is open
    this._msg = null;
    this._why = new Set();    // groups whose "why" list is open
    this._draft = null;       // the Scene Group being edited
    const tab = new URLSearchParams(location.search).get("tab");
    this._tab = TABS.some(([k]) => k === tab) ? tab : "groups";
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
      this._root.addEventListener("input", (e) => this._onInput(e));
      this._root.addEventListener("change", (e) => this._onChange(e));
    }
    this._render();
    if (this._hass) this._reload();
    this._schedule();
  }

  disconnectedCallback() { clearTimeout(this._timer); this._timer = null; }

  _schedule() {
    clearTimeout(this._timer);
    const ms = this._state?.running ? 1000 : this._tab === "groups" ? 2000 : 8000;
    this._timer = setTimeout(async () => { if (!document.hidden) await this._reload(); this._schedule(); }, ms);
  }

  async _reload() {
    if (!this._hass) return;
    try {
      this._state = await this._hass.callWS({ type: `${DOMAIN}/state` });
    } catch (err) {
      this._state = { error: err?.message || String(err) };
    }
    if (!this._draft) this._render();  // don't redraw (and lose the cursor) while a group is being edited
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
    if (act === "remove-copies") {
      if (confirm("Take the HA copies this integration wrote out of scenes.yaml? The learned values are kept, and a backup of scenes.yaml is beside it.")) this._send({ type: "copies/remove", data: {} });
      return;
    }
    if (act === "tab") { this._tab = v; this._render(); this._schedule(); return; }
    // Scene Groups
    const gid = b.dataset.group;
    if (act === "g-new") { this._draft = blankGroup(); this._draftBase = null; this._render(); return; }
    if (act === "g-edit") { const g = (this._state.groups || []).find((x) => x.id === gid); this._draft = groupConfig(g); this._draftBase = JSON.stringify(this._draft); this._render(); return; }
    if (act === "g-export") { const g = (this._state.groups || []).find((x) => x.id === gid); this._exportGroups([g], `Scene Group "${g.name}"`); return; }
    if (act === "g-export-all") { this._exportGroups(this._state.groups || [], "every Scene Group"); return; }
    if (act === "g-import") { this._importGroups(); return; }
    if (act === "g-delete") { if (confirm(`Delete the Scene Group "${b.dataset.name}"? Its select entity goes too; the scenes and lights are kept.`)) this._send({ type: "groups/delete", data: { group: gid } }); return; }
    if (act === "g-apply") { this._send({ type: "groups/act", data: { group: gid, action: "apply", scene: scene } }); return; }
    if (act === "g-off") { this._send({ type: "groups/act", data: { group: gid, action: "off" } }); return; }
    if (act === "g-why") { this._why.has(gid) ? this._why.delete(gid) : this._why.add(gid); this._render(); return; }
    const d = this._draft;
    if (!d) return;
    const i = Number(b.dataset.i);
    if (act === "d-cancel") { if (this._dirty() && this._draftBase !== null && !confirm("Discard your changes to this Scene Group?")) return; this._draft = null; this._render(); return; }
    if (act === "d-save") { this._saveDraft(); return; }
    if (act === "d-rm-member") { d.members.splice(i, 1); this._render(); return; }
    if (act === "d-rm-scene") { d.scenes.splice(i, 1); this._render(); return; }
    if (act === "d-up" && i > 0) { [d.scenes[i - 1], d.scenes[i]] = [d.scenes[i], d.scenes[i - 1]]; this._render(); return; }
    if (act === "d-down" && i < d.scenes.length - 1) { [d.scenes[i + 1], d.scenes[i]] = [d.scenes[i], d.scenes[i + 1]]; this._render(); return; }
  }

  _entities(domain) {
    const st = this._hass?.states || {};
    return Object.keys(st).filter((e) => e.startsWith(domain + ".")).sort((a, b) => this._fn(a).localeCompare(this._fn(b)));
  }
  _fn(e) { return this._hass?.states?.[e]?.attributes?.friendly_name || e; }
  _pick(value, domain) {
    // An entity id, or a friendly name from the list
    const v = String(value || "").trim();
    if (!v) return null;
    const ids = this._entities(domain);
    if (ids.includes(v)) return v;
    const m = v.match(/\(([a-z_]+\.[^)]+)\)$/);
    if (m && ids.includes(m[1])) return m[1];
    return ids.find((e) => this._fn(e).toLowerCase() === v.toLowerCase()) || null;
  }

  _onInput(e) {
    const f = e.target.dataset?.f;
    if (!f || !this._draft) return;
    const d = this._draft, t = e.target;
    const num = (x) => (x === "" ? null : Number(x));
    if (f === "name") d.name = t.value;
    else if (f === "grace") d.grace = num(t.value) ?? 2;
    else if (f === "transition") d.transition = num(t.value);
    else if (f.startsWith("tol.")) d.tolerances[f.slice(4)] = num(t.value);
    else if (f.startsWith("sname.")) d.scenes[Number(f.slice(6))].name = t.value;
    this._syncSave();
  }

  /** The editor has changes to save (a new group always does). */
  _dirty() { return !this._draftBase || JSON.stringify(this._draft) !== this._draftBase; }
  _saveBtn() {
    const dirty = this._dirty();
    return `<button class="btn save ${dirty ? "accent" : "saved"}" data-act="d-save" ${dirty ? "" : "disabled"}><ha-icon icon="${dirty ? "mdi:content-save" : "mdi:check"}"></ha-icon>${dirty ? "Save" : "Saved"}</button>`;
  }
  /** Typing doesn't redraw the editor (the cursor would jump), so the Save button is swapped on its own. */
  _syncSave() { const b = this._root?.querySelector('[data-act="d-save"]'); if (b) b.outerHTML = this._saveBtn(); }

  // ---- Import / Export (design guide §2: a native dialog with a visible textarea; the clipboard can be blocked)
  _dialog(title, text, { importing = false, note = "" } = {}) {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog");
      dlg.className = "jdlg";
      dlg.innerHTML = `<div class="jhead"><b>${esc(title)}</b><button class="iconbtn" data-x title="Close" aria-label="Close">✕</button></div>
        ${note ? `<div class="muted jnote">${esc(note)}</div>` : ""}
        <textarea spellcheck="false" ${importing ? 'placeholder="Paste the exported Scene Groups here"' : "readonly"}>${esc(text)}</textarea>
        <div class="jbar"><span class="muted jmsg"></span><span class="grow"></span>
          ${importing ? `<button class="btn" data-paste>Paste from clipboard</button><button class="btn accent" data-ok>Import</button>` : `<button class="btn accent" data-copy>Copy to clipboard</button>`}</div>`;
      this._root.appendChild(dlg);
      const ta = dlg.querySelector("textarea"), msg = dlg.querySelector(".jmsg");
      const done = (v) => { dlg.close(); dlg.remove(); resolve(v); };
      dlg.addEventListener("cancel", (e) => { e.preventDefault(); done(null); });
      dlg.addEventListener("click", async (e) => {
        if (e.target === dlg || e.target.closest("[data-x]")) return done(null);
        if (e.target.closest("[data-ok]")) return done(ta.value);
        if (e.target.closest("[data-copy]")) {
          ta.focus(); ta.select();
          let ok = false;
          try { ok = document.execCommand("copy"); } catch (_) {}
          if (!ok) { try { await navigator.clipboard.writeText(ta.value); ok = true; } catch (_) {} }
          msg.textContent = ok ? "Copied ✓" : "Press Ctrl/Cmd+C to copy";
        }
        if (e.target.closest("[data-paste]")) {
          try { ta.value = await navigator.clipboard.readText(); } catch (_) { msg.textContent = "Paste with Ctrl/Cmd+V"; ta.focus(); }
        }
      });
      dlg.showModal();
      if (!importing) { ta.focus(); ta.select(); } else ta.focus();
    });
  }

  _exportGroups(groups, what) {
    const text = JSON.stringify({ type: EXPORT_TYPE, version: 1, exported: new Date().toISOString().slice(0, 10), groups: groups.map(groupConfig) }, null, 2);
    this._dialog(`Export ${what}`, text, { note: "Copy this and use Import on another Home Assistant (or later on this one). Scenes and lights are referenced by entity id." });
  }

  async _importGroups() {
    const text = await this._dialog("Import Scene Groups", "", { importing: true, note: "Paste one group or several, as exported." });
    if (text == null || !text.trim()) return;
    let groups;
    try {
      const data = JSON.parse(text);
      groups = Array.isArray(data) ? data : data.type === EXPORT_TYPE ? data.groups : data.name ? [data] : null;
      if (!Array.isArray(groups) || !groups.length) throw new Error("no Scene Groups in it");
    } catch (err) { this._msg = { err: true, text: `Not imported: ${err.message || err}` }; this._render(); return; }
    const have = new Set((this._state.groups || []).map((g) => g.id));
    const clash = groups.filter((g) => g.id && have.has(g.id));
    let replace = false;
    if (clash.length) replace = confirm(`${clash.map((g) => g.name || g.id).join(", ")} already ${clash.length === 1 ? "exists" : "exist"}.\n\nOK: replace ${clash.length === 1 ? "it" : "them"}. Cancel: keep yours and import only the others.`);
    try {
      const res = await this._hass.callWS({ type: `${DOMAIN}/groups/import`, groups, replace });
      this._state = res;
      const r = res.imported;
      this._msg = { text: `Imported: ${r.added.length} added, ${r.replaced.length} replaced${r.skipped.length ? `, ${r.skipped.length} kept as they were` : ""}.`
        + (r.missing.length ? ` Not found here: ${r.missing.join(", ")}.` : "") };
    } catch (err) { this._msg = { err: true, text: `Not imported: ${err.message || err}` }; }
    this._render();
  }

  _onChange(e) {
    this._onChangeNow(e);
    this._syncSave();
  }

  _onChangeNow(e) {
    const t = e.target, f = t.dataset?.f;
    if (!this._draft || !f) return;
    const d = this._draft;
    if (f === "area_id") d.area_id = t.value || null;
    else if (f === "policy") d.policy = t.value;
    else if (f === "off_shared") d.off_shared = t.value;
    else if (f === "off_scene") { if (!t.value.trim()) { d.off_scene = null; return; } const id = this._pick(t.value, "scene"); if (id) { d.off_scene = id; this._render(); } }
    else if (f === "add-member" || f === "add-scene") {
      // Only a whole entity (picked from the list, or typed) is added; half-typed text is left in the field.
      const id = this._pick(t.value, f === "add-member" ? "light" : "scene");
      if (!id) return;
      if (f === "add-member") { if (!d.members.includes(id)) d.members.push(id); }
      else if (!d.scenes.some((s) => s.scene === id)) d.scenes.push({ scene: id, name: "" });
      this._render();
    }
  }

  async _saveDraft() {
    try {
      const st = await this._hass.callWS({ type: `${DOMAIN}/groups/save`, group: this._draft });
      this._state = st;
      const saved = (st.groups || []).find((g) => g.id === st.saved);
      this._draft = saved ? groupConfig(saved) : null;   // stay in the editor: Save turns into a green "Saved"
      this._draftBase = this._draft ? JSON.stringify(this._draft) : null;
      this._msg = null;
    } catch (err) {
      this._msg = { err: true, text: err?.message || String(err) };
    }
    this._render();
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
    else if (this._tab === "groups") body = this._draft ? this._renderEditor(st) : this._renderGroups(st);
    else body = this._renderRunning(st) + this._renderScenes(st, busy) + this._renderResults(st);
    const msg = this._msg ? `<div class="msg ${this._msg.err ? "err" : ""}"><span>${esc(this._msg.text)}</span>
      <button class="icon" data-act="msg-close" title="Close">✕</button></div>` : "";
    this._main.innerHTML = `
      <div class="top">
        <div class="lead">${this._narrow ? `<button class="icon" data-act="menu" title="Menu"><svg viewBox="0 0 24 24" width="24" height="24"><path fill="currentColor" d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg></button>` : ""}
          <div class="title">Color Lights &amp; Scenes</div></div>
        <div class="tabs">${TABS.map(([k, l]) => `<button class="tab ${this._tab === k ? "on" : ""}" data-act="tab" data-v="${k}">${l}</button>`).join("")}</div>
        <div></div>
      </div>
      ${msg}
      <div class="body">${body}
        <div class="foot"><a href="https://github.com/Ltek/color-light-scene-manager" target="_blank" rel="noopener">⭐ Star on GitHub</a>
          <a href="https://github.com/Ltek/color-light-scene-manager/issues" target="_blank" rel="noopener">🐛 Report an issue</a>
          ${st?.version ? `<span class="ver">v${esc(st.version)}</span>` : ""}</div>
      </div>`;
    this._wireEntPick();
  }

  /** Entity fields, as Plex Center's: type to filter (every word, in the name or the id), the matches listed under
   *  the field, tap one to pick it; focusing the field lists them all, so it works as a drop-down too. Replaces the
   *  browser's own suggestion popup, which doesn't work well on phones. The choices come from the field's datalist
   *  (value = entity id, text = its name). Enter picks the first match. */
  _wireEntPick() {
    this._root.querySelectorAll("input[list]").forEach((inp) => {
      const id = inp.getAttribute("list");
      inp.removeAttribute("list"); inp.dataset.epick = id; inp.setAttribute("autocomplete", "off");
      if (inp.disabled) return;
      let box = null, hits = [];
      const close = () => { box?.remove(); box = null; };
      const pick = (v) => { inp.value = v; close(); inp.dispatchEvent(new Event("change", { bubbles: true })); };
      const show = () => {
        const dl = this._root.getElementById(id);
        const opts = [...(dl?.options || [])].map((o) => [o.value, (o.textContent || "").trim()]);
        const words = inp.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        hits = opts.filter(([v, n]) => v !== inp.value && words.every((w) => `${v} ${n}`.toLowerCase().includes(w)));
        if (!box) {
          box = document.createElement("div"); box.className = "epicks"; box.setAttribute("role", "listbox");
          inp.after(box);
          box.addEventListener("pointerdown", (e) => e.preventDefault());   // keep the field's focus
          box.addEventListener("click", (e) => { const b = e.target.closest?.("[data-epv]"); if (b) pick(b.dataset.epv); });
        }
        box.innerHTML = hits.length
          ? hits.slice(0, 30).map(([v, n]) => `<button class="hit" role="option" data-epv="${esc(v)}"><b>${esc(n || v)}</b><span>${esc(v)}</span></button>`).join("")
            + (hits.length > 30 ? `<p class="muted hint">${hits.length - 30} more: type more of the name.</p>` : "")
          : `<p class="muted hint">${opts.length ? "Nothing matches. Type the entity id to use one not listed." : "Nothing found to pick: type the entity id."}</p>`;
      };
      inp.addEventListener("focus", show);
      inp.addEventListener("input", show);
      inp.addEventListener("blur", () => setTimeout(close, 150));
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Escape") close();
        else if (e.key === "Enter") { e.preventDefault(); if (box && hits.length) pick(hits[0][0]); else { close(); inp.dispatchEvent(new Event("change", { bubbles: true })); } }
      });
    });
  }

  _renderGroups(st) {
    const groups = st.groups || [];
    const cards = groups.map((g) => {
      const open = this._why.has(g.id);
      const scenes = g.scenes.map((s) => {
        const on = g.scene === s.scene && (g.status === "scene" || g.status === "applying");
        return `<button class="schip ${on ? "on" : ""}" data-act="g-apply" data-group="${esc(g.id)}" data-scene="${esc(s.scene)}" title="Start this scene"><ha-icon icon="mdi:palette-outline"></ha-icon>${esc(g.scene_names[s.scene] || s.scene)}</button>`;
      }).join("");
      const why = open ? `<div class="why">${g.scenes.map((s) => {
        const r = g.results[s.scene] || {};
        const mark = r.ok ? `<span class="ok">✓ matches</span>` : r.readable === false ? `<span class="muted">can't be read: matched by "last started" only</span>` : `<span class="no">✗</span>`;
        const reasons = (r.reasons || []).filter((x) => r.readable !== false || g.scene === s.scene);
        return `<div class="whyrow"><b>${esc(g.scene_names[s.scene] || s.scene)}</b> ${mark}${r.readable ? ` <span class="muted">(${r.targets} lights compared)</span>` : ""}
          ${reasons.length && r.readable !== false ? reasons.map((x) => `<div class="det">${esc(x)}</div>`).join("") : ""}</div>`;
      }).join("")}</div>` : "";
      const chip = g.status === "scene" || g.status === "applying" ? esc(g.option) : g.status === "off" ? "Off" : "None";
      return `<div class="hc group">
        <div class="ghead"><ha-icon class="lead-icon" icon="mdi:lightbulb-group-outline"></ha-icon>
          <div class="gtext"><div class="gname">${esc(g.name)}</div>
          <div class="muted">${g.entity_id ? `<code>${esc(g.entity_id)}</code> · ` : ""}${g.lights_on} of ${g.lights.length} lights on${g.source ? ` · by ${esc(g.source)}` : ""}</div>
          ${this._offParts(g)}</div>
          <span class="chip ${esc(g.status)}" title="${esc(STATUS[g.status] || g.status)}">${chip}</span>
          <span class="acticons">
            ${ICON_BTN("g-why", "mdi:help-circle-outline", open ? "Hide why" : "Why: which lights match each scene", g.id, open ? "on" : "")}
            ${ICON_BTN("g-export", "mdi:export-variant", "Export this group", g.id)}
            ${ICON_BTN("g-edit", "mdi:pencil", "Edit", g.id)}
            ${ICON_BTN("g-delete", "mdi:trash-can-outline", "Delete", g.id, "danger", `data-name="${esc(g.name)}"`)}
          </span></div>
        ${g.status === "none" && g.diverged_from ? `<div class="pad0 warntxt">Left ${esc(g.scene_names[g.diverged_from] || g.diverged_from)}: ${esc((g.results[g.diverged_from]?.reasons || [])[0] || "a light changed")}</div>` : ""}
        <div class="bar">${scenes}<button class="schip off ${g.status === "off" ? "on" : ""}" data-act="g-off" data-group="${esc(g.id)}" title="Turn the group's lights off"><ha-icon icon="mdi:lightbulb-off-outline"></ha-icon>Off</button></div>
        ${why}</div>`;
    }).join("");
    return `<div class="intro muted">A Scene Group is a set of lights and the scenes that replace each other on them. Its select
      entity says which scene the group is in, worked out from what the lights are doing, so a scene started anywhere (an
      automation, voice, a wall button) counts, and a light changed by hand takes the group out of its scene once it's past
      the tolerances.</div>
      <div class="listhead"><button class="addbtn" data-act="g-new"><ha-icon icon="mdi:plus"></ha-icon>Scene Group</button>
        <span class="grow"></span>
        ${ICON_BTN("g-import", "mdi:import", "Import Scene Groups")}
        ${ICON_BTN("g-export-all", "mdi:export-variant", "Export every Scene Group", "", groups.length ? "" : "", groups.length ? "" : "disabled")}</div>
      ${cards || `<div class="hc"><div class="pad muted">No Scene Groups yet.</div></div>`}`;
  }

  /** How Off reaches the lights: one Zigbee2MQTT group command each (together), the rest one by one. */
  _offParts(g) {
    const p = g.off_parts || { z2m: [], lights: g.lights };
    if (!p.z2m.length) return "";
    const n = p.lights.length;
    return `<div class="muted offparts" title="One Zigbee2MQTT group command turns all of a group's lights off at the same moment">Off: ${p.z2m.map((x) => `<b>${esc(x)}</b>`).join(", ")} in one command${n ? `, ${n} more one by one` : ""}</div>`;
  }

  _renderEditor(st) {
    const d = this._draft;
    const lights = this._entities("light"), scenes = this._entities("scene");
    const areas = Object.values(this._hass?.areas || {}).sort((a, b) => a.name.localeCompare(b.name));
    const recorded = st.recorded || {};
    const readable = (s) => Array.isArray(this._hass?.states?.[s]?.attributes?.entity_id) || !!recorded[s];
    const row = (t, desc, ctl) => `<div class="srow"><div class="sinfo"><div class="stitle">${t}</div>${desc ? `<div class="sdesc">${desc}</div>` : ""}</div><div class="sctl">${ctl}</div></div>`;
    const opts = (map, cur) => Object.entries(map).map(([k, l]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(l)}</option>`).join("");
    const members = d.members.map((m, i) => `<span class="ent"><span>${esc(this._fn(m))}</span><code>${esc(m)}</code>
      <button class="icon x" data-act="d-rm-member" data-i="${i}" title="Remove">✕</button></span>`).join("");
    const sceneRows = d.scenes.map((s, i) => `<div class="scrow">
        <div class="scinfo"><div>${esc(this._fn(s.scene))}${readable(s.scene) ? "" : ` <span class="badge" title="HA can't read this scene: it's matched by &quot;last started&quot; only. Copy it on the Migration tab.">can't be read</span>`}</div><code>${esc(s.scene)}</code></div>
        <input data-f="sname.${i}" value="${esc(s.name)}" placeholder="Name (optional)" title="The name in the select. Empty: the scene's own name">
        <span class="ord"><button class="icon" data-act="d-up" data-i="${i}" title="Up" ${i ? "" : "disabled"}>▲</button><button class="icon" data-act="d-down" data-i="${i}" title="Down" ${i < d.scenes.length - 1 ? "" : "disabled"}>▼</button>
        <button class="icon x" data-act="d-rm-scene" data-i="${i}" title="Remove">✕</button></span></div>`).join("");
    const tol = d.tolerances || {};
    return `<div class="hc">
      <div class="fold-title">${d.id ? "Edit Scene Group" : "New Scene Group"}<span class="grow"></span>
        <button class="btn" data-act="d-cancel">Cancel</button>${this._saveBtn()}</div>
      <div class="rowsbox">
      ${row("Name", "Also names its select entity (Theater → <code>select.theater_scene_group</code>).", `<input data-f="name" value="${esc(d.name)}" placeholder="Theater">`)}
      ${row("Area", "Optional; only for defaults. A group can cover part of a room, or several.", `<select data-f="area_id"><option value="">None</option>${areas.map((a) => `<option value="${esc(a.area_id)}" ${a.area_id === d.area_id ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select>`)}
      ${row("Lights", "The lights this group controls and checks. Light groups are opened up. Off turns off only these.", `<div class="ents">${members || `<span class="muted">None yet</span>`}</div>
        <input data-f="add-member" list="clm-lights" placeholder="Add a light: type to search"><datalist id="clm-lights">${lights.map((e) => `<option value="${esc(e)}">${esc(this._fn(e))}</option>`).join("")}</datalist>`)}
      ${row("Scenes", "In the order the select lists them. The group is in a scene while its lights match it.", `${sceneRows || `<div class="muted">None yet</div>`}
        <input data-f="add-scene" list="clm-scenes" placeholder="Add a scene: type to search"><datalist id="clm-scenes">${scenes.map((e) => `<option value="${esc(e)}">${esc(this._fn(e))}</option>`).join("")}</datalist>`)}
      ${row("Leaves its scene", "When a light changes by hand.", `<select data-f="policy">${opts(POLICY, d.policy)}</select>`)}
      ${row("Tolerances", "How far a light may be from the scene and still count. Raise them if a scene you just started shows None.", `<div class="nums">
        <label>Brightness <input type="number" step="0.5" min="0" data-f="tol.brightness_pct" value="${tol.brightness_pct ?? 3}"> %</label>
        <label>Colour <input type="number" step="0.005" min="0" data-f="tol.xy" value="${tol.xy ?? 0.02}"> xy</label>
        <label>White <input type="number" step="10" min="0" data-f="tol.kelvin" value="${tol.kelvin ?? 150}"> K</label></div>`)}
      ${row("Settling time", "After a scene starts, the group checks the lights once none has reported for this long (plus the transition, at most 30 s). Zigbee2MQTT reports a scene's lights over several seconds.", `<label class="nums"><input type="number" step="0.5" min="0" data-f="grace" value="${d.grace ?? 2}"> s</label>`)}
      ${row("Transition", "Optional fade when the group starts a scene.", `<label class="nums"><input type="number" step="0.5" min="0" data-f="transition" value="${d.transition ?? ""}" placeholder="none"> s</label>`)}
      ${row("Shared lights at Off", "For a light that's also in another Scene Group.", `<select data-f="off_shared">${opts(OFF_SHARED, d.off_shared)}</select>`)}
      ${row("Off scene", "Optional: run this scene for Off instead of turning the lights off.", `<input data-f="off_scene" list="clm-scenes" value="${esc(d.off_scene || "")}" placeholder="None: turn the lights off">`)}
      </div>
    </div>`;
  }

  _renderRunning(st) {
    if (!st.running) return "";
    const secs = st.step_since ? Math.max(0, Math.round(Date.now() / 1000 - st.step_since)) : null;
    const took = secs != null ? ` · ${secs} s${secs > 8 ? ` (waiting for the lights to settle; at most ${Math.round(st.time_limit || 30)} s per play)` : ""}` : "";
    return `<div class="running"><span class="spin"></span><div><b>${esc(st.running)}</b>${st.step ? `<div class="muted">${esc(st.step)}${took}</div>` : ""}</div>
      <button class="btn small" data-act="run" data-v="cancel">Stop</button></div>`;
  }

  _renderScenes(st, busy) {
    const scenes = st.scenes || [];
    const anyLearned = scenes.some((s) => s.learned);
    const copies = scenes.filter((s) => s.copy_entity_id);
    const dis = busy ? "disabled" : "";
    const rows = scenes.map((s) => {
      const open = this._open.has(s.source_scene);
      const copy = s.learned
        ? `<span class="ok">✓ Learned</span>${s.recorded_at ? `<div class="muted">${s.recorded_lights} lights, ${esc(day(s.recorded_at))} ${esc(time(s.recorded_at))}</div>` : ""}${s.copy_entity_id ? `<div class="muted">HA copy: <code>${esc(s.copy_entity_id)}</code></div>` : ""}`
        : `<span class="muted">Not learned yet</span>`;
      return `<div class="srow scene">
        <div class="sinfo"><div class="stitle">${esc(s.name)}</div><div class="sdesc"><code>${esc(s.source_scene)}</code></div>
          <button class="link" data-act="lights" data-scene="${esc(s.source_scene)}">${s.lights.length} lights ${open ? "▴" : "▾"}</button>
          ${open ? `<div class="sdesc lights">${s.lights.map((l) => `<code>${esc(l)}</code>`).join(" ")}</div>` : ""}
          ${s.skipped?.length ? `<div class="sdesc warntxt">Didn't report last time: ${s.skipped.map(esc).join(", ")}</div>` : ""}</div>
        <div class="copy">${copy}</div>
        <div class="acts">
          <button class="btn small" data-act="run" data-v="record" data-scene="${esc(s.source_scene)}" ${dis}>${s.learned ? "Learn again" : "Learn"}</button>
          <button class="btn small" data-act="run" data-v="compare" data-scene="${esc(s.source_scene)}" ${dis || (s.learned ? "" : "disabled")}
            title="${s.learned ? "Play the Z2M scene, then its learned values a command per light" : "Learn it first"}">Compare</button>
          <span class="pair" title="Each starts from all off. Watch the lights: which one changes more together?">
            <button class="btn small" data-act="run" data-v="play_z2m" data-scene="${esc(s.source_scene)}" ${dis}>▶ Z2M scene</button>
            <button class="btn small" data-act="run" data-v="play_ha" data-scene="${esc(s.source_scene)}" ${dis || (s.learned ? "" : "disabled")} title="Send the learned values, a command per light">▶ HA</button></span>
        </div></div>`;
    }).join("");
    return `<div class="hc">
      <div class="fold-title">Scene Inspection</div>
      <div class="fold-intro muted">Scenes your Color Light Manager cards use that Home Assistant can't read (a Zigbee2MQTT
        scene is stored in the bulbs). <b>Learn</b> plays one and keeps what each light does, so Scene Groups can tell
        when the lights are in it; the scene itself is still what's applied (one group command). <b>Compare</b> plays the
        scene, then its learned values a command per light, and logs how far apart the lights started. <b>▶ Z2M scene</b>
        and <b>▶ HA</b> play one way only, to watch. Every play turns the scene's lights off first.</div>
      ${copies.length ? `<div class="pad0 warntxt">${copies.length} HA ${copies.length === 1 ? "copy" : "copies"} in ${esc(st.scenes_file)} from earlier builds. They aren't needed, and an HA scene ripples, so nothing should use them.
        <button class="btn small" data-act="remove-copies" ${dis}>Remove them</button></div>` : ""}
      <div class="bar">
        <button class="btn" data-act="run" data-v="check" ${dis}>Check</button>
        <button class="btn accent" data-act="run" data-v="record_all" ${dis || (scenes.length ? "" : "disabled")}>Learn all</button>
        <button class="btn" data-act="run" data-v="rounds" ${dis || (anyLearned ? "" : "disabled")} title="All scenes both ways, 3 times (2–3 minutes)">Compare all, 3 rounds</button>
      </div>
      <div class="rowsbox">${rows || `<div class="pad muted">No scenes to inspect. Every scene your cards use is readable, or no card uses one.</div>`}</div>
    </div>`;
  }

  _renderResults(st) {
    const res = [...(st.results || [])].reverse();
    const rows = res.map((r) => {
      const verdict = VERDICT_KINDS.has(r.kind) && r.ok ? `<div class="verdict">
        <button class="btn small pass ${r.verdict === "pass" ? "on" : ""}" data-act="verdict" data-entry="${r.id}" data-v="pass" title="${r.kind === "compare" ? "The HA one started as together as the Z2M scene" : "The scene looked as usual"}">✓ Pass</button>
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
      <div class="fold-intro muted">Newest first. For Learn, <b>Pass</b> = the scene looked as usual; for Compare,
        <b>Pass</b> = the HA one started as together as the Z2M scene. Times are when HA heard from each light.</div>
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
  .tab { background: none; border: 0; color: inherit; padding: 8px 12px; font: inherit; font-size: 14px; cursor: pointer; opacity: .75; border-bottom: 2px solid transparent; }
  .tab.on { opacity: 1; border-bottom-color: currentColor; }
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
  .pair { display: inline-flex; gap: 6px; padding-left: 8px; border-left: 1px solid var(--divider-color); }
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
  .intro { line-height: 1.5; margin: 0 0 12px; }
  /* Design guide §1–2 tokens used here */
  :host { --ltek-c-icon: #aaa; --ltek-c-icon-hover: #fff; --ltek-c-error: var(--error-color, #f44336); --ltek-c-success: var(--success-color, #4caf50);
    --ltek-c-accent: var(--primary-color, #2196F3); --ltek-c-accent-fade: rgba(var(--rgb-primary-color,33,150,243),0.12);
    --ltek-c-accent-fade-soft: rgba(var(--rgb-primary-color,33,150,243),0.08); --ltek-c-error-fade: rgba(244,67,54,0.15);
    --ltek-icon-sm: 16px; --ltek-icon-lg: 20px; --ltek-r-ctrl: 6px; --ltek-c-on-accent: #fff;
    --clm-c-theme-accent: var(--accent-color, var(--ltek-c-accent)); }
  ha-icon { --mdc-icon-size: var(--ltek-icon-sm); display: inline-flex; }
  .iconbtn { display: inline-flex; align-items: center; justify-content: center; padding: 4px; border: none; border-radius: var(--ltek-r-ctrl);
    background: transparent; color: var(--ltek-c-icon); cursor: pointer; --mdc-icon-size: var(--ltek-icon-lg); }
  .iconbtn:hover { color: var(--ltek-c-icon-hover); background: var(--ltek-c-accent-fade-soft); }
  .iconbtn.on { color: var(--ltek-c-accent); background: var(--ltek-c-accent-fade); }
  .iconbtn.danger:hover { color: var(--ltek-c-error); background: var(--ltek-c-error-fade); }
  .iconbtn[disabled] { opacity: .35; pointer-events: none; }
  .acticons { display: inline-flex; gap: 2px; align-items: center; }
  .lead-icon { --mdc-icon-size: var(--ltek-icon-lg); color: var(--clm-c-theme-accent); margin-top: 4px; }
  .gtext { flex: 1; min-width: 0; }
  @media (max-width: 560px) { .ghead { flex-wrap: wrap; } .gtext { flex-basis: calc(100% - 40px); } .ghead .chip { margin-left: 30px; } .acticons { margin-left: auto; } }
  .listhead { display: flex; align-items: center; gap: 4px; margin: 0 0 16px; }
  .addbtn { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border: 1px dashed var(--ltek-c-accent); border-radius: var(--ltek-r-ctrl);
    background: none; color: var(--ltek-c-accent); font: inherit; font-size: 14px; cursor: pointer; }
  .addbtn:hover { background: var(--ltek-c-accent-fade-soft); }
  .schip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border-radius: 16px; border: 1px solid var(--divider-color);
    background: none; color: var(--primary-text-color); font: inherit; font-size: 13px; cursor: pointer; }
  .schip:hover { border-color: var(--ltek-c-accent); background: var(--ltek-c-accent-fade-soft); }
  .schip.on { background: var(--ltek-c-accent); border-color: var(--ltek-c-accent); color: var(--ltek-c-on-accent); }
  .schip.off { color: var(--secondary-text-color); }
  .schip.off.on { background: var(--ltek-c-accent-fade); color: var(--primary-text-color); border-color: var(--divider-color); }
  .btn.save.saved { background: transparent; border-color: var(--ltek-c-success); color: var(--ltek-c-success); opacity: 1; }
  .fold-title .btn { font-size: 14px; }
  dialog.jdlg { width: min(720px, 92vw); border: 1px solid var(--divider-color); border-radius: 12px; padding: 16px;
    background: var(--card-background-color, #1c1c1c); color: var(--primary-text-color); }
  dialog.jdlg::backdrop { background: rgba(0,0,0,.55); }
  .jhead { display: flex; align-items: center; justify-content: space-between; font-size: 16px; margin-bottom: 8px; }
  .jnote { margin-bottom: 8px; }
  dialog.jdlg textarea { width: 100%; box-sizing: border-box; min-height: 300px; font-family: var(--code-font-family, monospace); font-size: 12px;
    color: var(--primary-text-color); background: var(--primary-background-color); border: 1px solid var(--divider-color); border-radius: 6px; padding: 8px; }
  .jbar { display: flex; align-items: center; gap: 8px; margin-top: 10px; }
  .jbar .grow { flex: 1; }
  .bar0 { margin: 0 0 16px; }
  .bar .grow { flex: 1; }
  .group { padding: 12px 0 8px; }
  .ghead { display: flex; align-items: flex-start; gap: 10px; padding: 0 16px 8px; }
  .gname { font-size: 20px; }
  .chip { border-radius: 14px; padding: 4px 12px; font-size: 14px; white-space: nowrap; border: 1px solid var(--divider-color); }
  .chip.scene, .chip.applying { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .chip.applying { opacity: .7; }
  .chip.none { color: var(--warning-color, #ff9800); border-color: currentColor; }
  .pad0 { padding: 0 16px 8px; font-size: 13px; }
  .why { padding: 0 16px 8px; }
  .whyrow { padding: 6px 0; border-top: 1px solid var(--divider-color); }
  .ok { color: var(--success-color, #43a047); }
  .no { color: var(--error-color, #db4437); }
  .ents { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
  .ent { display: flex; align-items: center; gap: 8px; }
  .ent code { color: var(--secondary-text-color); }
  .icon.x { margin-left: auto; color: var(--secondary-text-color); }
  .icon[disabled] { opacity: .3; pointer-events: none; }
  .scrow { display: grid; grid-template-columns: minmax(0, 1fr) minmax(140px, 220px) auto; gap: 8px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--divider-color); }
  .scinfo code { color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .ord { display: inline-flex; }
  .badge { white-space: nowrap; font-size: 11px; border-radius: 8px; padding: 1px 6px; border: 1px solid var(--warning-color, #ff9800); color: var(--warning-color, #ff9800); }
  .nums { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
  .nums input { width: 90px; }
  .sctl input, .sctl select { font: inherit; font-size: 14px; color: var(--primary-text-color); background: var(--card-background-color, #fff);
    border: 1px solid var(--divider-color, #ccc); border-radius: 6px; padding: 8px 10px; box-sizing: border-box; width: 100%; }
  .sctl .nums input { width: 90px; }
  .sctl input:focus, .sctl select:focus { outline: none; border-color: var(--primary-color); }
  .srow { grid-template-columns: minmax(180px, 32%) minmax(0, 1fr); }
  .srow.scene { grid-template-columns: minmax(0, 1fr) minmax(160px, 30%) auto; }
  @media (max-width: 700px) { .scrow, .srow, .srow.scene { grid-template-columns: 1fr; } }
  .epicks { display: flex; flex-direction: column; gap: 2px; margin: 4px 0 8px; max-height: 260px; overflow-y: auto;
    border: 1px solid var(--divider-color, #444); border-radius: 8px; padding: 2px; }
  .epicks .hit { display: flex; flex-direction: column; align-items: flex-start; gap: 1px; text-align: left; padding: 6px 8px; border: none;
    border-radius: 6px; background: none; color: var(--primary-text-color); cursor: pointer; font: inherit; }
  .epicks .hit:hover, .epicks .hit:focus-visible { background: var(--secondary-background-color, rgba(255,255,255,.06)); }
  .epicks .hit span { font-size: .85em; color: var(--secondary-text-color); }
  .epicks .hint { margin: 6px 8px; }
  .foot { display: flex; gap: 16px; align-items: center; justify-content: center; margin-top: 24px; font-size: 13px; }
  .foot a { text-decoration: none; }
  .ver { color: var(--secondary-text-color); }
`;

if (!customElements.get("color-light-manager-panel")) customElements.define("color-light-manager-panel", ColorLightManagerPanel);
