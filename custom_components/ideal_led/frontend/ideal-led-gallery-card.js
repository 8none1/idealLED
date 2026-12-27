/* Gallery card for the 20 x 20 iDeal LED lights: moving effects, own effects, night light, presets.
 *
 *   type: custom:ideal-led-gallery-card
 *   entity: light.my_curtain
 *   title: Curtain      # optional
 *
 * Talks to gallery_api.py over the websocket.  No build step, no dependencies.
 */
const TIMES = [
  [null, "Auto"], [15, "15 s"], [30, "30 s"], [60, "1 min"], [300, "5 min"], [600, "10 min"], [1800, "30 min"],
];
const TABS = [["gallery", "Gallery"], ["patterns", "Patterns"], ["own", "Own"], ["night", "Night"], ["presets", "Presets"]];
const MAX_GIF = 2500000;

const isOwn = (item) => item.startsWith("my:");
// "my:spiral.ice": drawn on demand, so not in the library
const isPattern = (item) => isOwn(item) && item.includes(".");
const timeName = (seconds) => {
  const known = TIMES.find(([value]) => value === (seconds || null));
  return known ? known[1] : seconds % 60 ? `${seconds} s` : `${seconds / 60} min`;
};
const effects = (n) => `${n} effect${n === 1 ? "" : "s"}`;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key in node && key !== "style") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const STYLE = `
  :host { display: block; }
  ha-card { padding: 12px; overflow: hidden; }
  .title { font-size: 1.1em; font-weight: 500; margin: 0 4px 10px; }
  .tabs, .times, .actions { display: flex; flex-wrap: wrap; gap: 6px; }
  .tabs { margin-bottom: 10px; }
  button, .file {
    font: inherit; color: var(--primary-text-color); cursor: pointer; border: 0; border-radius: 18px;
    background: var(--secondary-background-color); padding: 8px 14px; min-height: 36px; box-sizing: border-box;
  }
  button:disabled { opacity: .4; cursor: default; }
  button:focus-visible, .file:focus-within, input:focus-visible {
    outline: 2px solid var(--primary-color); outline-offset: 2px;
  }
  .tabs button { flex: 1 1 auto; }
  button.on, button.main { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .palettes { display: flex; gap: 6px; overflow-x: auto; padding: 4px 4px 10px; }
  .palettes button { flex: none; padding: 5px 11px; font-size: .9em; }
  .palettes .colours { display: flex; height: 6px; border-radius: 3px; overflow: hidden; margin-top: 4px; }
  .palettes .colours span { flex: 1; }
  .grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(84px, 1fr)); gap: 8px;
    max-height: 440px; overflow-y: auto; padding: 4px;
  }
  .cell { position: relative; }
  button.tile {
    position: relative; padding: 0; border-radius: 10px; background: #000; overflow: hidden; display: block; width: 100%;
  }
  .tile img, .tile .none { display: block; width: 100%; aspect-ratio: 1; image-rendering: pixelated; }
  .tile .none { display: grid; place-items: center; color: #aaa; }
  .tile .name {
    display: block; font-size: .8em; padding: 4px 6px 6px; color: #ddd;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .tile[aria-pressed="true"] { box-shadow: 0 0 0 3px var(--primary-color); }
  .tile .order, .tile .now { position: absolute; top: 5px; font-size: .75em; color: #fff; }
  .tile .order {
    left: 5px; min-width: 22px; height: 22px; border-radius: 11px; padding: 0 5px; box-sizing: border-box;
    background: var(--primary-color); font-weight: 600; display: grid; place-items: center;
  }
  .tile .now { right: 5px; border-radius: 9px; padding: 3px 6px; background: #2e7d32; }
  button.remove {
    position: absolute; right: 4px; bottom: 30px; padding: 0; width: 30px; min-height: 30px;
    background: rgba(0, 0, 0, .7); color: #fff;
  }
  .row { display: flex; align-items: center; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
  .label, .count, .small { color: var(--secondary-text-color); }
  .count { flex: 1 1 auto; }
  .small { font-size: .85em; }
  .times button { padding: 6px 11px; }
  input[type="number"], input[type="text"] {
    font: inherit; color: var(--primary-text-color); background: var(--secondary-background-color);
    border: 1px solid var(--divider-color); border-radius: 8px; padding: 7px 9px; box-sizing: border-box; min-width: 0;
  }
  input[type="number"] { width: 74px; }
  input[type="text"], input[type="range"] { flex: 1 1 140px; }
  input[type="range"] { accent-color: var(--primary-color); }
  input[type="file"] { position: absolute; width: 1px; height: 1px; opacity: 0; }
  .file { position: relative; display: inline-flex; align-items: center; }
  .bar { height: 6px; border-radius: 3px; background: var(--secondary-background-color); margin-top: 12px; overflow: hidden; }
  .bar div { height: 100%; background: var(--primary-color); transition: width .4s; }
  .note { margin: 10px 4px 0; min-height: 1.3em; color: var(--secondary-text-color); font-size: .9em; }
  .note.error { color: var(--error-color); }
  .preset { display: flex; align-items: center; gap: 8px; padding: 8px 4px; border-bottom: 1px solid var(--divider-color); }
  .preset .about { flex: 1 1 auto; min-width: 0; }
  .preset .about div:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .preset .strip { display: flex; gap: 3px; margin-top: 4px; overflow: hidden; }
  .preset .strip img { width: 26px; height: 26px; image-rendering: pixelated; border-radius: 4px; background: #000; flex: none; }
`;

class IdealLedGalleryCard extends HTMLElement {
  setConfig(config) {
    if (!config.entity || !config.entity.startsWith("light.")) throw new Error("Set entity: light.…");
    this._config = config;
    this._tab = this._tab || "gallery";
    this._pick = { gallery: { items: [], interval: null }, night: { items: [], interval: 600 } };
    // What the user changed and has not shown yet: the state must not undo it
    this._touched = {};
    this._effects = new Map();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._stop();
    this._state = null;
    this._draw();
    this._start();
  }

  set hass(hass) {
    this._hass = hass;
    this._start();
  }

  connectedCallback() { this._start(); }
  disconnectedCallback() { this._stop(); }
  getCardSize() { return 9; }
  getGridOptions() { return { columns: 12, min_columns: 6 }; }

  static getStubConfig(hass) {
    const entity = Object.keys(hass.states).find((id) => hass.states[id].attributes.effect_list?.includes("Gallery"));
    return { entity: entity || "light.my_curtain" };
  }

  // -- connection ----------------------------------------------------------

  async _start() {
    if (this._running || !this._hass || !this._config || !this.isConnected) return;
    const run = {};
    this._running = run;
    try {
      const unsubscribe = await this._hass.connection.subscribeMessage(
        (state) => { if (this._running === run) this._update(state); },
        { type: "ideal_led/gallery/subscribe", entity_id: this._config.entity },
      );
      if (this._running === run) run.unsubscribe = unsubscribe;
      else unsubscribe();
    } catch (err) {
      if (this._running !== run) return;
      this._error = err?.message || String(err);
      this._draw();
      run.timer = setTimeout(() => { this._stop(); this._start(); }, 15000);
    }
  }

  _stop() {
    const run = this._running;
    this._running = null;
    if (run?.unsubscribe) run.unsubscribe();
    if (run?.timer) clearTimeout(run.timer);
  }

  _send(kind, data = {}) {
    return this._hass.connection.sendMessagePromise({
      type: `ideal_led/gallery/${kind}`, entity_id: this._config.entity, ...data,
    });
  }

  async _update(state) {
    const before = this._state;
    this._state = state;
    for (const mode of ["gallery", "night"]) {
      const show = state.shows[mode];
      if (show && !this._touched[mode]) this._pick[mode] = { items: [...show.items], interval: show.interval };
    }
    if (!before || state.library_version !== before.library_version) {
      try {
        this._library = await this._send("library");
      } catch (err) {
        this._error = err?.message || String(err);
        this._draw();
        return;
      }
      const { builtin, own } = this._library;
      this._effects = new Map([...builtin, ...own].map((effect) => [effect.item, effect]));
      for (const pick of Object.values(this._pick)) {
        pick.items = pick.items.filter((item) => isPattern(item) || this._effects.has(item));
      }
      this._patterns = this._patterns || {};
      this._palette = this._palette || this._library.palettes[0].key;
      this._error = null;
      this._draw();
    } else if (this._tab === "presets" && JSON.stringify(state.presets) !== JSON.stringify(before.presets)) {
      this._draw();
    } else {
      this._refresh();
    }
  }

  /** Run a command: buttons wait for it, its error is shown. */
  async _do(work) {
    this._error = null;
    this._busy = true;
    this._refresh();
    try {
      await work();
    } catch (err) {
      this._error = err?.message || String(err);
    }
    this._busy = false;
    this._refresh();
  }

  // -- choosing ------------------------------------------------------------

  get _mode() { return this._tab === "night" ? "night" : "gallery"; }
  get _chosen() { return this._pick[this._mode]; }

  _change(change) {
    this._touched[this._mode] = true;
    this._error = null;
    Object.assign(this._chosen, change);
    this._refresh();
  }

  _toggle(item) {
    const { items } = this._chosen;
    this._change({ items: items.includes(item) ? items.filter((other) => other !== item) : [...items, item] });
  }

  /** Why the choice can't be shown, or null. */
  _problem() {
    const { items, interval } = this._chosen;
    if (!items.length) return "Tap the effects to show";
    if (items.length === 1) return null;
    const own = items.some(isOwn);
    if (!interval) return own ? "Auto does not work with patterns and own effects: choose a time of 1 min or more" : null;
    const least = own ? this._state.min_interval_own : this._state.min_interval;
    return interval < least ? `These effects need at least ${timeName(least)} each` : null;
  }

  _play(mode, show, brightness) {
    return this._do(async () => {
      const message = { mode, items: show.items, interval: show.interval || null, preset: show.preset || null };
      if (brightness) message.brightness = brightness;
      this._touched[mode] = false;
      try {
        await this._send("play", message);
      } catch (err) {
        this._touched[mode] = true;
        throw err;
      }
    });
  }

  // -- drawing -------------------------------------------------------------

  _draw() {
    const card = el("ha-card");
    this._parts = null;
    if (this._config.title) card.append(el("div", { class: "title" }, this._config.title));
    if (!this._state || !this._library) {
      card.append(el("div", { class: this._error ? "note error" : "note" }, this._error || "Loading…"));
    } else if (!this._state.supported) {
      card.append(el("div", { class: "note" }, "The gallery needs a 20 x 20 curtain or tree, or the light has not been heard yet."));
    } else {
      this._parts = {};
      card.append(el("div", { class: "tabs", role: "tablist" }, ...TABS.map(([tab, name]) => el("button", {
        class: tab === this._tab ? "on" : "", role: "tab", "aria-selected": String(tab === this._tab),
        onclick: () => {
          this._tab = tab;
          this._error = null;
          if (tab === "patterns") this._loadPatterns(this._palette);
          else this._draw();
        },
      }, name))));
      if (this._tab === "presets") card.append(this._drawPresets());
      else {
        if (this._tab === "patterns") card.append(this._drawPalettes());
        card.append(this._drawGrid(), ...this._drawControls());
      }
      this._parts.bar = el("div");
      this._parts.progress = el("div", { class: "bar" }, this._parts.bar);
      this._parts.note = el("div", { class: "note", role: "status" });
      card.append(this._parts.progress, this._parts.note);
    }
    this.shadowRoot.replaceChildren(el("style", {}, STYLE), card);
    this._refresh();
  }

  async _loadPatterns(palette) {
    this._palette = palette;
    this._draw();
    if (this._patterns[palette]) return;
    try {
      const effects = await this._send("patterns", { palette });
      this._patterns[palette] = effects;
      for (const effect of effects) this._effects.set(effect.item, effect);
    } catch (err) {
      this._error = err?.message || String(err);
    }
    if (this._palette === palette && this._tab === "patterns") this._draw();
  }

  _drawPalettes() {
    return el("div", { class: "palettes" }, ...this._library.palettes.map(({ key, name, colours }) => el("button", {
      class: key === this._palette ? "on" : "", "aria-pressed": String(key === this._palette),
      onclick: () => this._loadPatterns(key),
    }, name, el("div", { class: "colours" }, ...colours.map((colour) => el("span", { style: `background:${colour}` }))))));
  }

  _drawGrid() {
    const { builtin, own } = this._library;
    const effects = {
      gallery: builtin,
      patterns: this._patterns[this._palette] || [],
      own: own.filter((effect) => !effect.night),
      night: own.filter((effect) => effect.night),
    }[this._tab];
    this._parts.tiles = new Map();
    return el("div", { class: "grid" }, ...effects.map((effect) => {
      const label = effect.name || `Effect ${effect.item}`;
      const tile = el(
        "button",
        { class: "tile", title: label, "aria-label": label, onclick: () => this._toggle(effect.item) },
        effect.thumbnail
          ? el("img", { src: effect.thumbnail, alt: "", draggable: false })
          : el("span", { class: "none" }, effect.item),
        effect.name ? el("span", { class: "name" }, effect.name) : null,
      );
      this._parts.tiles.set(effect.item, tile);
      return el("div", { class: "cell" }, tile, effect.removable ? this._removeButton(
        `Delete the effect "${label}"`, () => this._send("own_delete", { item: effect.item }),
      ) : null);
    }));
  }

  _removeButton(question, work) {
    return el("button", {
      class: "remove", title: question, "aria-label": question,
      onclick: () => { if (confirm(`${question}?`)) this._do(work); },
    }, "✕");
  }

  _drawControls() {
    const parts = this._parts;
    const rows = [];
    if (this._tab === "own") {
      const name = el("input", { type: "text", placeholder: "Name of the new effect", maxLength: 40, "aria-label": "Name of the new effect" });
      const file = el("input", { type: "file", accept: "image/gif", onchange: () => this._addGif(name, file) });
      rows.push(el("div", { class: "row" }, name, el("label", { class: "file" }, "Add GIF", file)));
    }
    if (this._tab === "night") rows.push(this._drawBrightness());
    parts.times = TIMES.map(([seconds, name]) => [
      seconds, el("button", { onclick: () => this._change({ interval: seconds }) }, name),
    ]);
    parts.other = el("input", {
      type: "number", min: 1, max: 1440, step: 1, placeholder: "min", "aria-label": "Another time per effect, minutes",
      onchange: () => {
        const minutes = Math.round(Number(parts.other.value));
        if (minutes >= 1 && minutes <= 1440) this._change({ interval: minutes * 60 });
      },
    });
    parts.count = el("span", { class: "count" });
    parts.clear = el("button", { onclick: () => this._change({ items: [] }) }, "Clear");
    parts.save = this._tab === "night" ? null : el("button", { onclick: () => this._savePreset() }, "Save preset");
    parts.stop = el("button", { onclick: () => this._do(() => this._send("stop")) }, "Stop");
    parts.play = el("button", {
      class: "main",
      onclick: () => this._play(this._mode, this._chosen, parts.brightness && Math.round(parts.brightness.value * 2.55)),
    }, this._tab === "night" ? "▶ Night light" : "▶ Show");
    rows.push(
      el("div", { class: "row" }, el("span", { class: "label" }, "Time per effect"),
        el("div", { class: "times" }, ...parts.times.map(([, button]) => button), parts.other)),
      el("div", { class: "row" }, parts.count,
        el("div", { class: "actions" }, parts.clear, parts.save, parts.stop, parts.play)),
    );
    return rows;
  }

  _drawBrightness() {
    const parts = this._parts;
    const percent = Math.max(1, Math.round(this._state.night_brightness / 2.55));
    const shown = el("span", {}, `${percent} %`);
    parts.brightness = el("input", {
      type: "range", min: 1, max: 100, value: percent, "aria-label": "Night light brightness",
      oninput: () => { shown.textContent = `${parts.brightness.value} %`; },
      onchange: () => {
        if (this._state.active && this._state.mode === "night") {
          this._hass.callService("light", "turn_on", {
            entity_id: this._config.entity, brightness: Math.round(parts.brightness.value * 2.55),
          });
        }
      },
    });
    return el("div", { class: "row" }, el("span", { class: "label" }, "Brightness"), parts.brightness, shown);
  }

  _drawPresets() {
    const presets = Object.entries(this._state.presets);
    if (!presets.length) {
      return el("div", { class: "note" },
        "No presets yet. Choose effects and press Save preset.");
    }
    return el("div", {}, ...presets.map(([name, show]) => {
      const count = show.items.length;
      const remove = this._removeButton(`Delete the preset "${name}"`, () => this._send("preset_delete", { name }));
      remove.className = "";
      return el("div", { class: "preset" },
        el("div", { class: "about" },
          el("div", {}, name),
          el("div", { class: "small" }, count > 1 ? `${effects(count)} · ${timeName(show.interval)}` : effects(1)),
          el("div", { class: "strip" }, ...show.items.slice(0, 10).map((item) => this._effects.get(item)?.thumbnail)
            .filter(Boolean).map((src) => el("img", { src, alt: "" })))),
        remove,
        el("button", {
          onclick: () => {
            this._presetName = name;
            this._tab = "gallery";
            this._change({ items: [...show.items], interval: show.interval });
            this._draw();
          },
        }, "Edit"),
        el("button", {
          class: "main", title: `Show the preset "${name}"`, "aria-label": `Show the preset "${name}"`,
          onclick: () => this._play("gallery", { ...show, preset: name }),
        }, "▶"));
    }));
  }

  /** Put the state into what is already drawn, so nothing jumps while choosing. */
  _refresh() {
    const { _parts: parts, _state: state } = this;
    if (!parts?.note) return;
    const { progress } = state;
    const problem = parts.play ? this._problem() : null;
    parts.progress.style.display = progress === null ? "none" : "";
    parts.bar.style.width = `${progress || 0}%`;
    parts.note.className = this._error ? "note error" : "note";
    if (this._error) parts.note.textContent = this._error;
    else if (progress !== null) parts.note.textContent = `Uploading the effect: ${progress} %. Until then the light holds the last picture.`;
    else if (this._busy) parts.note.textContent = "Sending…";
    else parts.note.textContent = problem || this._now();
    if (!parts.play) return;

    const { items, interval } = this._chosen;
    for (const [item, tile] of parts.tiles) {
      const at = items.indexOf(item);
      tile.setAttribute("aria-pressed", String(at >= 0));
      tile.querySelectorAll(".order, .now").forEach((badge) => badge.remove());
      if (at >= 0) tile.append(el("span", { class: "order" }, String(at + 1)));
      if (state.active && state.item === item) tile.append(el("span", { class: "now" }, "now"));
    }
    const several = items.length > 1;
    const own = items.some(isOwn);
    for (const [seconds, button] of parts.times) {
      button.className = several && (interval || null) === seconds ? "on" : "";
      button.disabled = !several || (own && (seconds || 0) < state.min_interval_own);
    }
    parts.other.disabled = !several;
    if (this.shadowRoot.activeElement !== parts.other) {
      const unusual = several && interval && !TIMES.some(([seconds]) => seconds === interval);
      parts.other.value = unusual ? Math.round(interval / 60) : "";
    }
    parts.count.textContent = items.length ? `${items.length} chosen` : "Nothing chosen";
    parts.clear.disabled = !items.length;
    parts.play.disabled = Boolean(problem) || this._busy;
    if (parts.save) parts.save.disabled = parts.play.disabled;
    parts.stop.style.display = state.active && state.mode === this._mode ? "" : "none";
  }

  _now() {
    const { active, mode, shows } = this._state;
    if (!active) return "";
    const show = shows[mode];
    const what = mode === "night" ? "Night light" : show.preset ? `Showing the preset "${show.preset}"` : "Showing the gallery";
    const count = show.items.length;
    return count > 1 ? `${what}: ${effects(count)}, ${timeName(show.interval)}` : what;
  }

  async _savePreset() {
    const name = prompt("Name of the preset", this._presetName || "")?.trim().slice(0, 40);
    if (!name) return;
    if (this._state.presets[name] && name !== this._presetName && !confirm(`There is a preset "${name}" already. Replace it?`)) return;
    const { items, interval } = this._chosen;
    await this._do(async () => {
      await this._send("preset_save", { name, items, interval: interval || null });
      this._presetName = name;
    });
  }

  async _addGif(name, input) {
    const file = input.files[0];
    if (!file) return;
    await this._do(async () => {
      if (file.size > MAX_GIF) throw new Error("The file is too big: 2.5 MB at most");
      const url = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      });
      const title = name.value.trim() || file.name.replace(/\.gif$/i, "").slice(0, 40);
      await this._send("gif_add", { name: title, data: url.slice(url.indexOf(",") + 1) });
    });
    input.value = "";
  }
}

if (!customElements.get("ideal-led-gallery-card")) {
  customElements.define("ideal-led-gallery-card", IdealLedGalleryCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ideal-led-gallery-card",
    name: "iDeal LED gallery",
    description: "Moving effects, night light and presets for the 20 x 20 lights",
  });
}
