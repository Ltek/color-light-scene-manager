// Color Light & Scene Manager (Ltek): the integration's page (sidebar → Color Lights & Scenes, or Settings → Devices &
// services → Color Light & Scene Manager → Configure). Migration: find the scenes HA can't read, Play & record
// them into scenes.yaml, compare each with its copy, and keep the results. Scene Groups: a set of lights and the
// scenes that replace each other on them; the page edits them and shows which scene each is in, and why. Plain JS,
// no build step.
// Version: v2026.12.18.27

const DOMAIN = "color_light_manager";
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TABS = [["groups", "Scene Groups"], ["scenes", "Scenes"], ["designs", "Card Designs"], ["lights", "Lights"], ["learn", "Learn"], ["activity", "Activity"]];
const DESIGN_EXPORT = "color_light_manager.designs";
const CARD_TAG = "color-light-scene-card";
const WHITE_FORMATS = [["", "Kelvin (default)"], ["xy", "xy"], ["hs", "Hue / saturation"], ["rgb", "RGB"], ["rgbw", "RGBW"], ["rgbww", "RGBWW"]];
const STATUS = { off: "Off", none: "No scene", scene: "In a scene", applying: "Starting…" };
const POLICY = { tolerant: "Past the tolerances (default)", strict: "Any change", sticky: "Only when a light turns on or off" };
const OFF_SHARED = { if_unused: "Leave them on while another group is in a scene (default)", always: "Turn them off anyway", never: "Never turn them off" };
const clone = (v) => JSON.parse(JSON.stringify(v ?? null));
/** An action icon (design guide §2): neutral idle, brighter on hover, red on hover for delete. */
const ICON_BTN = (act, icon, title, group = "", cls = "", extra = "") =>
  `<button class="iconbtn ${cls}" data-act="${act}" ${group ? `data-group="${esc(group)}"` : ""} title="${esc(title)}" aria-label="${esc(title)}" ${extra}><ha-icon icon="${icon}"></ha-icon></button>`;
/** A fact as a chip: [text, icon, kind] with kind "" | good | warn | link | mono; a title shows on hover. */
const TCHIP = (text, icon = "", kind = "", title = "") =>
  `<span class="tchip ${kind}" ${title ? `title="${esc(title)}"` : ""}>${icon ? `<ha-icon icon="${icon}"></ha-icon>` : ""}${text}</span>`;
const DRIFT_KIND = { brightness: "brightness", kelvin: "white", colour: "colour" };
const DRIFT_UNIT = { brightness: "%", kelvin: " K", colour: "" };
/** "Drift: Kitchen Cans +2%, Kitchen Island -3% +80 K +1 more": the lights of a group in its scene, off the scene's own
 *  values but inside their tolerance; the one using most of its tolerance first, three at most. */
const driftLine = (list) => {
  if (!list?.length) return "";
  const by = new Map();
  for (const d of list) { if (!by.has(d.light)) by.set(d.light, []); by.get(d.light).push(d); }
  const lights = [...by.values()];
  const one = (ds) => {
    const tip = ds.map((d) => d.now != null
      ? `${d.name}: ${DRIFT_KIND[d.kind]} ${Math.round(d.now)}${DRIFT_UNIT[d.kind]} now, scene ${Math.round(d.want)}${DRIFT_UNIT[d.kind]}, tolerance ${d.tol}${DRIFT_UNIT[d.kind]}`
      : `${d.name}: colour ${d.text} off the scene's (xy distance), tolerance ${d.tol}`).join("\n");
    return `<span class="dl" title="${esc(tip)}">${esc(ds[0].name)} <b>${ds.map((d) => esc(d.kind === "colour" ? `colour ${d.text}` : d.text)).join(" ")}</b></span>`;
  };
  return `<div class="drift" title="Still in the scene: these lights sit off its values, inside their tolerance">Drift: ${lights.slice(0, 3).map(one).join(", ")}${lights.length > 3 ? ` +${lights.length - 3} more` : ""}</div>`;
};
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
    this._tab = tab === "migration" ? "learn" : TABS.some(([k]) => k === tab) ? tab : "groups";
    this._openDesign = new URLSearchParams(location.search).get("design");   // ?tab=designs&design=<id>: open it
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (this._dEditor) this._dEditor.hass = h;
    if (this._dPreview) this._dPreview.hass = h;
    if (this._dLibs) this._dLibs.hass = h;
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
      this._root.addEventListener("click", (e) => { if (!this._inCard(e)) this._onClick(e); });
      this._root.addEventListener("input", (e) => { if (!this._inCard(e)) this._onInput(e); });
      this._root.addEventListener("change", (e) => { if (!this._inCard(e)) this._onChange(e); });
    }
    this._render();
    if (this._hass) this._reload();
    this._schedule();
  }

  disconnectedCallback() { clearTimeout(this._timer); this._timer = null; }

  /** Events from the designer's card editor and preview are theirs, not the page's. */
  _inCard(e) { const p = e.composedPath ? e.composedPath() : []; return [this._dEditor, this._dPreview, this._dLibs].some((x) => x && p.includes(x)); }

  _schedule() {
    clearTimeout(this._timer);
    const ms = this._state?.running ? 1000 : this._tab === "groups" || this._tab === "activity" ? 2000 : 8000;
    this._timer = setTimeout(async () => { if (!document.hidden) await this._reload(); this._schedule(); }, ms);
  }

  async _reload() {
    if (!this._hass) return;
    try {
      this._state = await this._hass.callWS({ type: `${DOMAIN}/state` });
    } catch (err) {
      this._state = { error: err?.message || String(err) };
    }
    if (this._tab === "designs" && !this._dcards && !this._dcardsAsked) this._loadDesignCards();
    if (this._tab === "activity") this._loadActivity();
    if (this._openDesign && this._state?.designs) { const id = this._openDesign; this._openDesign = null; if (this._state.designs.some((d) => d.id === id)) { this._designEdit(id); return; } }
    if (!this._draft && !this._sdraft && !this._ddraft && !this._fxdraft && !this._root?.activeElement?.matches?.("input, select")) this._render();  // don't redraw while editing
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
    if (act.startsWith("sx-")) { this._sxClick(act, b); return; }
    if (act.startsWith("a-")) { this._actClick(act, b); return; }
    if (act.startsWith("s-")) { this._sceneClick(act, b); return; }
    if ((act.startsWith("l-") && !["l-chip", "l-chips-clear", "l-all", "l-fold", "l-edit"].includes(act)) || act.startsWith("f-")) { this._lightsClick(act, b); return; }
    if (act.startsWith("p-")) { this._paletteClick(act, b); return; }
    if (act.startsWith("dz-")) { this._designClick(act, b); return; }
    if (act.startsWith("x-")) { this._fxClick(act, b); return; }
    if (act === "fold") { this._folds ||= new Set(); this._folds.has(v) ? this._folds.delete(v) : this._folds.add(v); this._render(); return; }
    if (act === "l-chip") { this._lchips ||= new Set(); this._lchips.has(v) ? this._lchips.delete(v) : this._lchips.add(v); this._render(); return; }
    if (act === "l-chips-clear") { this._lchips = new Set(); this._render(); return; }
    if (act === "l-all") { for (const k of [...(this._lchips || [])]) if (k.startsWith(v)) this._lchips.delete(k); this._render(); return; }
    if (act === "l-fold") { this._lfold ||= new Set(); this._lfold.has(v) ? this._lfold.delete(v) : this._lfold.add(v); this._render(); return; }
    if (act === "l-edit") { const e = b.dataset.group; this._ledit ||= new Set(); this._ledit.has(e) ? this._ledit.delete(e) : this._ledit.add(e); this._render(); return; }
    if (act === "m-methods") { this._send({ type: "migration/import_methods", data: {} }); return; }
    if (act === "s-from-yaml") { this._sceneFromYaml(b.dataset.e); return; }
    if (act === "verdict") {
      const cur = (this._state?.results || []).find((r) => r.id === entry)?.verdict;
      this._send({ type: "verdict", data: { entry, verdict: cur === v ? null : v } });
      return;
    }
    if (act === "clear") { if (confirm("Clear every result?")) this._send({ type: "clear", data: {} }); return; }
    if (act === "copy") { this._copyReport(); return; }
    if (act === "m-import") { this._send({ type: "migration/import_group", data: { helper: b.dataset.helper } }); return; }
    if (act === "remove-copies") {
      if (confirm("Take the HA copies this integration wrote out of scenes.yaml? The learned values are kept, and a backup of scenes.yaml is beside it.")) this._send({ type: "copies/remove", data: {} });
      return;
    }
    if (act === "tab") {
      if (this._ddraft && this._designDirty() && !confirm("Leave the designer? Your changes to this design aren't saved.")) return;
      this._ddraft = null; this._tab = v; if (v === "designs") this._loadDesignCards(); if (v === "activity") this._loadActivity(); this._render(); this._schedule(); return;
    }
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
    if (e.target.dataset?.sf) { this._sceneField(e.target, false); return; }
    if (e.target.dataset?.lf) { this._lightsFilter(e.target); return; }
    if (e.target.dataset?.aq !== undefined && e.target.dataset.aq) { this._aq = e.target.value; clearTimeout(this._aqT); this._aqT = setTimeout(() => { this._render(); const i = this._root.querySelector('[data-aq]'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 200); return; }
    if (e.target.dataset?.sxq) { this._sq = e.target.value; clearTimeout(this._sqT); this._sqT = setTimeout(() => { this._render(); const i = this._root.querySelector('[data-sxq]'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 200); return; }
    if ((e.target.dataset?.xm || e.target.dataset?.xp || e.target.dataset?.cal) && e.target.type !== "checkbox" && e.target.tagName !== "SELECT") { this._fxInput(e.target); return; }
    if (e.target.dataset?.pn === "name") { this._pname = e.target.value; return; }
    if (e.target.dataset?.dz === "name" && this._ddraft) { this._ddraft.name = e.target.value; this._syncDesignSave(); return; }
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
    if (e.target.dataset?.sf) { this._sceneField(e.target, true); return; }
    if (e.target.dataset?.fS === "add" && this._sdraft) {
      const id = this._pick(e.target.value, "light");
      if (id && !this._sdraft.lights[id]) { this._sdraft.lights[id] = { state: "on", brightness: 200, color_mode: "color_temp", color_temp_kelvin: 2700 }; this._scenePlan(); this._syncSceneSave(); }
      return;
    }
    if (e.target.dataset?.lo) { this._lightOverride(e.target); return; }
    if (e.target.dataset?.atg) { this._actTarget(e.target); return; }
    if (e.target.dataset?.mlink) { if (e.target.value) this._send({ type: "migration/link_group", data: { helper: e.target.dataset.mlink, group: e.target.value } }); return; }
    if (e.target.dataset?.lp !== undefined && e.target.tagName === "SELECT") { this._lightProfile(e.target); return; }
    if (e.target.dataset?.xm || e.target.dataset?.xp || e.target.dataset?.cal) { this._fxInput(e.target); return; }
    if (e.target.dataset?.fn) { this._favRename(e.target); return; }
    if (e.target.dataset?.pe) { this._paletteEdit(e.target); return; }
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
    else if (this._tab === "groups") body = this._draft ? this._renderEditor(st) : this._renderGroups(st) + this._renderProposals(st);
    else if (this._tab === "scenes") body = this._sdraft ? this._renderSceneEditor(st) : this._renderAllScenes(st);
    else if (this._tab === "lights") body = this._renderLights(st);
    else if (this._tab === "designs") body = this._ddraft ? this._renderDesigner(st) : this._renderDesigns(st);
    else if (this._tab === "activity") body = this._renderActivity(st);
    else body = this._renderRunning(st) + this._renderScenes(st, busy) + this._renderResults(st);
    const msg = this._msg ? `<div class="msg ${this._msg.err ? "err" : ""}"><span>${esc(this._msg.text)}</span>
      <button class="icon" data-act="msg-close" title="Close">✕</button></div>` : "";
    this._main.innerHTML = `
      <div class="top">
        <div class="lead">${this._narrow ? `<button class="icon" data-act="menu" title="Menu"><svg viewBox="0 0 24 24" width="24" height="24"><path fill="currentColor" d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg></button>` : ""}
          <div class="title">Color Lights &amp; Scenes</div></div>
        <div class="tabs">${TABS.map(([k, l]) => { const todo = k === "learn" ? this._learnTodo(st) : k === "groups" ? (st?.proposals || []).filter((x) => !x.imported).length : 0;
          return `<button class="tab ${this._tab === k ? "on" : ""} ${todo ? "todo" : ""}" data-act="tab" data-v="${k}" ${todo ? `title="${todo} to do"` : ""}>${l}</button>`; }).join("")}</div>
        <div></div>
      </div>
      ${msg}
      <div class="body">${body}
        <div class="foot"><a class="star" href="https://github.com/Ltek/color-light-scene-manager" target="_blank" rel="noopener">⭐ Star on GitHub</a>
          <a class="issue" href="https://github.com/Ltek/color-light-scene-manager/issues" target="_blank" rel="noopener">🐛 Report an issue</a>
          ${st?.version ? `<span class="ver">v${esc(st.version)}</span>` : ""}</div>
      </div>`;
    this._wireEntPick();
    if (this._tab === "designs" && this._ddraft) this._mountDesigner();
    if (this._tab === "designs" && !this._ddraft) this._mountLibs();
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
      // No status chip: the filled scene button (or Off) is the status. Facts as chips; drift while in a scene.
      const meta = [g.entity_id ? TCHIP(esc(g.entity_id), "", "mono", "The Scene Group's select entity") : "",
        TCHIP(`${g.lights_on} of ${g.lights.length} on`, "mdi:lightbulb-outline"),
        g.source ? TCHIP(`by ${esc(g.source)}`, "mdi:account-clock-outline", "", "What set its scene last") : "",
        this._offParts(g)].filter(Boolean).join("");
      return `<div class="hc group">
        <div class="ghead"><ha-icon class="lead-icon" icon="mdi:lightbulb-group-outline"></ha-icon>
          <div class="gtext"><div class="gname">${esc(g.name)}</div>
          <div class="meta">${meta}</div>
          ${g.status === "scene" ? driftLine(g.drift) : ""}</div>
          <span class="acticons">
            ${ICON_BTN("g-why", "mdi:help-circle-outline", open ? "Hide why" : "Why: which lights match each scene", g.id, open ? "on" : "")}
            ${ICON_BTN("g-export", "mdi:export-variant", "Export this group", g.id)}
            ${ICON_BTN("g-edit", "mdi:pencil", "Edit", g.id)}
            ${ICON_BTN("g-delete", "mdi:trash-can-outline", "Delete", g.id, "danger", `data-name="${esc(g.name)}"`)}
          </span></div>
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
    return TCHIP(`Off: ${p.z2m.map(esc).join(", ")} · one command`, "mdi:zigbee", "good", "One Zigbee2MQTT group command turns these lights off at the same moment")
      + (n ? TCHIP(`+${n} one by one`, "mdi:lightbulb-off-outline", "", "Lights outside those groups, turned off one by one") : "");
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

  /** The cards' Scene Groups (an input_select the scene buttons set): make each a real Scene Group, once. */
  _renderProposals(st) {
    const props = st.proposals || [];
    if (!props.length) return "";
    const rows = props.map((p) => `<div class="srow scene">
        <div class="sinfo"><div class="stitle">${esc(p.name)}</div><div class="sdesc"><code>${esc(p.helper)}</code> · ${p.scenes.length} scenes: ${p.scenes.map((s) => esc(s.name || s.scene)).join(", ")} · ${p.members.length} ${p.members.length === 1 ? "light (group)" : "lights"}</div>
          ${p.used_by.length ? `<div class="sdesc warntxt">Still used by ${p.used_by.map((e) => `<code>${esc(e)}</code>`).join(", ")}: point ${p.used_by.length === 1 ? "it" : "them"} at the new Scene Group's select.</div>` : ""}</div>
        <div class="copy">${p.imported ? `<span class="ok">✓ Replaced by ${esc((st.groups || []).find((g) => g.id === p.imported)?.name || p.imported)}</span>${p.imported_how === "scenes" ? `<div class="muted">it has the same scenes</div>` : ""}` : `<span class="muted">Not replaced yet</span>`}</div>
        <div class="acts">${p.imported ? `<button class="btn small" data-act="tab" data-v="groups">Open</button>`
          : `<button class="btn small accent" data-act="m-import" data-helper="${esc(p.helper)}">Make a Scene Group</button>
             ${(st.groups || []).length ? `<select data-mlink="${esc(p.helper)}" title="Already made one by hand? Pick it"><option value="">Replaced by…</option>${(st.groups || []).map((g) => `<option value="${esc(g.id)}">${esc(g.name)}</option>`).join("")}</select>` : ""}`}</div></div>`).join("");
    return this._fold("m-proposals", "Scene Groups from your cards", `<div class="rowsbox">${rows}</div>`, { count: props.filter((p) => !p.imported).length,
      intro: `Your Color Light Manager cards keep a room's scene in a helper that only the card's buttons set. A
        Scene Group follows the lights instead: a scene started anywhere counts, and a light changed by hand takes it out.
        A Scene Group with the same scenes counts as its replacement; one you made by hand can be picked under <b>Replaced by…</b>.
        The helper itself is left as it is; once nothing uses it (listed above), you can delete it.`,
      extra: `<span class="sub-n">· ${props.length}</span>` });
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
    const todoS = scenes.filter((x) => !x.learned).length + (copies.length ? 1 : 0);
    return this._fold("m-scenes", "Scene Inspection", `
      ${copies.length ? `<div class="pad0 warntxt">${copies.length} HA ${copies.length === 1 ? "copy" : "copies"} in ${esc(st.scenes_file)} from earlier builds. They aren't needed, and an HA scene ripples, so nothing should use them.
        <button class="btn small" data-act="remove-copies" ${dis}>Remove them</button></div>` : ""}
      <div class="bar">
        <button class="btn" data-act="run" data-v="check" ${dis}>Check</button>
        <button class="btn accent" data-act="run" data-v="record_all" ${dis || (scenes.length ? "" : "disabled")}>Learn all</button>
        <button class="btn" data-act="run" data-v="rounds" ${dis || (anyLearned ? "" : "disabled")} title="All scenes both ways, 3 times (2–3 minutes)">Compare all, 3 rounds</button>
      </div>
      <div class="rowsbox">${rows || `<div class="pad muted">No scenes to inspect. Every scene your cards use is readable, or no card uses one.</div>`}</div>`,
      { count: todoS, intro: `Scenes your Color Light Manager cards use that Home Assistant can't read (a Zigbee2MQTT
        scene is stored in the bulbs). <b>Learn</b> plays one and keeps what each light does, so Scene Groups can tell
        when the lights are in it; the scene itself is still what's applied (one group command). <b>Compare</b> plays the
        scene, then its learned values a command per light, and logs how far apart the lights started. <b>▶ Z2M scene</b>
        and <b>▶ HA</b> play one way only, to watch. Every play turns the scene's lights off first.` });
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
    return this._fold("m-results", "Results", `<div class="pad0 bar">
        <button class="btn small" data-act="copy" ${res.length ? "" : "disabled"}>Copy report</button>
        <button class="btn small" data-act="clear" ${res.length ? "" : "disabled"}>Clear</button></div>
      <div class="fold-intro muted">Newest first. For Learn, <b>Pass</b> = the scene looked as usual; for Compare,
        <b>Pass</b> = the HA one started as together as the Z2M scene. Times are when HA heard from each light.</div>
      ${rows || `<div class="pad muted">Nothing yet. Start with Check.</div>`}`, { extra: `<span class="sub-n">· ${res.length}</span>` });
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
  .fold { padding-top: 0; }
  .tab.todo { outline: 2px solid var(--accent-color, #ff9800); outline-offset: -4px; border-radius: 8px; }
  .fold-head { display: flex; align-items: center; gap: 8px; width: 100%; background: none; border: none; color: inherit; font: inherit; cursor: pointer; padding: 12px 16px; text-align: left; }
  .fold-head .fold-title { margin: 0; padding: 0; }
  .fold-head .cnt { margin-left: auto; }
  .fold-head .todo { margin-left: auto; padding: 2px 10px; border-radius: 12px; border: 1px solid var(--accent-color, var(--primary-color)); color: var(--accent-color, var(--primary-color)); font-size: .85em; }
  .fold-head .todo + .cnt { margin-left: 8px; }
  .chiprow { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 6px; }
  .fchip { border: 1px solid var(--divider-color); background: none; color: inherit; border-radius: 14px; padding: 3px 10px; font: inherit; font-size: .9em; cursor: pointer; }
  .fchip.on { border-color: var(--primary-color); background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 3px; align-items: center; }
  .tchip { font-size: .8em; padding: 1px 8px; border-radius: 10px; border: 1px solid var(--divider-color); }
  .tchip.prof { border-color: var(--primary-color); color: var(--primary-color); }
  .small { font-size: .85em; }
  .lrow3 { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 14px; align-items: center; padding: 8px 16px; border-top: 1px solid var(--divider-color); }
  .lrow3 .lctl { grid-column: 2; display: flex; flex-wrap: wrap; gap: 6px 16px; }
  .lrow3 .lctl select { max-width: 100%; }
  .fxgrid { display: flex; flex-direction: column; gap: 8px; padding-bottom: 14px; }
  .fxgrid .sub { font-weight: 500; margin-top: 8px; }
  .fxgrid label { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .fxgrid input[type=number] { width: 90px; }
  .gains { display: flex; flex-wrap: wrap; gap: 14px; }
  .gains input[type=range] { width: 140px; }
  .designer { display: grid; grid-template-columns: minmax(0, 1fr) minmax(320px, 44%); gap: 16px; align-items: start; margin-top: 12px; }
  .designer .dz-pv { position: sticky; top: 8px; }
  .designer .pvt { margin: 0 0 6px 4px; }
  @media (max-width: 900px) { .designer { grid-template-columns: 1fr; } .designer .dz-pv { position: static; order: -1; } }
  input.dname { font-size: 1.15em; font-weight: 500; width: 100%; max-width: 420px; }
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
    --ltek-icon-sm: 16px; --ltek-icon-lg: 20px; --ltek-icon-act: 24px; --ltek-hit: 40px; --ltek-r-ctrl: 6px; --ltek-c-on-accent: #fff;
    --clm-c-theme-accent: var(--accent-color, var(--ltek-c-accent)); }
  ha-icon { --mdc-icon-size: var(--ltek-icon-sm); display: inline-flex; }
  .iconbtn { display: inline-flex; align-items: center; justify-content: center; width: var(--ltek-hit); height: var(--ltek-hit); padding: 0;
    border: none; border-radius: 50%; flex: none; background: transparent; color: var(--ltek-c-icon); cursor: pointer; --mdc-icon-size: var(--ltek-icon-act); }
  .iconbtn ha-icon { --mdc-icon-size: var(--ltek-icon-act); }
  .iconbtn:hover { color: var(--ltek-c-icon-hover); background: var(--ltek-c-accent-fade-soft); }
  .iconbtn.on { color: var(--ltek-c-accent); background: var(--ltek-c-accent-fade); }
  .iconbtn.danger:hover { color: var(--ltek-c-error); background: var(--ltek-c-error-fade); }
  .iconbtn[disabled] { opacity: .35; pointer-events: none; }
  .acticons { display: inline-flex; gap: 8px; align-items: center; flex: none; }
  .ghead > .acticons { margin-top: -6px; }
  .lead-icon { --mdc-icon-size: var(--ltek-icon-lg); color: var(--clm-c-theme-accent); margin-top: 4px; }
  .gtext { flex: 1; min-width: 0; }
  @media (max-width: 560px) { .ghead { flex-wrap: wrap; } .gtext { flex-basis: calc(100% - 40px); } .acticons { margin-left: auto; } }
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
  .parts { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
  .plan { display: flex; gap: 6px; flex-wrap: wrap; margin: 10px 0 4px; }
  .part { font-size: 12px; border-radius: 10px; padding: 2px 8px; border: 1px solid var(--divider-color); }
  .part.z2m { border-color: var(--ltek-c-success); color: var(--ltek-c-success); }
  .part.ha { color: var(--secondary-text-color); }
  .sws { display: flex; gap: 3px; margin-top: 6px; }
  .sw { width: 14px; height: 14px; border-radius: 50%; border: 1px solid var(--divider-color); flex: none; display: inline-block; }
  .sw.big { width: 22px; height: 22px; }
  .lrow, .lrow2 { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 0; border-bottom: 1px solid var(--divider-color); }
  .lrow2 { padding: 8px 16px; }
  .rowsbox > .lrow2:last-child { border-bottom: 0; }
  .linfo { flex: 1 1 180px; min-width: 0; }
  .linfo code { color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .lrow select, .lrow2 select, .lrow2 input:not([type=checkbox]), .pad0 input { font: inherit; font-size: 14px; color: var(--primary-text-color); background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: 6px; padding: 6px 8px; }
  .lrow input[type=number] { width: 80px; }
  .lrow input[type=color], .listhead input[type=color] { width: 44px; height: 32px; padding: 0; border: 1px solid var(--divider-color); border-radius: 6px; background: none; }
  .pad0 input[data-lf] { width: 100%; box-sizing: border-box; }
  .btnrow { display: flex; gap: 8px; margin-top: 8px; }
  .sctl .lrow select, .sctl .lrow input { width: auto; }
  .sctl .lrow input[type=number] { width: 80px; }
  .sctl .lrow input[type=color] { width: 44px; }
  .nums input[type=checkbox], .sctl .nums input[type=checkbox] { width: auto; margin: 0; }
  .lrow > .iconbtn { margin-left: auto; }
  .srow.wide { grid-template-columns: 1fr; }
  /* ── Design guide (CARD_DESIGN_SYSTEM.md §0–2, integration pages as Easy Alerts & Popups): tokens, HA cards,
     rows, chips, icon actions, fields ── */
  :host { --ltek-fs-group: 14px; --ltek-fs-label: 13px; --ltek-fs-body: 12px; --ltek-fs-small: 11px; --ltek-fw-semibold: 600;
    --ltek-c-label: var(--secondary-text-color, #ccc); --ltek-c-warning: var(--warning-color, #ffb300);
    --ltek-sp-1: 4px; --ltek-sp-2: 6px; --ltek-sp-3: 8px; --ltek-sp-4: 10px; --ltek-sp-5: 12px; --ltek-sp-6: 16px; --ltek-ctrl-pad: 6px 10px;
    --clm-line: var(--divider-color, #444); }
  .foot { display: flex; gap: 10px; align-items: center; justify-content: flex-start; flex-wrap: wrap; margin-top: 24px; font-size: 13px; }
  .foot a { text-decoration: none; }
  .foot a.star { background: linear-gradient(90deg, #f7a92b, #f4731a); color: #fff; font-weight: 700; border-radius: 20px; padding: 6px 14px;
    box-shadow: 0 2px 6px rgba(0,0,0,.25); }
  .foot a.issue { border: 1px solid var(--primary-color); color: var(--primary-color); border-radius: 14px; padding: 4px 12px; font-size: 12px; }
  .ver { color: var(--secondary-text-color); margin-left: auto; }
  /* Collapsible HA cards: the title as the card's header, a count, the chevron on the right */
  .hc.fold { padding: 0; }
  .fold-head { display: flex; align-items: center; gap: 8px 12px; width: 100%; background: none; border: 0; color: inherit; font: inherit;
    cursor: pointer; padding: 4px 16px 4px 0; text-align: left; }
  .fold-head .fold-title { margin: 12px 0 12px 16px; flex: 0 1 auto; }
  .fold-head .sub-n, .sub-n { color: var(--secondary-text-color); font-size: 14px; font-weight: 400; }
  .fold-head .chev { margin-left: auto; width: 9px; height: 9px; flex: none; border-right: 2px solid currentColor; border-bottom: 2px solid currentColor;
    transform: rotate(-45deg); transition: transform .2s; color: var(--secondary-text-color); }
  .hc.fold.open > .fold-head .chev { transform: rotate(45deg); }
  .fold-head .chip.todo { margin-left: auto; }
  .fold-head .chip.todo + .chev { margin-left: 12px; }
  .hc > .rowsbox:first-child > :first-child { border-top: 0; }
  .hc.fold.open { box-shadow: inset 3px 0 0 var(--clm-c-theme-accent), var(--ha-card-box-shadow, 0 0 0 transparent); }
  .hc.fold.open > :last-child { padding-bottom: 8px; }
  .fold-intro { font-size: 14px; line-height: 1.5; margin: 0 16px 12px; color: var(--secondary-text-color); }
  /* Chips (§2 Action buttons): rounded 16px, thin border, optional 16px icon; chosen = accent fill. Badges: the same shape, smaller */
  .chiprow { display: flex; flex-wrap: wrap; gap: var(--ltek-sp-2); align-items: center; padding: 0 16px; margin: 0 0 var(--ltek-sp-4); }
  .chiprow.pad1, .listhead.pad1 { padding: 0 16px; }
  .chiplbl { color: var(--secondary-text-color); font-size: var(--ltek-fs-label); margin-right: 2px; }
  .fchip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border-radius: 16px; border: 1px solid var(--clm-line);
    background: none; color: var(--primary-text-color); font: inherit; font-size: var(--ltek-fs-label); cursor: pointer; }
  .fchip ha-icon { --mdc-icon-size: var(--ltek-icon-sm); }
  .fchip .n { color: var(--secondary-text-color); }
  .fchip:hover { border-color: var(--ltek-c-accent); background: var(--ltek-c-accent-fade-soft); }
  .fchip.on { background: var(--ltek-c-accent); border-color: var(--ltek-c-accent); color: var(--ltek-c-on-accent); }
  .fchip.on .n { color: inherit; opacity: .8; }
  .fchip.clear { border-style: dashed; color: var(--secondary-text-color); }
  .tchip, .chip { display: inline-flex; align-items: center; gap: 4px; border-radius: 16px; padding: 2px 10px; font-size: var(--ltek-fs-body);
    font-weight: 400; line-height: 1.5; white-space: nowrap; border: 1px solid var(--clm-line); color: var(--primary-text-color); vertical-align: middle; }
  .chip { font-size: var(--ltek-fs-label); padding: 3px 12px; }
  .chip.todo { border-color: var(--ltek-c-warning); color: var(--ltek-c-warning); }
  .tchip.prof, .tchip.src-builder { border-color: var(--ltek-c-accent); color: var(--ltek-c-accent); }
  .tchip.src-z2m { border-color: var(--ltek-c-success); color: var(--ltek-c-success); }
  .tchip.src-copy, .tchip.src-other { color: var(--secondary-text-color); }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; align-items: center; }
  /* A row's facts as chips (one fact each), so they read apart: neutral, green (good / one command), amber (to do),
     accent (a link to something else), mono (an id) */
  .meta { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; align-items: center; }
  .meta .tchip { color: var(--secondary-text-color); }
  .meta .tchip ha-icon { --mdc-icon-size: 14px; }
  .tchip.mono { font-family: var(--code-font-family, monospace); font-size: 11.5px; }
  .meta .tchip.good, .tchip.good { border-color: var(--ltek-c-success); color: var(--ltek-c-success); }
  .meta .tchip.warn, .tchip.warn { border-color: var(--ltek-c-warning); color: var(--ltek-c-warning); }
  .meta .tchip.link, .tchip.link { border-color: var(--ltek-c-accent); color: var(--ltek-c-accent); }
  button.tchip { font: inherit; font-size: var(--ltek-fs-body); background: none; cursor: pointer; }
  button.tchip:hover { background: var(--ltek-c-accent-fade-soft); }
  .drift { margin-top: 8px; font-size: var(--ltek-fs-label); color: var(--secondary-text-color); }
  .drift .dl { color: var(--primary-text-color); }
  .drift b { font-weight: 600; }
  .subfold { border-top: 1px solid var(--clm-line); margin-top: 8px; }
  .subhead { display: flex; align-items: center; gap: 8px; width: 100%; padding: 12px 16px; border: 0; background: none; color: var(--clm-c-theme-accent);
    font: inherit; font-size: var(--ltek-fs-group); font-weight: var(--ltek-fw-semibold); cursor: pointer; text-align: left; }
  .subhead.small { width: auto; padding: 4px 0; font-size: var(--ltek-fs-label); }
  .subhead .grow { flex: 1; }
  .subhead .chev { width: 8px; height: 8px; border-right: 2px solid currentColor; border-bottom: 2px solid currentColor; transform: rotate(-45deg); transition: transform .15s; flex: none; }
  .subhead .chev.open { transform: rotate(45deg); }
  .fsum { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px; padding: 0 16px; margin: 0 0 6px; }
  .fsum .subhead.small { min-width: 92px; }
  .fsel { display: flex; flex-wrap: wrap; gap: 6px; }
  .chiprow.fopen { padding-left: 32px; }
  .fxedit { border-top: 1px solid var(--clm-line); padding-top: 12px; box-shadow: inset 3px 0 0 var(--clm-c-theme-accent); }
  .lrow3.light.editing { background: var(--ltek-c-accent-fade-soft); }
  .uses { margin: 0 16px 8px; border: 1px solid var(--clm-line); border-radius: var(--ltek-r-ctrl); }
  .uses > .srow:first-child { border-top: 0; }
  /* List rows (§2 Section rows): a 20px accent leading icon (or the light's swatch), the name, a one-line description,
     the action icons at the right end; a light's controls on a line below */
  .rowsbox > .lrow2, .rowsbox > .lrow3, .rowsbox > .arow { border-top: 1px solid var(--clm-line); border-bottom: 0; }
  .lrow2, .lrow3 { display: grid; grid-template-columns: 24px minmax(0, 1fr) auto; gap: 6px 14px; align-items: center; padding: 12px 16px; }
  .lrow2 > input:not([type=color]) { min-width: 0; }
  .lrow3 .lctl { grid-column: 2 / -1; display: flex; flex-wrap: wrap; gap: 6px 18px; align-items: center; }
  .lrow2 .lead-icon, .lrow3 .lead-icon { margin-top: 0; justify-self: center; }
  .lname { font-size: 14px; color: var(--primary-text-color); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .linfo .sdesc code { font-size: 11.5px; }
  .lrow2 .acticons, .lrow3 .acticons { justify-self: end; }
  .lrow2:has(> label.nums) { grid-template-columns: 24px minmax(0, 1fr) auto auto auto; }
  /* Fields: label content width, the control right beside it (§2 canonical row); group subtitles accent, mixed case */
  .hc :is(input, select, textarea):not([type=checkbox], [type=radio], [type=color], [type=range]):not(#dz-libs *) {
    font: inherit; font-size: 14px; color: var(--primary-text-color); background: var(--card-background-color, #1c1c1c);
    border: 1px solid var(--clm-line); border-radius: var(--ltek-r-ctrl); padding: var(--ltek-ctrl-pad); box-sizing: border-box; min-width: 0; }
  .hc :is(input, select, textarea):not([type=checkbox], [type=radio], [type=color], [type=range]):not(#dz-libs *):focus { outline: none; border-color: var(--ltek-c-accent); }
  .listhead input[data-sxq], .listhead input[data-aq] { flex: 0 1 280px; font: inherit; font-size: 14px; color: var(--primary-text-color);
    background: var(--card-background-color); border: 1px solid var(--clm-line); border-radius: var(--ltek-r-ctrl); padding: var(--ltek-ctrl-pad); }
  .hc input[type=number] { width: 90px; }
  .hc input[type=color] { width: 40px; height: 32px; padding: 2px; border: 1px solid var(--clm-line); border-radius: var(--ltek-r-ctrl); background: none; }
  .hc input[type=checkbox] { accent-color: var(--ltek-c-accent); }
  .pad0 input[data-lf] { width: 100%; }
  .fxgrid { display: flex; flex-direction: column; gap: var(--ltek-sp-2); padding: 0 16px 14px; }
  .fxgrid > label, .fxgrid > div > label { display: flex; flex-wrap: wrap; gap: var(--ltek-sp-4); align-items: center; color: var(--ltek-c-label); font-size: var(--ltek-fs-label); }
  .fxgrid > label :is(input, select) { color: var(--primary-text-color); }
  .fxgrid > label.chk { gap: var(--ltek-sp-3); }
  .gsub { color: var(--clm-c-theme-accent); font-size: var(--ltek-fs-group); font-weight: var(--ltek-fw-semibold); padding-top: var(--ltek-sp-5);
    margin-top: var(--ltek-sp-2); border-top: 1px solid var(--clm-line); }
  .gsub:first-child { border-top: 0; padding-top: 0; }
  .gsub .muted { font-weight: 400; color: var(--secondary-text-color); font-size: var(--ltek-fs-label); }
  .gains label { color: var(--ltek-c-label); white-space: nowrap; }
  .gains label span { display: inline-block; width: var(--ltek-slider-val-w, 44px); text-align: right; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
  .nums { color: var(--ltek-c-label); font-size: var(--ltek-fs-label); }
  .nums select, .nums input { color: var(--primary-text-color); }
  .check { display: inline-flex; align-items: center; gap: 8px; font-size: var(--ltek-fs-label); cursor: pointer; }
  /* Activity */
  .arow { display: grid; grid-template-columns: 96px 20px minmax(0, 1fr); gap: 10px; padding: 8px 16px; align-items: start; }
  .arow .when { font-size: 13px; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .arow .aico { --mdc-icon-size: var(--ltek-icon-sm); margin-top: 2px; color: var(--secondary-text-color); }
  .arow.error .aico, .arow.error .lname { color: var(--ltek-c-error); }
  .arow.action .aico { color: var(--clm-c-theme-accent); }
  .arow.trace .lname { color: var(--secondary-text-color); }
  .arow .what { min-width: 0; overflow-wrap: anywhere; }
  .tgrid { display: flex; flex-direction: column; padding: 0 16px 8px; }
  .tgrow { display: flex; flex-wrap: wrap; gap: 8px 24px; align-items: center; padding: 8px 0; border-top: 1px solid var(--clm-line); }
  .tgrow:first-child { border-top: 0; }
  .tglbl { display: inline-flex; align-items: center; gap: 8px; min-width: 110px; font-size: 14px; }
  .tglbl ha-icon { color: var(--clm-c-theme-accent); }
  .listhead .grow { flex: 1; }
`;

// ---------------------------------------------------------------- colour helpers (swatches only)
const clamp255 = (v) => Math.max(0, Math.min(255, Math.round(v)));
const hex = (rgb) => "#" + rgb.map((v) => clamp255(v).toString(16).padStart(2, "0")).join("");
const hexRgb = (h) => { const m = /^#?([0-9a-f]{6})$/i.exec(h || ""); return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) : null; };
function kelvinRgb(k) {
  const t = k / 100; let r, g, b;
  if (t <= 66) { r = 255; g = 99.4708025861 * Math.log(t) - 161.1195681661; b = t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307; }
  else { r = 329.698727446 * Math.pow(t - 60, -0.1332047592); g = 288.1221695283 * Math.pow(t - 60, -0.0755148492); b = 255; }
  return [r, g, b].map(clamp255);
}
function xyRgb(x, y) {
  const z = 1 - x - y, Y = 1, X = (Y / y) * x, Z = (Y / y) * z;
  let r = X * 1.656492 - Y * 0.354851 - Z * 0.255038, g = -X * 0.707196 + Y * 1.655397 + Z * 0.036152, b = X * 0.051713 - Y * 0.121364 + Z * 1.01153;
  const gam = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055);
  [r, g, b] = [r, g, b].map((c) => Math.max(0, gam(c)));
  const m = Math.max(r, g, b, 1e-6);
  return [r, g, b].map((c) => clamp255((c / m) * 255));
}
function hsRgb(h, s) {
  s /= 100; const f = (n) => { const k = (n + h / 60) % 6; return 1 - s * Math.max(0, Math.min(k, 4 - k, 1)); };
  return [f(5), f(3), f(1)].map((v) => clamp255(v * 255));
}
/** A scene target's colour as a CSS colour, for a swatch. */
function targetCss(t) {
  if (!t || t.state === "off") return "transparent";
  if (t.color_temp_kelvin) return hex(kelvinRgb(t.color_temp_kelvin));
  if (t.rgb_color) return hex(t.rgb_color);
  if (t.xy_color) return hex(xyRgb(t.xy_color[0], t.xy_color[1]));
  if (t.hs_color) return hex(hsRgb(t.hs_color[0], t.hs_color[1]));
  if (t.rgbw_color) return hex(t.rgbw_color.slice(0, 3));
  if (t.rgbww_color) return hex(t.rgbww_color.slice(0, 3));
  return "#ffd27a";
}
const tMode = (t) => (t.color_entity ? "palette" : t.color_temp_kelvin && (!t.color_mode || t.color_mode === "color_temp") ? "white" : (t.xy_color || t.hs_color || t.rgb_color || t.rgbw_color || t.rgbww_color) ? "colour" : "white");

Object.assign(ColorLightManagerPanel.prototype, {
  // ---------------------------------------------------------------- Scenes (the Scene Builder)
  _renderScenes2(st) {
    const list = (st.built || []).map((sc) => {
      const parts = sc.parts.map((p) => p.kind === "z2m"
        ? `<span class="part z2m" title="One Zigbee2MQTT group command: these lights change together">${esc(p.group)} · ${p.lights.length} together</span>`
        : `<span class="part ha" title="A command per light">${p.lights.length} one by one</span>`).join("");
      const sw = Object.values(sc.lights).slice(0, 14).map((t) => `<span class="sw" style="background:${targetCss(t)}"></span>`).join("");
      return `<div class="hc group"><div class="ghead"><ha-icon class="lead-icon" icon="${esc(sc.icon || "mdi:palette")}"></ha-icon>
          <div class="gtext"><div class="gname">${esc(sc.name)}</div>
            <div class="muted">${sc.entity_id ? `<code>${esc(sc.entity_id)}</code> · ` : ""}${Object.keys(sc.lights).length} lights</div>
            <div class="parts">${parts}</div><div class="sws">${sw}</div>
            ${sc.palette_changed.length ? `<div class="warntxt">A palette colour changed since this was saved (${sc.palette_changed.map(esc).join(", ")}): open it and Save to use the new colour.</div>` : ""}</div>
          <span class="acticons">
            ${ICON_BTN("s-apply", "mdi:play", "Start this scene", sc.id)}
            ${ICON_BTN("s-edit", "mdi:pencil", "Edit", sc.id)}
            ${ICON_BTN("s-delete", "mdi:trash-can-outline", "Delete", sc.id, "danger", `data-name="${esc(sc.name)}"`)}
          </span></div></div>`;
    }).join("");
    return `<div class="intro muted">Scenes made here are <code>scene.*</code> entities, so a Scene Group, an automation or voice can
      use them. Lights in a Zigbee2MQTT group that the scene fills are stored in the bulbs and change together with one group
      command; every other light gets its own command, all sent at once.${st.z2m?.available ? "" : ` <b>Zigbee2MQTT isn't reachable over MQTT</b>, so every light is sent one by one.`}</div>
      <div class="listhead"><button class="addbtn" data-act="s-new"><ha-icon icon="mdi:plus"></ha-icon>Scene</button></div>
      ${list || `<div class="hc"><div class="pad muted">No scenes made here yet. Zigbee2MQTT and scenes.yaml scenes can be added to a Scene Group as they are.</div></div>`}`;
  },

  // ---------------------------------------------------------------- Scenes: every scene, one list
  _renderAllScenes(st) {
    const all = st.all_scenes || [];
    const SRC = { builder: ["Scene Builder", "mdi:palette"], z2m: ["Zigbee2MQTT", "mdi:zigbee"], yaml: ["scenes.yaml", "mdi:file-document-outline"],
      copy: ["HA copy", "mdi:content-copy"], other: ["Other", "mdi:puzzle-outline"] };
    const chips = this._schips ||= new Set();
    const q = (this._sq || "").toLowerCase().split(/\s+/).filter(Boolean);
    const shown = all.filter((x) => (!chips.size || chips.has(x.source)) && q.every((w) => `${x.name} ${x.entity_id || ""} ${x.group || ""}`.toLowerCase().includes(w)));
    const count = (k) => all.filter((x) => x.source === k).length;
    const chipRow = Object.entries(SRC).filter(([k]) => count(k)).map(([k, [l, ic]]) => `<button class="fchip ${chips.has(k) ? "on" : ""}" data-act="sx-chip" data-v="${k}"><ha-icon icon="${ic}"></ha-icon>${l} <span class="n">${count(k)}</span></button>`).join("");
    const rows = shown.map((x) => {
      const [l, icon] = SRC[x.source];
      const meta = [x.entity_id ? TCHIP(esc(x.entity_id), "", "mono") : TCHIP("no entity in Home Assistant", "mdi:link-variant-off"),
        x.source === "z2m" ? TCHIP(`group ${esc(x.group)} · scene ${x.scene_id}`, "mdi:zigbee") : "",
        TCHIP(`${x.lights} light${x.lights === 1 ? "" : "s"}`, "mdi:lightbulb-outline"),
        x.others ? TCHIP(`${x.others} other entit${x.others === 1 ? "y" : "ies"}`, "mdi:puzzle-outline") : "",
        x.source === "z2m" ? (x.learned ? TCHIP("learned", "mdi:check", "good") : TCHIP("not learned", "mdi:school-outline", "warn", "Learn it on the Learn tab, so its Scene Group can match it")) : "",
        x.part_of ? TCHIP(`part of ${esc(x.part_of)}`, "mdi:palette", "link", "Part of a Scene Builder scene") : ""].filter(Boolean).join("");
      return `<div class="lrow3"><ha-icon class="lead-icon" icon="${esc(x.icon || icon)}"></ha-icon>
        <div class="linfo"><div class="lname">${esc(x.name)} <span class="tchip src-${x.source}">${l}</span></div><div class="meta">${meta}</div></div>
        <div class="acticons">${ICON_BTN("sx-play", "mdi:play", "Start it", "", "", `data-k="${esc(x.key)}"`)}
          ${x.editable ? ICON_BTN("sx-edit", "mdi:pencil", x.source === "z2m" ? "Edit (stored again in Zigbee2MQTT)" : x.source === "yaml" ? "Edit (written back to scenes.yaml)" : "Edit", "", "", `data-k="${esc(x.key)}"`) : ""}
          ${x.editable && x.source !== "builder" ? ICON_BTN("sx-copy", "mdi:content-copy", "Copy into a new Scene Builder scene", "", "", `data-k="${esc(x.key)}"`) : ""}
          ${["builder", "yaml", "z2m"].includes(x.source) && !x.part_of ? ICON_BTN("sx-delete", "mdi:trash-can-outline", "Delete", "", "danger", `data-k="${esc(x.key)}" data-name="${esc(x.name)}" data-src="${x.source}"`) : ""}</div></div>`;
    }).join("");
    return `<div class="intro muted">Every scene in Home Assistant, from wherever it comes: made here (Scene Builder), stored in Zigbee2MQTT groups,
      Home Assistant's own (<code>${esc(st.scenes_file || "scenes.yaml")}</code>) and other integrations'. Edit one where it lives: a Zigbee2MQTT scene
      is stored again in its group (its lights change while it saves), a <code>scenes.yaml</code> scene is written back. Scenes made here are applied in
      parts: Zigbee2MQTT groups together, the other lights one by one.${st.z2m?.available ? "" : ` <b>Zigbee2MQTT isn't reachable over MQTT</b>, so its scenes aren't listed.`}</div>
      <div class="listhead"><button class="addbtn" data-act="s-new"><ha-icon icon="mdi:plus"></ha-icon>Scene</button><span class="grow"></span>
        <input data-sxq="q" value="${esc(this._sq || "")}" placeholder="Search scenes"></div>
      ${chipRow ? `<div class="chiprow"><span class="chiplbl">Source</span>${chipRow}${chips.size ? `<button class="fchip clear" data-act="sx-chips-clear">All</button>` : ""}</div>` : ""}
      <div class="hc"><div class="rowsbox">${rows || `<div class="pad muted">${all.length ? "No scenes match." : "No scenes yet."}</div>`}</div></div>`;
  },
  async _sxClick(act, b) {
    const k = b.dataset.k;
    if (act === "sx-chip") { const v = b.dataset.v; this._schips ||= new Set(); this._schips.has(v) ? this._schips.delete(v) : this._schips.add(v); this._render(); return; }
    if (act === "sx-chips-clear") { this._schips = new Set(); this._render(); return; }
    if (act === "sx-play") { this._send({ type: "scenes/play", data: { key: k } }); return; }
    if (act === "sx-delete") {
      const why = { z2m: "It's removed from the Zigbee2MQTT group (the bulbs forget it); its entity goes.", yaml: `It's taken out of ${this._state.scenes_file || "scenes.yaml"} (a backup is beside it).`, builder: "Its entity goes, and what it stored in Zigbee2MQTT is removed." }[b.dataset.src] || "";
      if (confirm(`Delete the scene "${b.dataset.name}"? ${why}\n\nScene Groups and automations that use it stop finding it.`)) this._send({ type: "scenes/delete_any", data: { key: k } });
      return;
    }
    if (act === "sx-edit" || act === "sx-copy") {
      try {
        const d = (await this._hass.callWS({ type: `${DOMAIN}/scenes/load`, key: k })).draft;
        if (act === "sx-copy") { this._sdraft = { name: `${d.name} (copy)`, icon: d.icon || "", lights: clone(d.lights) }; this._sdraftBase = null; }
        else { this._sdraft = clone({ ...(d.id ? { id: d.id } : {}), target: d.target, name: d.name, icon: d.icon || "", lights: d.lights }); this._sdraftBase = JSON.stringify(this._sdraft); }
        this._msg = d.target?.kind === "z2m" && d.target.values === "now" && act === "sx-edit" ? { text: "This scene isn't learned, so the values shown are what the lights show now. Start the scene first and Capture, or Learn it on the Migration tab." } : null;
        this._scenePlan();
      } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; this._render(); }
    }
  },

  _sceneDirty() { return !this._sdraftBase || JSON.stringify(this._sdraft) !== this._sdraftBase; },
  _sceneSaveBtn() {
    const dirty = this._sceneDirty();
    return `<button class="btn save ${dirty ? "accent" : "saved"}" data-act="s-save" ${dirty && !this._sbusy ? "" : "disabled"}><ha-icon icon="${dirty ? "mdi:content-save" : "mdi:check"}"></ha-icon>${this._sbusy ? "Saving…" : dirty ? "Save" : "Saved"}</button>`;
  },
  _syncSceneSave() { const b = this._root?.querySelector('[data-act="s-save"]'); if (b) b.outerHTML = this._sceneSaveBtn(); },

  async _scenePlan() {
    const ids = Object.keys(this._sdraft?.lights || {});
    try { this._splan = ids.length ? (await this._hass.callWS({ type: `${DOMAIN}/scenes/plan`, lights: ids })).plan : { z2m: [], ha: [] }; }
    catch (_) { this._splan = null; }
    this._render();
  },

  _renderSceneEditor(st) {
    const d = this._sdraft;
    const tgt = d.target || { kind: "builder" };
    const fixed = tgt.kind === "z2m";   // a Zigbee2MQTT scene holds exactly its group's lights
    const lights = this._entities("light").filter((e) => !Array.isArray(this._hass.states[e]?.attributes?.entity_id));
    const pal = st.palette || [];
    const rows = Object.entries(d.lights).map(([eid, t]) => {
      const mode = tMode(t), on = t.state !== "off";
      const pct = t.brightness != null ? Math.round(t.brightness / 2.55) : "";
      const colour = mode === "colour" ? targetCss(t) : "#ffffff";
      return `<div class="lrow">
        <span class="sw big" style="background:${targetCss(t)}"></span>
        <div class="linfo"><div>${esc(this._fn(eid))}</div><code>${esc(eid)}</code></div>
        <select data-sf="state" data-e="${esc(eid)}"><option value="on" ${on ? "selected" : ""}>On</option><option value="off" ${on ? "" : "selected"}>Off</option></select>
        ${on ? `<label class="nums">Brightness <input type="number" min="1" max="100" data-sf="pct" data-e="${esc(eid)}" value="${pct}"> %</label>
          <select data-sf="mode" data-e="${esc(eid)}">
            <option value="white" ${mode === "white" ? "selected" : ""}>White</option>
            <option value="colour" ${mode === "colour" ? "selected" : ""}>Colour</option>
            ${pal.length ? `<option value="palette" ${mode === "palette" ? "selected" : ""}>Palette</option>` : ""}</select>
          ${mode === "white" ? `<label class="nums"><input type="number" min="1500" max="9000" step="50" data-sf="kelvin" data-e="${esc(eid)}" value="${t.color_temp_kelvin ?? 2700}"> K</label>` : ""}
          ${mode === "colour" ? `<input type="color" data-sf="colour" data-e="${esc(eid)}" value="${colour}">` : ""}
          ${mode === "palette" ? `<select data-sf="palette" data-e="${esc(eid)}"><option value="">Pick a colour…</option>${pal.map((p) => `<option value="${esc(p.entity_id)}" ${p.entity_id === t.color_entity ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>` : ""}` : "<span></span><span></span><span></span>"}
        ${fixed ? "<span></span>" : ICON_BTN("s-rm", "mdi:trash-can-outline", "Remove this light", "", "danger", `data-e="${esc(eid)}"`)}
      </div>`;
    }).join("");
    const plan = tgt.kind === "builder" ? this._splan : null;
    const planHtml = !plan ? "" : `<div class="plan">${plan.z2m.map((g) => `<span class="part z2m">${esc(g.group)}: ${g.lights.length} together (one group command)</span>`).join("")}
      ${plan.ha.length ? `<span class="part ha">${plan.ha.length} one by one: ${plan.ha.map((e) => esc(this._fn(e))).join(", ")}</span>` : ""}</div>
      ${plan.z2m.length ? `<div class="muted">Saving sets the ${plan.z2m.map((g) => esc(g.group)).join(" and ")} lights to these values, then stores them in the bulbs.</div>` : ""}`;
    return `<div class="hc">
      <div class="fold-title">${tgt.kind === "z2m" ? `Edit Zigbee2MQTT scene <span class="muted">· group ${esc(tgt.group)}, scene ${tgt.scene_id}</span>` : tgt.kind === "yaml" ? `Edit scenes.yaml scene <span class="muted">· <code>${esc(tgt.entity_id)}</code></span>` : d.id ? "Edit Scene" : "New Scene"}<span class="grow"></span>
        <button class="btn" data-act="s-cancel">Cancel</button>${this._sceneSaveBtn()}</div>
      <div class="rowsbox">
        ${tgt.kind === "z2m" ? `<div class="srow wide"><div class="sinfo"><div class="sdesc">Saving sets the group's lights to these values, lets them settle, then stores them in the bulbs
          again under the same scene (its entity, Scene Groups and automations keep working). A Zigbee2MQTT scene holds exactly its group's lights.</div></div></div>` : ""}
        ${tgt.kind === "yaml" ? `<div class="srow wide"><div class="sinfo"><div class="sdesc">Saving writes the lights back to <code>${esc(this._state.scenes_file || "scenes.yaml")}</code>${tgt.others?.length ? `; its other entities (${tgt.others.map(esc).join(", ")}) are kept as they are` : ""}, and reloads the scenes.</div></div></div>` : ""}
        <div class="srow"><div class="sinfo"><div class="stitle">Name</div><div class="sdesc">${tgt.kind === "builder" ? "Also names its entity (Movie Night → <code>scene.movie_night</code>)." : "Its entity id stays the same."}</div></div>
          <div class="sctl"><input data-sf="name" value="${esc(d.name)}" placeholder="Movie Night"></div></div>
        <div class="srow"><div class="sinfo"><div class="stitle">Icon</div></div>
          <div class="sctl"><input data-sf="icon" value="${esc(d.icon || "")}" placeholder="mdi:palette"></div></div>
        <div class="srow wide"><div class="sinfo"><div class="stitle">Lights</div><div class="sdesc">Each light's value in the scene.
          <b>Capture</b> takes what the lights are doing now; <b>Show on the lights</b> sends these values without saving.</div></div>
          <div class="sctl">${rows || `<div class="muted">No lights yet</div>`}
            ${fixed ? "" : `<input data-f-s="add" list="clm-blights" placeholder="Add a light: type to search">`}<datalist id="clm-blights">${lights.map((e) => `<option value="${esc(e)}">${esc(this._fn(e))}</option>`).join("")}</datalist>
            <div class="bar0 btnrow"><button class="btn small" data-act="s-capture" ${Object.keys(d.lights).length ? "" : "disabled"}><ha-icon icon="mdi:camera-outline"></ha-icon>Capture</button>
              <button class="btn small" data-act="s-try" ${Object.keys(d.lights).length ? "" : "disabled"}><ha-icon icon="mdi:lightbulb-on-outline"></ha-icon>Show on the lights</button></div>
            ${planHtml}</div></div>
      </div></div>`;
  },

  _sceneField(t, committed) {
    const d = this._sdraft; if (!d) return;
    const f = t.dataset.sf, eid = t.dataset.e, L = eid ? d.lights[eid] : null;
    if (f === "name") d.name = t.value;
    else if (f === "icon") d.icon = t.value.trim();
    else if (f === "pct" && L) { const v = Number(t.value); if (v > 0) L.brightness = Math.max(1, Math.min(255, Math.round(v * 2.55))); }
    else if (f === "kelvin" && L) { const v = Number(t.value); if (v > 0) { L.color_temp_kelvin = v; L.color_mode = "color_temp"; } if (committed) this._render(); }
    else if (f === "colour" && L) { const rgb = hexRgb(t.value); if (rgb) { for (const k of ["xy_color", "hs_color", "rgbw_color", "rgbww_color", "color_temp_kelvin", "color_entity"]) delete L[k]; L.rgb_color = rgb; L.color_mode = "rgb"; } if (committed) this._render(); }
    else if (f === "state" && L) { if (t.value === "off") d.lights[eid] = { state: "off" }; else { L.state = "on"; L.brightness = L.brightness || 200; if (!L.color_temp_kelvin && !L.rgb_color && !L.xy_color && !L.hs_color) { L.color_mode = "color_temp"; L.color_temp_kelvin = 2700; } } this._render(); }
    else if (f === "mode" && L) {
      for (const k of ["xy_color", "hs_color", "rgb_color", "rgbw_color", "rgbww_color", "color_temp_kelvin", "color_entity"]) delete L[k];
      if (t.value === "white") { L.color_mode = "color_temp"; L.color_temp_kelvin = 2700; }
      else if (t.value === "colour") { L.color_mode = "rgb"; L.rgb_color = [255, 160, 60]; }
      else { L.color_mode = undefined; L.color_entity = ""; }
      this._render();
    } else if (f === "palette" && L) {
      const p = (this._state.palette || []).find((x) => x.entity_id === t.value);
      for (const k of ["xy_color", "hs_color", "rgb_color", "rgbw_color", "rgbww_color", "color_temp_kelvin", "color_mode"]) delete L[k];
      if (p) Object.assign(L, p.value, { state: "on", color_entity: p.entity_id }); else L.color_entity = "";
      this._render();
    }
    this._syncSceneSave();
  },

  async _sceneClick(act, b) {
    const sid = b.dataset.group;
    const st = this._state;
    if (act === "s-new") { this._sdraft = { name: "", icon: "", lights: {} }; this._sdraftBase = null; this._splan = null; this._render(); return; }
    if (act === "s-edit") { const sc = st.built.find((x) => x.id === sid); this._sdraft = clone({ id: sc.id, name: sc.name, icon: sc.icon || "", lights: sc.lights }); this._sdraftBase = JSON.stringify(this._sdraft); this._scenePlan(); return; }
    if (act === "s-apply") { this._send({ type: "scenes/apply", data: { scene_id: sid } }); return; }
    if (act === "s-delete") { if (confirm(`Delete the scene "${b.dataset.name}"? Its entity goes, and what it stored in Zigbee2MQTT is removed.`)) this._send({ type: "scenes/delete", data: { scene_id: sid } }); return; }
    const d = this._sdraft; if (!d) return;
    if (act === "s-cancel") { if (this._sceneDirty() && this._sdraftBase !== null && !confirm("Discard your changes to this scene?")) return; this._sdraft = null; this._render(); return; }
    if (act === "s-rm") { delete d.lights[b.dataset.e]; this._scenePlan(); return; }
    if (act === "s-capture") {
      try { const r = await this._hass.callWS({ type: `${DOMAIN}/scenes/plan`, lights: Object.keys(d.lights), capture: true }); for (const [e, t] of Object.entries(r.captured || {})) d.lights[e] = t; this._splan = r.plan; }
      catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
      this._render(); return;
    }
    if (act === "s-try") { try { await this._hass.callWS({ type: `${DOMAIN}/scenes/try`, lights: this._cleanLights(d.lights) }); } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; this._render(); } return; }
    if (act === "s-save") {
      if (Object.values(d.lights).some((t) => t.color_entity === "")) { this._msg = { err: true, text: "Pick a palette colour for every light set to Palette." }; this._render(); return; }
      this._sbusy = true; this._syncSceneSave();
      if (d.target && d.target.kind !== "builder") {
        try {
          const r = await this._hass.callWS({ type: `${DOMAIN}/scenes/save_in_place`, target: d.target, name: d.name, icon: d.icon || null, lights: this._cleanLights(d.lights) });
          this._state = r; this._sdraftBase = JSON.stringify(this._sdraft); this._msg = { text: d.target.kind === "z2m" ? "Stored in Zigbee2MQTT." : "Written to scenes.yaml." };
        } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
        this._sbusy = false; this._render(); return;
      }
      try {
        const { target, ...scene } = d;
        const r = await this._hass.callWS({ type: `${DOMAIN}/scenes/save`, scene: { ...scene, lights: this._cleanLights(d.lights) } });
        this._state = r;
        const sc = r.built.find((x) => x.id === r.saved_scene);
        this._sdraft = clone({ id: sc.id, name: sc.name, icon: sc.icon || "", lights: sc.lights });
        this._sdraftBase = JSON.stringify(this._sdraft); this._msg = null;
      } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
      this._sbusy = false; this._render();
    }
  },

  _cleanLights(lights) {
    const out = {};
    for (const [e, t] of Object.entries(lights)) out[e] = Object.fromEntries(Object.entries(t).filter(([, v]) => v !== undefined && v !== ""));
    return out;
  },

  // ---------------------------------------------------------------- Lights: Send Methods, last colours, Favorites
  // A collapsible section: collapsed by default; `count` (to do) shows on its header.
  _fold(key, title, body, { count = 0, intro = "", open: dflt = false, extra = "" } = {}) {
    this._folds ||= new Set(); this._foldsInit ||= new Set();
    if (dflt && !this._foldsInit.has(key)) { this._foldsInit.add(key); this._folds.add(key); }
    const open = this._folds.has(key);
    return `<div class="hc fold ${open ? "open" : "shut"}"><button class="fold-head" data-act="fold" data-v="${esc(key)}" aria-expanded="${open}">
        <span class="fold-title">${title}</span>${extra}${count ? `<span class="chip todo">${count} to do</span>` : ""}<span class="chev" aria-hidden="true"></span></button>
      ${open ? `${intro ? `<div class="fold-intro">${intro}</div>` : ""}${body}` : ""}</div>`;
  },

  // ---------------------------------------------------------------- Lights: Fixture Profiles, each light, Palette, Favorites
  _renderLights(st) {
    const favs = (st.favorites || []).map((f, i, arr) => `<div class="lrow2">
        <span class="sw big" style="background:${targetCss({ state: "on", ...f.value })}"></span>
        <input data-fn="${esc(f.id)}" value="${esc(f.name)}">
        <span class="acticons">${ICON_BTN("f-up", "mdi:chevron-up", "Up", f.id, "", i ? "" : "disabled")}${ICON_BTN("f-down", "mdi:chevron-down", "Down", f.id, "", i < arr.length - 1 ? "" : "disabled")}
        ${ICON_BTN("f-make", "mdi:palette-swatch-variant", "Make a Color Entity from this colour", f.id)}
        ${ICON_BTN("f-delete", "mdi:trash-can-outline", "Delete", f.id, "danger")}</span></div>`).join("");
    return this._renderFixtureProfiles(st) + this._renderLightList(st) + this._renderPalette(st)
      + this._fold("favorites", "Favorites", `<div class="listhead pad0"><input type="color" data-fadd="c" value="#ffb347"><button class="addbtn" data-act="f-add"><ha-icon icon="mdi:plus"></ha-icon>Favorite</button></div>
        <div class="rowsbox">${favs || `<div class="pad muted">No favorites yet.</div>`}</div>`, { intro: `Colours to try out, shared by every device and user. The card's ★ saves one. When you like one, make it a
          Color Entity (<ha-icon icon="mdi:palette-swatch-variant" style="--mdc-icon-size:16px"></ha-icon>) so buttons and scenes can use it.`, extra: `<span class="sub-n">· ${(st.favorites || []).length}</span>` });
  },

  _propsLabel(p) {
    const out = [];
    if (p.white && p.white !== "kelvin") out.push(`white as ${p.white}`);
    if (p.white === "kelvin") out.push("white as Kelvin");
    if (p.effect_separate) out.push("effect separately");
    if (p.effect_separate === false) out.push("effect together");
    if (p.kelvin_min || p.kelvin_max) out.push(`${p.kelvin_min || "…"}–${p.kelvin_max || "…"} K`);
    if (p.brightness_floor) out.push(`floor ${Math.round(p.brightness_floor / 2.55)} %`);
    if (p.no_transition) out.push("no transition");
    if (p.kelvin_offset) out.push(`${p.kelvin_offset > 0 ? "+" : ""}${p.kelvin_offset} K`);
    const g = ["r", "g", "b"].filter((c) => p[`gain_${c}`] != null && p[`gain_${c}`] !== 1);
    const tl = [p.tol_brightness != null ? `${p.tol_brightness} %` : "", p.tol_xy != null ? `${p.tol_xy} xy` : "", p.tol_kelvin != null ? `${p.tol_kelvin} K` : ""].filter(Boolean);
    if (tl.length) out.push(`tolerance ${tl.join(", ")}`);
    if (g.length) out.push(`tuned ${g.map((c) => `${c.toUpperCase()}×${p[`gain_${c}`]}`).join(" ")}`);
    return out.join(" · ") || "defaults";
  },

  _propsChips(p) {
    const c = [];
    if (p.white) c.push(TCHIP(`white as ${p.white === "kelvin" ? "Kelvin" : p.white}`, "mdi:white-balance-sunny"));
    if (p.effect_separate) c.push(TCHIP("effect separately", "mdi:auto-fix"));
    if (p.effect_separate === false) c.push(TCHIP("effect together", "mdi:auto-fix"));
    if (p.kelvin_min || p.kelvin_max) c.push(TCHIP(`${p.kelvin_min || "…"}–${p.kelvin_max || "…"} K`, "mdi:thermometer"));
    if (p.brightness_floor) c.push(TCHIP(`floor ${Math.round(p.brightness_floor / 2.55)}%`, "mdi:brightness-5"));
    if (p.no_transition) c.push(TCHIP("no transition", "mdi:transition"));
    if (p.kelvin_offset) c.push(TCHIP(`white ${p.kelvin_offset > 0 ? "+" : ""}${p.kelvin_offset} K`, "mdi:tune-variant"));
    const g = ["r", "g", "b"].filter((k) => p[`gain_${k}`] != null && p[`gain_${k}`] !== 1);
    if (g.length) c.push(TCHIP(`tuned ${g.map((k) => `${k.toUpperCase()}×${p[`gain_${k}`]}`).join(" ")}`, "mdi:palette-outline"));
    const tl = [p.tol_brightness != null ? `${p.tol_brightness}%` : "", p.tol_xy != null ? `${p.tol_xy} xy` : "", p.tol_kelvin != null ? `${p.tol_kelvin} K` : ""].filter(Boolean);
    if (tl.length) c.push(TCHIP(`tolerance ${tl.join(", ")}`, "mdi:approximately-equal"));
    return c.join("") || TCHIP("defaults", "", "", "Sends like any light");
  },

  _renderFixtureProfiles(st) {
    const ps = st.fixture_profiles || [], d = this._fxdraft;
    const row = (p) => {
      if (d && d.id === p.id) return `<div class="fxedit">${this._renderProfileEditor(st)}</div>`;
      const m = p.match || {};
      const rule = [m.manufacturer ? TCHIP(esc(m.manufacturer), "mdi:factory") : "", m.model ? TCHIP(esc(m.model), "mdi:barcode") : "",
        m.device_type ? TCHIP(esc(m.device_type), "mdi:lightbulb-outline") : ""].filter(Boolean).join("") || TCHIP("picked by hand only", "mdi:hand-pointing-right", "", "No rule: only lights you pick it for");
      return `<div class="lrow2"><ha-icon class="lead-icon" icon="mdi:led-strip-variant"></ha-icon>
        <div class="linfo"><div class="lname">${esc(p.name)} <span class="tchip ${p.lights ? "link" : ""}">${p.lights} light${p.lights === 1 ? "" : "s"}</span></div>
          <div class="meta">${rule}</div><div class="meta">${this._propsChips(p.props || {})}</div></div>
        <span class="acticons">${ICON_BTN("x-edit", "mdi:pencil", "Edit", p.id)}${ICON_BTN("x-delete", "mdi:trash-can-outline", "Delete", p.id, "danger", `data-name="${esc(p.name)}"`)}</span></div>`;
    };
    const rows = (d && !d.id ? `<div class="fxedit">${this._renderProfileEditor(st)}</div>` : "") + ps.map(row).join("");
    return this._fold("fixtures", "Fixture Profiles", `<div class="listhead pad0"><button class="addbtn" data-act="x-new"><ha-icon icon="mdi:plus"></ha-icon>Fixture Profile</button><span class="grow"></span>
        ${ICON_BTN("x-import", "mdi:import", "Import Fixture Profiles")}${ICON_BTN("x-export", "mdi:export-variant", "Export every Fixture Profile", "", "", ps.length ? "" : "disabled")}</div>
      <div class="rowsbox">${rows || `<div class="pad muted">No Fixture Profiles.</div>`}</div>
      ${this._renderKinds(st)}`,
      { intro: `How a kind of controller wants to be driven: how a white is sent, the effect in its own command, its white range, the lowest level it
        lights at, no transition, colour tuning and how far it may sit from a scene. A light gets the profile whose rule fits its device most
        closely (a model before a manufacturer before a device type), or one you pick for it, and can still change single settings in Lights below.`,
        open: !!d, extra: `<span class="sub-n">· ${ps.length}</span>` });
  },

  /** The kinds of light found (from the device registry, and Zigbee2MQTT's device list): one row each, "Create profile". */
  _renderKinds(st) {
    const kinds = st.light_kinds || [], info = st.light_info || {}, ps = st.fixture_profiles || [];
    const todo = kinds.filter((k) => !k.covered), done = kinds.length - todo.length;
    const open = (this._kindsOpen ??= todo.length > 0);
    const row = (k, i) => {
      const z = k.z2m || {};
      const names = k.lights.map((e) => info[e]?.name || e);
      const meta = [TCHIP(`${k.lights.length} light${k.lights.length === 1 ? "" : "s"}`, "mdi:lightbulb-multiple-outline", "", names.join("\n")),
        k.device_type ? TCHIP(esc(k.device_type), "mdi:lightbulb-outline") : "",
        z.zigbee_model ? TCHIP(`Zigbee model ${esc(z.zigbee_model)}`, "mdi:zigbee", "", "What the device reports") : "",
        z.zigbee_manufacturer && z.zigbee_manufacturer !== z.vendor ? TCHIP(esc(z.zigbee_manufacturer), "mdi:factory", "", "The manufacturer the device reports (Zigbee2MQTT's definition says " + esc(z.vendor) + ")") : "",
        z.model ? TCHIP(`definition ${esc(z.model)}`, "mdi:book-open-variant", "mono", "Zigbee2MQTT's definition (vendor's model number)") : "",
        k.kelvin ? TCHIP(`${k.kelvin[0]}–${k.kelvin[1]} K reported`, "mdi:thermometer") : "",
        z.endpoints > 1 ? TCHIP(`${z.endpoints} channels`, "mdi:call-split") : "",
        !k.z2m && k.integration ? TCHIP(esc(k.integration), "mdi:puzzle-outline") : "",
        k.covered ? TCHIP(k.profiles.map((id) => esc((ps.find((p) => p.id === id) || {}).name || id)).join(", "), "mdi:link-variant", "good", "Covered by") : ""].filter(Boolean).join("");
      return `<div class="lrow2"><ha-icon class="lead-icon" icon="${k.z2m ? "mdi:zigbee" : "mdi:lightbulb-question-outline"}"></ha-icon>
        <div class="linfo"><div class="lname">${esc(k.name || k.model || k.manufacturer)}</div>
          <div class="sdesc">${esc(k.manufacturer)}${k.model ? ` · ${esc(k.model)}` : ""}</div><div class="meta">${meta}</div></div>
        <span class="acticons">${k.covered ? "" : `<button class="btn small accent" data-act="x-kind" data-i="${kinds.indexOf(k)}" title="Make a Fixture Profile with a rule for this manufacturer and model">Create profile</button>`}</span></div>`;
    };
    return `<div class="subfold"><button class="subhead" data-act="x-kinds" aria-expanded="${open}"><span class="chev ${open ? "open" : ""}" aria-hidden="true"></span>
        Lights found <span class="sub-n">· ${todo.length} without a profile${done ? `, ${done} with one` : ""}</span><span class="grow"></span></button>
      ${open ? `<div class="fold-intro">Every kind of light in Home Assistant, by manufacturer and model${st.z2m?.available ? ", with what Zigbee2MQTT knows of it" : ""}.
          <b>Create profile</b> makes one with a rule for that model, which covers all its lights; then set how it's driven.</div>
        ${todo.length > 1 ? `<div class="listhead pad1"><span class="grow"></span><button class="btn small" data-act="x-kind-all">Create a profile for each (${todo.length})</button></div>` : ""}
        <div class="rowsbox">${kinds.map(row).join("") || `<div class="pad muted">No lights with a manufacturer or model found.</div>`}</div>` : ""}</div>`;
  },

  _renderProfileEditor(st) {
    const d = this._fxdraft, p = d.props, m = d.match, info = st.light_info || {};
    const vals = (k) => [...new Set(Object.values(info).map((x) => x[k]).filter(Boolean))].sort();
    const dl = (id, list) => `<datalist id="${id}">${list.map((v) => `<option value="${esc(v)}"></option>`).join("")}</datalist>`;
    const covered = Object.entries(info).filter(([e, x]) => x.profile === d.id).map(([e]) => e);
    const num = (k, step, min, max, ph = "") => `<input type="number" data-xp="${k}" step="${step}" min="${min}" max="${max}" value="${p[k] ?? ""}" placeholder="${ph}">`;
    const gain = (c) => `<label class="nums">${c.toUpperCase()} <input type="range" min="0.5" max="1.5" step="0.01" data-xp="gain_${c}" value="${p[`gain_${c}`] ?? 1}"><span>${(p[`gain_${c}`] ?? 1).toFixed(2)}</span></label>`;
    const lightOpts = (sel, list) => Object.keys(info).filter((e) => !list || list.includes(e)).sort().map((e) => `<option value="${esc(e)}" ${e === sel ? "selected" : ""}>${esc(info[e].name)}</option>`).join("");
    const cal = this._cal || {};
    return `<div class="pad0 ghead"><input class="dname" data-xm="name" value="${esc(d.name)}" placeholder="Profile name"><span class="grow"></span>
        <span class="acticons"><button class="btn" data-act="x-cancel">Cancel</button><button class="btn save ${this._fxDirty() ? "accent" : "saved"}" data-act="x-save" ${this._fxDirty() ? "" : "disabled"}>${this._fxDirty() ? "Save" : "Saved"}</button></span></div>
      <div class="fxgrid">
        <div class="gsub">Covers lights whose device has <span class="muted">(empty = any; no rule at all = picked by hand only)</span></div>
        <label>Manufacturer <input data-xm="manufacturer" list="xm-man" value="${esc(m.manufacturer || "")}"></label>${dl("xm-man", vals("manufacturer"))}
        <label>Model <input data-xm="model" list="xm-mod" value="${esc(m.model || "")}"></label>${dl("xm-mod", vals("model"))}
        <label>Device type <select data-xm="device_type"><option value="">Any</option>${["RGBCCT", "RGBW", "RGB", "CCT", "Dimmer", "On/off"].map((t) => `<option ${m.device_type === t ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <div class="meta">${covered.length ? `<span class="chiplbl">Covers now</span>${covered.map((e) => TCHIP(esc(info[e].name), "mdi:lightbulb-outline", "", e)).join("")}` : `<span class="muted">Covers no lights now (save to see the lights a new rule covers).</span>`}</div>
        <div class="gsub">Sending</div>
        <label>White as <select data-xp="white">${WHITE_FORMATS.map(([v, l]) => `<option value="${v}" ${(p.white || "") === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="chk"><input type="checkbox" data-xp="effect_separate" ${p.effect_separate ? "checked" : ""}> Send an effect in its own command (colour first)</label>
        <label class="chk"><input type="checkbox" data-xp="no_transition" ${p.no_transition ? "checked" : ""}> No transition (for controllers that ignore it or flash with it)</label>
        <label>White range ${num("kelvin_min", 50, 1000, 10000, "min K")} – ${num("kelvin_max", 50, 1000, 10000, "max K")} <span class="muted">whites outside are clamped</span></label>
        <label>Lowest level ${num("brightness_floor", 1, 1, 254, "1–254")} <span class="muted">the level it first visibly lights at: 1 % is sent as this</span></label>
        <div class="gsub">Scene matching <span class="muted">(how far these lights may sit from a scene and still be in it; empty = the Scene Group's)</span></div>
        <label>Brightness ${num("tol_brightness", 0.5, 0.5, 25, "group's")} %</label>
        <label>Colour ${num("tol_xy", 0.001, 0.002, 0.2, "group's")} xy</label>
        <label>White ${num("tol_kelvin", 10, 10, 1000, "group's")} K</label>
        <div class="gsub">Colour tuning</div>
        <label>White shift ${num("kelvin_offset", 50, -3000, 3000, "0")} K</label>
        <div class="gains">${gain("r")}${gain("g")}${gain("b")}</div>
        <div class="gsub">Calibrate <span class="muted">(shows a colour on a reference light and on one of these lights, with the tuning above, without saving)</span></div>
        <label>Reference <select data-cal="ref"><option value="">Pick a light…</option>${lightOpts(cal.ref)}</select></label>
        <label>This profile's light <select data-cal="test"><option value="">Pick a light…</option>${lightOpts(cal.test, covered.length ? covered : null)}</select></label>
        <label>Colour <input type="color" data-cal="c" value="${cal.c || "#ffffff"}"> or white <input type="number" data-cal="k" min="2000" max="6500" step="100" value="${cal.k || ""}" placeholder="K"> at <input type="number" data-cal="b" min="1" max="100" value="${cal.b || 60}"> %</label>
        <div><button class="btn small accent" data-act="x-cal" ${cal.ref && cal.test ? "" : "disabled"}>Show on both</button> <label class="chk"><input type="checkbox" data-cal="live" ${cal.live ? "checked" : ""}> Update as I tune</label></div>
      </div>`;
  },
  _fxDirty() { return !!this._fxdraft && JSON.stringify(this._fxdraft) !== this._fxbase; },
  _fxSync() { const b = this._root?.querySelector('[data-act="x-save"]'); if (b) { const dirty = this._fxDirty(); b.className = `btn save ${dirty ? "accent" : "saved"}`; b.disabled = !dirty; b.textContent = dirty ? "Save" : "Saved"; } },
  _fxInput(t) {
    const d = this._fxdraft; if (!d) return;
    if (t.dataset.xm) { if (t.dataset.xm === "name") d.name = t.value; else d.match[t.dataset.xm] = t.value; }
    else if (t.dataset.xp) {
      const k = t.dataset.xp;
      if (t.type === "checkbox") { if (t.checked) d.props[k] = true; else delete d.props[k]; }
      else if (k === "white") { if (t.value) d.props.white = t.value; else delete d.props.white; }
      else if (t.value === "") delete d.props[k];
      else d.props[k] = Number(t.value);
      if (t.type === "range") { const sp = t.nextElementSibling; if (sp) sp.textContent = Number(t.value).toFixed(2); if (Number(t.value) === 1) delete d.props[k]; if (this._cal?.live) this._calShowSoon(); }
      else if (this._cal?.live && /^(kelvin_|brightness_floor)/.test(k)) this._calShowSoon();
    } else if (t.dataset.cal) {
      this._cal ||= {};
      const k = t.dataset.cal;
      this._cal[k] = t.type === "checkbox" ? t.checked : t.value;
      if (k === "c") this._cal.k = "";
      if (k === "ref" || k === "test") { this._render(); return; }
      if (this._cal.live) this._calShowSoon();
    }
    this._fxSync();
  },
  _calShowSoon() { clearTimeout(this._calT); this._calT = setTimeout(() => this._calShow(), 250); },
  _calShow() {
    const c = this._cal || {}; if (!c.ref || !c.test) return;
    const bri = Math.round(Math.max(1, Math.min(100, Number(c.b) || 60)) * 2.55);
    const value = c.k ? { brightness: bri, color_mode: "color_temp", color_temp_kelvin: Number(c.k) } : { brightness: bri, color_mode: "rgb", rgb_color: hexRgb(c.c || "#ffffff") || [255, 255, 255] };
    const props = { [c.test]: this._fxdraft.props };
    this._hass.callWS({ type: `${DOMAIN}/fixtures/preview`, lights: [...new Set([c.ref, c.test])], value, props }).catch((err) => { this._msg = { err: true, text: err?.message || String(err) }; this._render(); });
  },
  async _fxClick(act, b) {
    const id = b.dataset.group, ps = this._state.fixture_profiles || [];
    if (act === "x-new") { this._fxdraft = { id: null, name: "New profile", match: { manufacturer: "", model: "", device_type: "" }, props: {} }; this._fxbase = ""; this._cal = {}; this._render(); return; }
    if (act === "x-edit") { const p = ps.find((x) => x.id === id); this._fxdraft = clone({ id: p.id, name: p.name, match: { manufacturer: "", model: "", device_type: "", ...(p.match || {}) }, props: p.props || {} }); this._fxbase = JSON.stringify(this._fxdraft); this._cal = {}; this._render(); return; }
    if (act === "x-cancel") { if (this._fxDirty() && this._fxbase && !confirm("Discard your changes to this profile?")) return; this._fxdraft = null; this._render(); return; }
    if (act === "x-save") {
      const d = this._fxdraft;
      try { const r = await this._hass.callWS({ type: `${DOMAIN}/fixtures/save`, profile: { ...(d.id ? { id: d.id } : {}), name: d.name, match: d.match, props: d.props } }); this._state = r; d.id = r.saved_profile; this._fxbase = JSON.stringify(d); this._msg = null; }
      catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
      this._render(); return;
    }
    if (act === "x-cal") { this._calShow(); return; }
    if (act === "x-delete") { if (confirm(`Delete the Fixture Profile "${b.dataset.name}"? Its lights go back to the defaults (or another matching profile); their own settings stay.`)) this._send({ type: "fixtures/delete", data: { profile: id } }); return; }
    if (act === "x-kinds") { this._kindsOpen = !this._kindsOpen; this._render(); return; }
    if (act === "x-kind" || act === "x-kind-all") {
      const kinds = this._state.light_kinds || [];
      const pick = act === "x-kind" ? [kinds[Number(b.dataset.i)]].filter(Boolean) : kinds.filter((k) => !k.covered);
      if (act === "x-kind-all" && !confirm(`Make ${pick.length} Fixture Profiles, one per kind of light? Each starts with the defaults: set how it's driven after.`)) return;
      let n = 0, last = null;
      for (const k of pick) {
        try { last = await this._hass.callWS({ type: `${DOMAIN}/fixtures/save`, profile: { name: k.name || k.model, match: { manufacturer: k.manufacturer, model: k.model, device_type: "" }, props: {} } }); n++; }
        catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
      }
      if (last) {
        this._state = last;
        if (pick.length === 1) { const p = (last.fixture_profiles || []).find((x) => x.id === last.saved_profile); if (p) { this._fxdraft = clone({ id: p.id, name: p.name, match: { manufacturer: "", model: "", device_type: "", ...(p.match || {}) }, props: p.props || {} }); this._fxbase = JSON.stringify(this._fxdraft); this._cal = {}; } }
        this._msg = { text: n === 1 ? `Fixture Profile made: ${pick[0].name}. Set how it's driven, then Save.` : `${n} Fixture Profiles made.` };
      }
      this._render(); return;
    }
    if (act === "x-export") { this._dialog("Export Fixture Profiles", JSON.stringify({ type: "color_light_manager.fixture_profiles", version: 1, profiles: ps.map(({ lights, ...p }) => p) }, null, 2), { note: "Use Import on another Home Assistant." }); return; }
    if (act === "x-import") {
      const text = await this._dialog("Import Fixture Profiles", "", { importing: true, note: "Paste profiles as exported. One with the id of a profile you have replaces it." });
      if (!text?.trim()) return;
      let list; try { const j = JSON.parse(text); list = Array.isArray(j) ? j : j.profiles || (j.name ? [j] : null); if (!list?.length) throw new Error("no profiles in it"); }
      catch (err) { this._msg = { err: true, text: `Not imported: ${err.message || err}` }; this._render(); return; }
      let n = 0; for (const p of list) { try { await this._hass.callWS({ type: `${DOMAIN}/fixtures/save`, profile: p }); n++; } catch (_) { /* */ } }
      this._msg = { text: `Imported ${n} profile${n === 1 ? "" : "s"}.` }; this._reload();
    }
  },

  _renderLightList(st) {
    const info = st.light_info || {}, ps = st.fixture_profiles || [], last = st.last_colors || {};
    const pname = (id) => (ps.find((p) => p.id === id) || {}).name || id;
    const q = (this._lq || "").toLowerCase().split(/\s+/).filter(Boolean);
    const chips = this._lchips ||= new Set();
    const all = Object.keys(info).sort((a, b) => info[a].name.localeCompare(info[b].name));
    const areas = [...new Set(all.map((e) => info[e].area).filter(Boolean))].sort();
    const labels = [...new Set(all.flatMap((e) => info[e].labels || []))].sort();
    const selA = areas.filter((a) => chips.has(`a:${a}`)), selL = labels.filter((l) => chips.has(`l:${l}`));
    const shown = all.filter((e) => {
      const x = info[e];
      if (selA.length && !selA.includes(x.area)) return false;
      if (selL.length && !selL.some((l) => (x.labels || []).includes(l))) return false;
      return q.every((w) => `${e} ${x.name} ${x.manufacturer} ${x.model}`.toLowerCase().includes(w));
    });
    // Filters: only the ones picked show (or "All"); each list opens on its own so it doesn't fill the page
    const lf = this._lfold ||= new Set();
    const chip = (k, label) => `<button class="fchip ${chips.has(k) ? "on" : ""}" data-act="l-chip" data-v="${esc(k)}"><ha-icon icon="${k.startsWith("a:") ? "mdi:texture-box" : "mdi:label-outline"}"></ha-icon>${esc(label)}</button>`;
    const filt = (key, title, list, pre) => {
      if (!list.length) return "";
      const sel = list.filter((x) => chips.has(`${pre}${x}`)), op = lf.has(key);
      const summary = sel.length ? sel.map((x) => chip(`${pre}${x}`, x)).join("") + `<button class="fchip clear" data-act="l-all" data-v="${pre}" title="Every ${title.toLowerCase().replace(/s$/, "")}">All</button>`
        : `<button class="fchip on" data-act="l-fold" data-v="${key}" title="Pick ${title.toLowerCase()} to show only their lights">All</button>`;
      return `<div class="fsum"><button class="subhead small" data-act="l-fold" data-v="${key}" aria-expanded="${op}"><span class="chev ${op ? "open" : ""}" aria-hidden="true"></span>${title}
          <span class="sub-n">${list.length}</span></button><div class="fsel">${summary}</div></div>
        ${op ? `<div class="chiprow fopen">${list.map((x) => chip(`${pre}${x}`, x)).join("")}</div>` : ""}`;
    };
    const editing = this._ledit ||= new Set();
    const rows = shown.slice(0, 200).map((e) => {
      const x = info[e], o = x.overrides || {}, lc = last[e], open = editing.has(e);
      const prof = x.profile ? ps.find((p) => p.id === x.profile) : null, pp = (prof && prof.props) || {};
      const whiteFrom = o.white !== undefined ? "" : pp.white ? ` (${pp.white}, from ${esc(prof.name)})` : " (Kelvin)";
      const effFrom = o.effect_separate !== undefined ? "" : pp.effect_separate ? ` (separately, from ${esc(prof.name)})` : " (together)";
      const white = o.white !== undefined ? (o.white === "kelvin" ? "Kelvin" : o.white) : pp.white || "Kelvin";
      const effSep = o.effect_separate !== undefined ? o.effect_separate : !!pp.effect_separate;
      const own = (k) => o[k] !== undefined ? "link" : "";
      const meta = [TCHIP(esc(e), "", "mono"), x.manufacturer || x.model ? TCHIP(esc([x.manufacturer, x.model].filter(Boolean).join(" · ")), "mdi:factory") : "",
        x.device_type ? TCHIP(esc(x.device_type), "mdi:lightbulb-outline") : "", x.area ? TCHIP(esc(x.area), "mdi:texture-box") : ""].filter(Boolean).join("");
      const vals = [prof ? TCHIP(`${esc(prof.name)}${x.profile_how === "chosen" ? " ✎" : ""}`, "mdi:led-strip-variant", x.profile_how === "chosen" ? "link" : "", x.profile_how === "chosen" ? "Profile picked for this light" : "Profile by its rule")
          : TCHIP(x.profile_how === "none" ? "no profile" : "no profile matches", "mdi:led-strip-variant"),
        TCHIP(`white as ${esc(white)}`, "mdi:white-balance-sunny", own("white"), o.white !== undefined ? "This light's own setting" : "From its profile or the default"),
        TCHIP(`effect ${effSep ? "separately" : "together"}`, "mdi:auto-fix", own("effect_separate"), o.effect_separate !== undefined ? "This light's own setting" : "From its profile or the default")].join("");
      return `<div class="lrow3 light ${open ? "editing" : ""}">
        <span class="sw big" style="background:${lc ? targetCss(lc) : "transparent"}" title="${lc ? `Last colour, ${esc(day(lc.at))} ${esc(time(lc.at))}` : "No colour seen yet"}"></span>
        <div class="linfo"><div class="lname">${esc(x.name)}</div><div class="meta">${meta}</div><div class="meta">${vals}</div></div>
        <span class="acticons">${ICON_BTN("l-edit", open ? "mdi:chevron-up" : "mdi:pencil", open ? "Close" : "Change how it's driven", e, open ? "on" : "")}</span>
        ${open ? `<div class="lctl"><label class="nums">Profile <select data-lp="${esc(e)}"><option value="" ${x.profile_how !== "chosen" && x.profile_how !== "none" ? "selected" : ""}>Auto${x.profile_how === "rule" ? ` (${esc(pname(x.profile))})` : " (none matches)"}</option>
          ${ps.map((p) => `<option value="${esc(p.id)}" ${x.profile_how === "chosen" && x.profile === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}<option value="none" ${x.profile_how === "none" ? "selected" : ""}>None</option></select></label>
        <label class="nums" title="How this light's controller wants a white sent">White as <select data-lo="white" data-e="${esc(e)}"><option value="" ${o.white === undefined ? "selected" : ""}>Default${whiteFrom}</option>
          ${WHITE_FORMATS.map(([v, l]) => [v || "kelvin", v ? l : "Kelvin"]).map(([v, l]) => `<option value="${v}" ${o.white === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="nums" title="An effect in its own command, after the colour">Effect <select data-lo="effect_separate" data-e="${esc(e)}"><option value="" ${o.effect_separate === undefined ? "selected" : ""}>Default${effFrom}</option>
          <option value="1" ${o.effect_separate === true ? "selected" : ""}>Separately</option><option value="0" ${o.effect_separate === false ? "selected" : ""}>Together</option></select></label></div>` : ""}
      </div>`;
    }).join("");
    const set = Object.values(info).filter((x) => Object.keys(x.overrides || {}).length).length;
    return this._fold("lights", "Lights", `
        <div class="pad0"><input data-lf="q" value="${esc(this._lq || "")}" placeholder="Search lights, manufacturers, models"></div>
        ${filt("areas", "Areas", areas, "a:")}${filt("labels", "Labels", labels, "l:")}
        ${chips.size || q.length ? `<div class="chiprow"><span class="sub-n">${shown.length} of ${all.length} lights</span>${chips.size ? `<button class="fchip clear" data-act="l-chips-clear">Clear the filters</button>` : ""}</div>` : ""}
        <div class="rowsbox">${rows || `<div class="pad muted">No lights match.</div>`}${shown.length > 200 ? `<div class="pad muted">${shown.length - 200} more: search or pick an area to narrow.</div>` : ""}</div>`,
      { intro: `Each light's Fixture Profile and how it's driven, used for everything this integration sends (scenes, the card, automations and voice
        through its actions). A chip in the accent colour is the light's own setting; the others come from its profile or the default. The pencil
        changes them. The swatch is its last colour, the same on every device.`, extra: `<span class="sub-n">· ${all.length}${set ? `, ${set} with their own settings` : ""}</span>` });
  },
  _lightOverride(t) {
    const k = t.dataset.lo, e = t.dataset.e;
    const v = k === "white" ? (t.value || null) : t.value === "" ? null : t.value === "1";
    this._send({ type: "lights/override", data: { lights: [e], patch: { [k]: v } } });
  },
  _lightProfile(t) { this._send({ type: "fixtures/assign", data: { lights: [t.dataset.lp], profile: t.value || null } }); },

  // ---------------------------------------------------------------- Card Designs
  // A card design is a Color Light & Scene Card's whole layout and settings; dashboard cards point at one
  // (`design: <id>`) and keep only a few settings of their own (size, text and icon size, collapsed, title, icon).
  async _loadDesignCards() {
    this._dcardsAsked = true;
    try { const r = await this._hass.callWS({ type: `${DOMAIN}/designs/cards` }); this._state = r; this._dcards = r.design_cards; }
    catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
    if (!this._ddraft) this._render();
  },
  _renderDesigns(st) {
    const ds = st.designs || [], cards = this._dcards || [], scanned = !!this._dcards;
    const open = this._dopen ||= new Set();
    const crow = (c) => {
      const d = c.design && ds.find((x) => x.id === c.design);
      const status = c.pointer ? (c.pointer_ok ? TCHIP("points at it", "mdi:link-variant", "good") : TCHIP(`points at ${esc(c.pointer)}, which isn't there`, "mdi:link-variant-off", "warn"))
        : d ? TCHIP("inline: same as this design", "mdi:content-duplicate", "warn", "Its whole config is still on the dashboard. Move it to point at the design") : TCHIP("inline: not imported yet", "mdi:import", "warn");
      const meta = [TCHIP(`${esc(c.dashboard)}${c.view ? ` / ${esc(c.view)}` : ""}`, "mdi:view-dashboard-outline"), TCHIP(`${c.buttons} buttons`, "mdi:gesture-tap-button"),
        c.scene_group ? TCHIP(esc(c.scene_group), "mdi:lightbulb-group-outline", "mono") : "", c.type === "custom:color-light-manager-card" ? TCHIP("old card", "mdi:history") : "", status].filter(Boolean).join("");
      return `<div class="srow scene"><div class="sinfo"><div class="stitle">${esc(c.title || "Card")}</div><div class="meta">${meta}</div></div><div></div>
        <div class="acts">${c.pointer ? "" : `<button class="btn small ${d ? "accent" : ""}" data-act="dz-move" data-i="${cards.indexOf(c)}" title="Back up the dashboard, then replace this card by a pointer to its design">Move to the integration</button>`}</div></div>`;
    };
    const list = ds.map((d) => {
      const used = cards.filter((c) => c.pointer === d.id || (!c.pointer && c.design === d.id));
      const ptr = used.filter((c) => c.pointer).length, inl = used.length - ptr, isOpen = open.has(d.id) && used.length;
      const uses = !scanned ? TCHIP("checking dashboards…", "mdi:timer-sand")
        : used.length ? `<button class="tchip link" data-act="dz-uses" data-group="${esc(d.id)}" title="${isOpen ? "Hide" : "Show"} the cards"><ha-icon icon="mdi:${isOpen ? "chevron-up" : "chevron-down"}"></ha-icon>On ${used.length} card${used.length === 1 ? "" : "s"}</button>`
        : TCHIP("not on a dashboard yet", "mdi:view-dashboard-outline");
      const meta = [TCHIP(`design: ${esc(d.id)}`, "", "mono"), TCHIP(`${d.sections} sections`, "mdi:view-split-horizontal"), TCHIP(`${d.buttons} buttons`, "mdi:gesture-tap-button"),
        d.scene_group ? TCHIP(esc(d.scene_group), "mdi:lightbulb-group-outline", "mono", "Its Scene Group") : "", uses,
        inl ? TCHIP(`${inl} still inline`, "mdi:content-duplicate", "warn", "Cards with this design's config on the dashboard: Move them to point at it") : ""].filter(Boolean).join("");
      return `<div class="hc group"><div class="ghead"><ha-icon class="lead-icon" icon="mdi:view-dashboard-edit-outline"></ha-icon>
        <div class="gtext"><div class="gname">${esc(d.name)}</div><div class="meta">${meta}</div></div>
        <span class="acticons">
          ${ICON_BTN("dz-edit", "mdi:pencil", "Edit in the designer", d.id)}
          ${ICON_BTN("dz-dup", "mdi:content-copy", "Duplicate", d.id)}
          ${ICON_BTN("dz-rename", "mdi:rename-box", "Rename", d.id, "", `data-name="${esc(d.name)}"`)}
          ${ICON_BTN("dz-yaml", "mdi:code-braces", "The card YAML to point at it", d.id)}
          ${ICON_BTN("dz-export", "mdi:export-variant", "Export", d.id)}
          ${ICON_BTN("dz-delete", "mdi:trash-can-outline", "Delete", d.id, "danger", `data-name="${esc(d.name)}" data-used="${ptr}"`)}
        </span></div>
        ${isOpen ? `<div class="uses">${used.map(crow).join("")}</div>` : ""}</div>`;
    }).join("");
    // Unassigned: cards no design has yet (still inline, not imported), and cards pointing at a design that's gone
    const unassigned = cards.filter((c) => (!c.pointer && !c.design) || (c.pointer && !c.pointer_ok));
    const todo = unassigned.some((c) => !c.pointer);
    return `<div class="intro muted">A card design is a whole Color Light &amp; Scene Card: its sections, buttons, looks and Scene Group. A card
      on a dashboard points at one and keeps only its own size, text and icon size, start collapsed, title and icon, so one design can be on
      several dashboards and a change shows on all of them.</div>
      <div class="listhead"><button class="addbtn" data-act="dz-new"><ha-icon icon="mdi:plus"></ha-icon>Card design</button><span class="grow"></span>
        ${ICON_BTN("dz-import-json", "mdi:import", "Import designs (JSON)")}${ICON_BTN("dz-export-all", "mdi:export-variant", "Export every design", "", "", ds.length ? "" : "disabled")}</div>
      ${list || `<div class="hc"><div class="pad muted">No card designs yet.${todo ? " Import your cards from Unassigned cards below." : ""}</div></div>`}
      ${unassigned.length ? `<div class="hc"><div class="fold-title">Unassigned cards <span class="sub-n">· ${unassigned.length}</span><span class="grow"></span>
          ${todo ? `<button class="btn small accent" data-act="dz-import" title="Make a design of every card that keeps its whole config on the dashboard; cards that differ only in title, icon, size or starting collapsed share one">Import all cards</button>` : ""}</div>
        <div class="fold-intro muted">Cards on your dashboards that no design has yet, or whose design is gone. <b>Import</b> makes their designs; then
          <b>Move to the integration</b> (on the design) backs up the dashboard (in <code>color_light_manager_backups/</code>) and replaces the card by its
          pointer. Nothing changes on a dashboard until you move a card.</div>
        <div class="rowsbox">${unassigned.map(crow).join("")}</div></div>` : ""}
      ${this._fold("d-libs", "Style libraries", customElements.get(`${CARD_TAG}-editor`) ? `<div class="pad0" id="dz-libs"></div>` : (this._needEditor(), `<div class="pad muted">Loading the style editor…</div>`),
        { intro: `Frame Styles, Header Rules and Button Styles, shared by every card design (and by Easy Entity Styler). A design picks them in
          its Card Appearance and section settings.` })}`;
  },
  _designDirty() { return !!this._ddraft && JSON.stringify({ n: this._ddraft.name, c: this._ddraft.config }) !== this._ddraftBase; },
  _designSaveBtn() {
    const dirty = this._designDirty();
    return `<button class="btn save ${dirty ? "accent" : "saved"}" data-act="dz-save" ${dirty && !this._dbusy ? "" : "disabled"}><ha-icon icon="${dirty ? "mdi:content-save" : "mdi:check"}"></ha-icon>${this._dbusy ? "Saving…" : dirty ? "Save" : "Saved"}</button>`;
  },
  _syncDesignSave() { const b = this._root?.querySelector('[data-act="dz-save"]'); if (b) b.outerHTML = this._designSaveBtn(); },
  _renderDesigner(st) {
    const d = this._ddraft;
    const ready = !!customElements.get(`${CARD_TAG}-editor`);
    if (!ready) this._needEditor();
    return `<div class="hc"><div class="ghead"><ha-icon class="lead-icon" icon="mdi:view-dashboard-edit-outline"></ha-icon>
        <div class="gtext"><input class="dname" data-dz="name" value="${esc(d.name)}" placeholder="Design name">
          <div class="muted">${d.id ? `<code>design: ${esc(d.id)}</code>` : "New design"} · the preview is the real card</div></div>
        <span class="acticons"><button class="btn" data-act="dz-cancel">Cancel</button>${this._designSaveBtn()}</span></div></div>
      ${ready ? `<div class="designer"><div class="dz-ed" id="dz-editor"></div><div class="dz-pv"><div class="muted pvt">Preview</div><div id="dz-preview"></div></div></div>`
        : `<div class="hc"><div class="pad muted">Loading the designer…</div></div>`}`;
  },
  /** The card's editor (its own file, loaded by the card). The card itself comes with the page's loader. */
  _needEditor() {
    if (customElements.get(`${CARD_TAG}-editor`) || this._edLoading || this._edFailed) return;
    this._edLoading = (async () => {
      await Promise.race([customElements.whenDefined(CARD_TAG), new Promise((r) => setTimeout(r, 15000))]);
      const Card = customElements.get(CARD_TAG);
      if (Card?.loadEditor) await Card.loadEditor();
      if (!customElements.get(`${CARD_TAG}-editor`)) throw new Error("the card isn't loaded on this page: reload it");
    })().catch((err) => { this._edFailed = true; this._msg = { err: true, text: `The card's editor didn't load: ${err?.message || err}` }; })
      .finally(() => { this._edLoading = null; this._render(); });
  },
  _mountLibs() {
    const host = this._root.getElementById("dz-libs");
    if (!host || !customElements.get(`${CARD_TAG}-editor`)) return;
    if (!this._dLibs) {
      const ed = document.createElement(`${CARD_TAG}-editor`);
      ed._libOnly = true; ed._inDesigner = true;
      ed.addEventListener("config-changed", (e) => e.stopPropagation());   // the libraries save themselves
      ed.hass = this._hass; ed.setConfig({ type: `custom:${CARD_TAG}`, title: "Styles", sections: [], presets: [] });
      this._dLibs = ed;
    }
    host.appendChild(this._dLibs);
  },
  _mountDesigner() {
    const d = this._ddraft;
    if (!customElements.get(`${CARD_TAG}-editor`)) return;
    if (!this._dEditor) {
      const ed = document.createElement(`${CARD_TAG}-editor`);
      ed._inDesigner = true;
      ed.addEventListener("config-changed", (e) => {
        e.stopPropagation();
        const { type, ...cfg } = e.detail.config || {};
        this._ddraft.config = cfg;
        this._dPreview?.setConfig({ ...cfg, type: `custom:${CARD_TAG}` });
        this._syncDesignSave();
      });
      ed.hass = this._hass; ed.setConfig({ ...d.config, type: `custom:${CARD_TAG}` });
      const pv = document.createElement(CARD_TAG);
      pv.setConfig({ ...d.config, type: `custom:${CARD_TAG}` }); pv.hass = this._hass;
      this._dEditor = ed; this._dPreview = pv;
    }
    this._root.getElementById("dz-editor")?.appendChild(this._dEditor);
    this._root.getElementById("dz-preview")?.appendChild(this._dPreview);
  },
  async _designEdit(id) {
    try {
      const r = await this._hass.callWS({ type: `${DOMAIN}/designs/get`, design: id });
      this._state = r;
      this._ddraft = { id: r.design.id, name: r.design.name, config: r.design.config };
    } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; this._render(); return; }
    this._ddraftBase = JSON.stringify({ n: this._ddraft.name, c: this._ddraft.config });
    this._dEditor = null; this._dPreview = null; this._tab = "designs"; this._render();
  },
  async _designClick(act, b) {
    const id = b.dataset.group, ds = this._state.designs || [];
    if (act === "dz-uses") { this._dopen ||= new Set(); this._dopen.has(id) ? this._dopen.delete(id) : this._dopen.add(id); this._render(); return; }
    const call = async (type, data, ok) => {
      try { const r = await this._hass.callWS({ type: `${DOMAIN}/${type}`, ...data }); this._state = r; if (r.design_cards) this._dcards = r.design_cards; this._msg = ok ? { text: typeof ok === "function" ? ok(r) : ok } : null; return r; }
      catch (err) { this._msg = { err: true, text: err?.message || String(err) }; return null; }
      finally { this._render(); }
    };
    if (act === "dz-edit") { this._designEdit(id); return; }
    if (act === "dz-new") {
      this._ddraft = { id: null, name: "New card design", config: { title: "Lights", sections: [], presets: [] } };
      this._ddraftBase = ""; this._dEditor = null; this._dPreview = null; this._render(); return;
    }
    if (act === "dz-cancel") { if (this._designDirty() && !confirm("Discard your changes to this design?")) return; this._ddraft = null; this._dEditor = null; this._dPreview = null; this._render(); return; }
    if (act === "dz-save") {
      const d = this._ddraft; if (!d.name.trim()) { this._msg = { err: true, text: "Give the design a name." }; this._render(); return; }
      this._dbusy = true; this._syncDesignSave();
      try {
        const r = await this._hass.callWS({ type: `${DOMAIN}/designs/save`, design: { ...(d.id ? { id: d.id } : {}), name: d.name, config: d.config } });
        this._state = r; d.id = r.saved_design; this._ddraftBase = JSON.stringify({ n: d.name, c: d.config }); this._msg = null;
      } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
      this._dbusy = false; this._syncDesignSave(); return;
    }
    if (act === "dz-dup") { const n = prompt("Name of the copy:", `${(ds.find((x) => x.id === id) || {}).name || id} (copy)`); if (n) call("designs/duplicate", { design: id, name: n }, "Copied."); return; }
    if (act === "dz-rename") { const n = prompt("New name:", b.dataset.name); if (n && n.trim()) call("designs/rename", { design: id, name: n.trim() }); return; }
    if (act === "dz-delete") {
      const used = Number(b.dataset.used) || 0;
      if (!confirm(`Delete the card design "${b.dataset.name}"?${used ? `\n\n${used} dashboard card${used === 1 ? " points" : "s point"} at it: ${used === 1 ? "it" : "they"} will say "Card design not found".` : ""}`)) return;
      call("designs/delete", { design: id }); return;
    }
    if (act === "dz-yaml") {
      this._dialog("The card on a dashboard", `type: custom:${CARD_TAG}\ndesign: ${id}\n# optional, for this dashboard only:\n# scale: 1.2\n# text_scale: 1.1\n# icon_scale: 1\n# start_collapsed: true\n# title: Theater\n# icon: mdi:theater\n`,
        { note: "Paste this as a card (Add card → Manual), or pick the Color Light & Scene Card and choose the design." }); return;
    }
    if (act === "dz-export" || act === "dz-export-all") {
      const pick = act === "dz-export" ? [id] : ds.map((x) => x.id), out = [];
      for (const i of pick) { try { out.push((await this._hass.callWS({ type: `${DOMAIN}/designs/get`, design: i })).design); } catch (_) { /* */ } }
      this._dialog(act === "dz-export" ? "Export the design" : "Export every design", JSON.stringify({ type: DESIGN_EXPORT, version: 1, exported: new Date().toISOString().slice(0, 10),
        designs: out.map((d) => ({ id: d.id, name: d.name, config: d.config })) }, null, 2), { note: "Use Import on another Home Assistant, or later on this one. Styles from the shared libraries are referenced by name." });
      return;
    }
    if (act === "dz-import-json") {
      const text = await this._dialog("Import card designs", "", { importing: true, note: "Paste designs as exported. One with the id of a design you have replaces it only if you say so." });
      if (text == null || !text.trim()) return;
      let list;
      try { const data = JSON.parse(text); list = Array.isArray(data) ? data : data.type === DESIGN_EXPORT ? data.designs : data.config ? [data] : null; if (!list?.length) throw new Error("no designs in it"); }
      catch (err) { this._msg = { err: true, text: `Not imported: ${err.message || err}` }; this._render(); return; }
      const have = new Set(ds.map((x) => x.id));
      const clash = list.filter((x) => x.id && have.has(x.id));
      const replace = clash.length ? confirm(`${clash.map((x) => x.name || x.id).join(", ")} already exist${clash.length === 1 ? "s" : ""}.\n\nOK: replace. Cancel: import ${clash.length === 1 ? "it" : "them"} as new designs.`) : false;
      let n = 0;
      for (const x of list) { try { await this._hass.callWS({ type: `${DOMAIN}/designs/save`, design: { ...(x.id && (replace || !have.has(x.id)) ? { id: x.id } : {}), name: x.name || "Imported design", config: x.config || {} } }); n++; } catch (_) { /* */ } }
      this._msg = { text: `Imported ${n} design${n === 1 ? "" : "s"}.` }; this._reload(); this._loadDesignCards(); return;
    }
    if (act === "dz-import") { call("designs/import", {}, (r) => `Designs made: ${r.imported_designs.added.length}${r.imported_designs.matched.length ? `; cards that match one already: ${r.imported_designs.matched.length}` : ""}.`); return; }
    if (act === "dz-move") {
      const c = (this._dcards || [])[Number(b.dataset.i)]; if (!c) return;
      if (!confirm(`Move "${c.title || "Card"}" on ${c.dashboard}${c.view ? ` / ${c.view}` : ""} to the integration?\n\nThe dashboard is backed up first, then this card's YAML is replaced by a pointer to its design (imported now if it isn't yet). Its look doesn't change.`)) return;
      call("designs/move", { url: c.url || null, path: c.path, print: c.print }, (r) => `Moved: the card points at ${r.moved.design}. Backup: ${r.moved.backup}. Reload that dashboard to see it.`);
    }
  },

  // ---------------------------------------------------------------- Activity
  async _loadActivity() {
    if (this._actBusy) return;
    this._actBusy = true;
    try { const r = await this._hass.callWS({ type: `${DOMAIN}/activity/get` }); this._act = r.activity; this._actT = r.activity_targets; }
    catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
    this._actBusy = false;
    if (this._tab === "activity" && !this._root?.activeElement?.matches?.("input, select")) this._render();
  },
  _renderActivity(st) {
    const CAT = { error: ["Errors", "mdi:alert-circle-outline"], action: ["Actions", "mdi:gesture-tap"], info: ["Info", "mdi:information-outline"], drift: ["Drift", "mdi:approximately-equal"], trace: ["Trace", "mdi:magnify-scan"] };
    const all = this._act || [], t = this._actT || { log: {}, ha: {} };
    const chips = this._achips ||= new Set();
    const q = (this._aq || "").toLowerCase().split(/\s+/).filter(Boolean);
    const shown = all.filter((e) => (!chips.size || chips.has(e.cat)) && q.every((w) => `${e.what} ${e.detail || ""}`.toLowerCase().includes(w)));
    const n = (c) => all.filter((e) => e.cat === c).length;
    const rows = shown.slice(0, 300).map((e) => `<div class="arow ${e.cat}"><div class="when">${esc(time(e.at))}<div class="sdesc">${esc(day(e.at))}</div></div>
        <ha-icon class="aico" icon="${CAT[e.cat]?.[1] || "mdi:circle-small"}" title="${esc(CAT[e.cat]?.[0] || e.cat)}"></ha-icon>
        <div class="what"><div class="lname">${esc(e.what)}${e.count > 1 ? ` <span class="tchip">×${e.count}</span>` : ""}</div>${e.detail ? `<div class="sdesc">${esc(e.detail)}</div>` : ""}</div></div>`).join("");
    const grid = Object.entries(CAT).map(([c, [l, ic]]) => `<div class="tgrow"><span class="tglbl"><ha-icon icon="${ic}"></ha-icon>${l}</span>
        <label class="check"><input type="checkbox" data-atg="log:${c}" ${t.log?.[c] ? "checked" : ""}> This log</label>
        <label class="check"><input type="checkbox" data-atg="ha:${c}" ${t.ha?.[c] ? "checked" : ""}> Home Assistant's log</label></div>`).join("");
    return `<div class="intro">What Color Light & Scene Manager did (Actions), what it saw (Info: a Scene Group's scene changing, and why), what failed
        (Errors), and, when you turn it on, the detail to follow a problem (Trace: every check with its reasons, each command sent). Drift, when on, notes a light that's still in its
        scene but off its values (by how much, what share of its tolerance, its model and Fixture Profile), to find the lights that drift. The newest first; the
        last 500 are kept.</div>
      ${this._fold("act-where", "What's logged, where", `<div class="tgrid">${grid}</div>`, { intro: `Each kind can go to this log, to Home Assistant's log, or both. Trace is a lot: turn it on while you look into something. Drift is noted when a light's drift first shows and when it changes by a step.` })}
      <div class="hc"><div class="listhead pad1"><input data-aq="q" value="${esc(this._aq || "")}" placeholder="Search the log"><span class="grow"></span>
          ${ICON_BTN("a-copy", "mdi:content-copy", "Copy what's shown")}${ICON_BTN("a-clear", "mdi:trash-can-outline", "Clear the log", "", "danger", all.length ? "" : "disabled")}</div>
        <div class="chiprow pad1">${Object.entries(CAT).map(([c, [l, ic]]) => `<button class="fchip ${chips.has(c) ? "on" : ""}" data-act="a-chip" data-v="${c}"><ha-icon icon="${ic}"></ha-icon>${l} <span class="n">${n(c)}</span></button>`).join("")}
          ${chips.size ? `<button class="fchip clear" data-act="a-chips-clear">All</button>` : ""}</div>
        <div class="rowsbox">${rows || `<div class="pad muted">${this._act ? (all.length ? "Nothing matches." : "Nothing logged yet.") : "Loading…"}</div>`}${shown.length > 300 ? `<div class="pad muted">${shown.length - 300} more: search or pick a kind.</div>` : ""}</div></div>`;
  },
  async _actClick(act, b) {
    if (act === "a-chip") { const v = b.dataset.v; this._achips ||= new Set(); this._achips.has(v) ? this._achips.delete(v) : this._achips.add(v); this._render(); return; }
    if (act === "a-chips-clear") { this._achips = new Set(); this._render(); return; }
    if (act === "a-clear") { if (!confirm("Clear the Activity log?")) return; const r = await this._hass.callWS({ type: `${DOMAIN}/activity/clear` }); this._act = r.activity; this._render(); return; }
    if (act === "a-copy") {
      const chips = this._achips || new Set(), q = (this._aq || "").toLowerCase().split(/\s+/).filter(Boolean);
      const text = (this._act || []).filter((e) => (!chips.size || chips.has(e.cat)) && q.every((w) => `${e.what} ${e.detail || ""}`.toLowerCase().includes(w)))
        .map((e) => `${e.at}  ${e.cat.toUpperCase().padEnd(6)} ${e.what}${e.count > 1 ? ` (×${e.count})` : ""}${e.detail ? `\n    ${e.detail}` : ""}`).join("\n");
      this._dialog("The Activity log", text || "(empty)", { note: `Color Light & Scene Manager v${this._state?.version || ""}` });
    }
  },
  async _actTarget(t) {
    const [where, cat] = t.dataset.atg.split(":");
    try { const r = await this._hass.callWS({ type: `${DOMAIN}/activity/targets`, targets: { [where]: { [cat]: t.checked } } }); this._actT = r.activity_targets; this._act = r.activity; }
    catch (err) { this._msg = { err: true, text: err?.message || String(err) }; }
    this._render();
  },

  // ---------------------------------------------------------------- Lights: the palette (Color Entities)
  // Color Entities (color.* from the Color helper; legacy input_color.*) are the shared colours: a card button linked
  // to one, and a Scene Builder scene that uses one, follow it. Made here through the helper's own config flow, the
  // way Home Assistant's Helpers page does; deleted with its config entry.
  _paletteUse(st) {
    const use = {};
    for (const c of st.cards || []) for (const e of c.color_entities || []) (use[e] ||= []).push(`${c.title || "card"} (${c.dashboard})`);
    for (const sc of st.built || []) for (const t of Object.values(sc.lights || {})) if (t.color_entity) (use[t.color_entity] ||= []).push(`scene ${sc.name}`);
    for (const k of Object.keys(use)) use[k] = [...new Set(use[k])];
    return use;
  },
  _renderPalette(st) {
    const pal = st.palette || [], use = this._paletteUse(st);
    const rows = pal.map((p) => {
      const v = p.value || {}, white = v.color_temp_kelvin != null;
      const col = white ? hex(kelvinRgb(v.color_temp_kelvin)) : hex(v.rgb_color || (v.xy_color ? xyRgb(...v.xy_color) : v.hs_color ? hsRgb(...v.hs_color) : [255, 255, 255]));
      const bri = v.brightness != null ? Math.round(v.brightness / 2.55) : "";
      const u = use[p.entity_id] || [];
      return `<div class="lrow2">
        <span class="sw big" style="background:${targetCss({ state: "on", ...v })}"></span>
        <div class="linfo"><div class="lname">${esc(p.name)}</div><div class="sdesc"><code>${esc(p.entity_id)}</code>${u.length ? ` · used by ${u.map(esc).join(", ")}` : ""}</div></div>
        <label class="nums" title="Colour">${white ? `<input type="number" min="1000" max="10000" step="50" data-pe="k" data-e="${esc(p.entity_id)}" value="${v.color_temp_kelvin}"> K`
          : `<input type="color" data-pe="c" data-e="${esc(p.entity_id)}" value="${col}">`}</label>
        <label class="nums" title="Brightness stored on the entity (blank = none)"><input type="number" min="1" max="100" data-pe="b" data-e="${esc(p.entity_id)}" value="${bri}" placeholder="—"> %</label>
        <span class="acticons">${ICON_BTN("p-mode", white ? "mdi:palette" : "mdi:white-balance-sunny", white ? "Make it a colour" : "Make it a white", p.entity_id, "", `data-e="${esc(p.entity_id)}"`)}
          ${ICON_BTN("p-delete", "mdi:trash-can-outline", "Delete", p.entity_id, "danger", `data-e="${esc(p.entity_id)}" data-name="${esc(p.name)}" data-used="${u.length}"`)}</span></div>`;
    }).join("");
    const colorOk = (this._hass?.config?.components || []).some((c) => c === "color" || c === "input_color");
    return this._fold("palette", "Palette (Color Entities)", `
        <div class="listhead pad0"><input data-pn="name" placeholder="New colour's name (e.g. Theater Golden)" value="${esc(this._pname || "")}">
          <input type="color" data-pn="c" value="#ffb347"><button class="addbtn" data-act="p-add" ${colorOk ? "" : "disabled"}><ha-icon icon="mdi:plus"></ha-icon>Colour</button></div>
        <div class="rowsbox">${rows || `<div class="pad muted">No Color Entities yet.</div>`}</div>`,
      { intro: `Shared colours: a card button linked to one, and a scene here that uses one, follow it. Change a colour
          here and every linked button changes with it.${colorOk ? "" : ` <b>The Color helper isn't installed</b>, so new ones can't be made here.`}`,
        extra: `<span class="sub-n">· ${pal.length}</span>` });
  },
  async _paletteSet(id, patch) {
    const v = ((this._state.palette || []).find((p) => p.entity_id === id) || {}).value || {};
    const data = { entity_id: id };
    if (patch.rgb_color) data.rgb_color = patch.rgb_color;
    else if (patch.color_temp_kelvin != null) data.color_temp_kelvin = patch.color_temp_kelvin;
    else if (v.color_temp_kelvin != null) data.color_temp_kelvin = v.color_temp_kelvin;
    else for (const k of ["xy_color", "hs_color", "rgb_color"]) if (v[k]) { data[k] = v[k]; break; }
    if (!data.rgb_color && !data.color_temp_kelvin && !data.xy_color && !data.hs_color) data.rgb_color = [255, 255, 255];
    const bri = "brightness" in patch ? patch.brightness : v.brightness;
    if (bri != null) data.brightness = bri;
    try { await this._hass.callService(id.split(".")[0], "set_color", data); this._msg = null; }
    catch (err) { this._msg = { err: true, text: `${id}: ${err?.message || err}` }; }
    setTimeout(() => this._reload(), 400);
  },
  _paletteEdit(t) {
    const id = t.dataset.e;
    if (t.dataset.pe === "c") { const rgb = hexRgb(t.value); if (rgb) this._paletteSet(id, { rgb_color: rgb }); }
    else if (t.dataset.pe === "k") { const k = Number(t.value); if (k >= 1000) this._paletteSet(id, { color_temp_kelvin: k }); }
    else if (t.dataset.pe === "b") { const n = t.value === "" ? null : Math.max(1, Math.min(100, Number(t.value))); this._paletteSet(id, { brightness: n == null ? null : Math.round(n * 2.55) }); }
  },
  async _paletteClick(act, b) {
    const id = b.dataset.e;
    if (act === "p-mode") {
      const v = ((this._state.palette || []).find((p) => p.entity_id === id) || {}).value || {};
      this._paletteSet(id, v.color_temp_kelvin != null ? { rgb_color: kelvinRgb(v.color_temp_kelvin).map(clamp255) } : { color_temp_kelvin: 2700 });
      return;
    }
    if (act === "p-delete") {
      const used = Number(b.dataset.used) || 0;
      if (!confirm(`Delete the colour "${b.dataset.name}" (${id})?${used ? ` It's used by ${used} card${used === 1 ? "" : "s"} or scene${used === 1 ? "" : "s"}: their buttons keep the last colour they had.` : ""}`)) return;
      try { await this._deleteColor(id); this._msg = { text: `Deleted ${id}.` }; } catch (err) { this._msg = { err: true, text: `${id} not deleted: ${err?.message || err}` }; }
      setTimeout(() => this._reload(), 600); this._render(); return;
    }
    if (act === "p-add") {
      const name = (this._root.querySelector('[data-pn="name"]')?.value || "").trim();
      const rgb = hexRgb(this._root.querySelector('[data-pn="c"]')?.value) || [255, 179, 71];
      if (!name) { this._msg = { err: true, text: "Give the new colour a name." }; this._render(); return; }
      this._msg = { text: `Making ${name}…` }; this._render();
      try { const eid = await this._createColor(name, rgb); this._pname = ""; this._msg = { text: `Made ${eid || name}.` }; }
      catch (err) { this._msg = { err: true, text: `${name} not made: ${err?.message || err}` }; }
      setTimeout(() => this._reload(), 600); this._render();
    }
  },
  // A favorite becomes a Color Entity in the Palette (its colour or white, and its brightness); then, if you say so,
  // the favorite goes.
  async _favToColor(id) {
    const f = (this._state.favorites || []).find((x) => x.id === id);
    if (!f) return;
    const v = f.value || {};
    const k = v.color_temp_kelvin ?? v.color_kelvin;
    const name = (prompt("Name of the new Color Entity:", f.name || "") || "").trim();
    if (!name) return;
    const rgb = v.rgb_color || (k != null ? kelvinRgb(k).map(clamp255) : v.xy_color ? xyRgb(...v.xy_color).map(clamp255) : v.hs_color ? hsRgb(...v.hs_color).map(clamp255) : [255, 255, 255]);
    this._msg = { text: `Making ${name}…` }; this._render();
    try {
      const eid = await this._createColor(name, rgb);
      if (eid && (k != null || v.xy_color || v.hs_color || v.brightness != null)) {
        const data = { entity_id: eid, ...(k != null ? { color_temp_kelvin: Math.round(k) } : v.xy_color ? { xy_color: v.xy_color } : v.hs_color ? { hs_color: v.hs_color } : { rgb_color: rgb }),
          ...(v.brightness != null ? { brightness: v.brightness } : {}) };
        await this._hass.callService(eid.split(".")[0], "set_color", data).catch(() => {});
      }
      this._msg = { text: `Made ${eid || name} in the Palette.` };
      if (confirm(`${eid || name} is in the Palette. Remove the favorite "${f.name}"?`)) { this._send({ type: "favorites/delete", data: { favorite: id } }); return; }
    } catch (err) { this._msg = { err: true, text: `${name} not made: ${err?.message || err}` }; }
    setTimeout(() => this._reload(), 600); this._render();
  },
  // The Color helper's config flow (Settings → Helpers → Color does the same): name + "chromatic", then the colour.
  async _createColor(name, rgb) {
    const h = this._hass, before = new Set(Object.keys(h.states));
    let lastErr = null;
    for (const handler of ["color", "input_color"]) {
      let flow = null;
      try {
        flow = await h.callApi("POST", "config/config_entries/flow", { handler, show_advanced_options: false });
        let r = await h.callApi("POST", `config/config_entries/flow/${flow.flow_id}`, { name, initial_mode: "chromatic" });
        if (r?.type === "form" && !Object.keys(r.errors || {}).length) r = await h.callApi("POST", `config/config_entries/flow/${flow.flow_id}`, { initial_color: rgb.every((x) => x === 0) ? [255, 0, 0] : rgb });
        if (r?.type !== "create_entry") throw new Error(r?.type === "abort" ? r.reason : `step ${r?.step_id}: ${JSON.stringify(r?.errors || {})}`);
        for (let i = 0; i < 30; i++) {
          const ids = Object.keys(this._hass.states).filter((x) => !before.has(x) && /^(color|input_color)\./.test(x));
          if (ids.length) return ids[0];
          await new Promise((res) => setTimeout(res, 200));
        }
        return null;
      } catch (err) {
        lastErr = err;
        if (flow?.flow_id) h.callApi("DELETE", `config/config_entries/flow/${flow.flow_id}`).catch(() => {});
      }
    }
    throw lastErr || new Error("the Color helper isn't installed");
  },
  // Its config entry when it has one (that removes the entity), then the registry entry left behind.
  async _deleteColor(id) {
    const h = this._hass;
    const reg = await h.callWS({ type: "config/entity_registry/get", entity_id: id }).catch(() => null);
    if (reg?.config_entry_id) await h.callWS({ type: "config_entries/remove", entry_id: reg.config_entry_id }).catch(() => {});
    await h.callWS({ type: "config/entity_registry/remove", entity_id: id }).catch((err) => { if (!reg?.config_entry_id) throw err; });
  },

  // ---------------------------------------------------------------- Scenes: Home Assistant's own scenes
  _renderHaScenes(st) {
    const list = st.ha_scenes || [];
    if (!list.length) return "";
    const rows = list.map((sc) => `<div class="srow scene"><div class="sinfo"><div class="stitle">${esc(sc.name)}</div>
        <div class="sdesc"><code>${esc(sc.entity_id)}</code> · ${sc.lights} light${sc.lights === 1 ? "" : "s"}${sc.others ? ` · ${sc.others} other entit${sc.others === 1 ? "y" : "ies"} (not copied)` : ""}</div></div>
        <div class="acts">${sc.lights ? `<button class="btn small" data-act="s-from-yaml" data-e="${esc(sc.entity_id)}" title="Open a new Scene Builder scene with these lights and values">Copy into the Scene Builder</button>` : ""}</div></div>`).join("");
    return `<div class="hc"><div class="fold-title">Home Assistant scenes</div>
      <div class="fold-intro muted">Scenes in <code>${esc(st.scenes_file || "scenes.yaml")}</code> (Home Assistant's scene editor; the old card's Scene Manager
        wrote these too). They work as they are, in Scene Groups and on buttons. Copy one into the Scene Builder to have its Zigbee2MQTT
        lights change together; the original stays until you delete it in Settings → Scenes.</div>
      <div class="rowsbox">${rows}</div></div>`;
  },
  async _sceneFromYaml(eid) {
    try {
      const r = await this._hass.callWS({ type: `${DOMAIN}/scenes/from_yaml`, entity_id: eid });
      this._state = r;
      this._sdraft = { name: r.draft.name, icon: r.draft.icon || "", lights: r.draft.lights };
      this._sdraftBase = null; this._msg = r.draft.skipped.length ? { text: `Not copied (not lights): ${r.draft.skipped.join(", ")}` } : null;
      this._scenePlan();
    } catch (err) { this._msg = { err: true, text: err?.message || String(err) }; this._render(); }
  },

  // What's left to do on the Learn tab (its border shows while there's any).
  _learnTodo(st) {
    if (!st || st.error) return 0;
    const scenes = st.scenes || [];
    return scenes.filter((x) => !x.learned).length + (scenes.some((x) => x.copy_entity_id) ? 1 : 0);
  },

  _lightsFilter(t) {
    this._lq = t.value;
    clearTimeout(this._lqT);
    this._lqT = setTimeout(() => { this._render(); const i = this._root.querySelector('[data-lf="q"]'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 200);
  },

  _favRename(t) { this._send({ type: "favorites/update", data: { favorite: t.dataset.fn, patch: { name: t.value } } }); },

  _lightsClick(act, b) {
    const id = b.dataset.group, favs = (this._state.favorites || []).map((f) => f.id);
    if (act === "f-add") {
      const rgb = hexRgb(this._root.querySelector('[data-fadd="c"]')?.value) || [255, 179, 71];
      this._send({ type: "favorites/add", data: { name: hex(rgb), value: { rgb_color: rgb } } }); return;
    }
    if (act === "f-delete") { this._send({ type: "favorites/delete", data: { favorite: id } }); return; }
    if (act === "f-make") { this._favToColor(id); return; }
    const i = favs.indexOf(id);
    if (act === "f-up" && i > 0) { [favs[i - 1], favs[i]] = [favs[i], favs[i - 1]]; this._send({ type: "favorites/order", data: { ids: favs } }); }
    if (act === "f-down" && i >= 0 && i < favs.length - 1) { [favs[i + 1], favs[i]] = [favs[i], favs[i + 1]]; this._send({ type: "favorites/order", data: { ids: favs } }); }
  },
});

if (!customElements.get("color-light-manager-panel")) customElements.define("color-light-manager-panel", ColorLightManagerPanel);
