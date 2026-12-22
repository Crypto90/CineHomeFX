"use strict";
const COLOR = {wind:"#8fcac3", hit:"#f0794c", rumble:"#cf8843", flash:"#f7efcf", glow:"#e9ae42", dark:"#8d8494", mist:"#aebccb", spray:"#62abe0", warmth:"#e2573f", cool:"#86b3f0", scent:"#bb94d4", tilt:"#adc46f", clear:"#82c79d"};
const $ = id => document.getElementById(id), film = $("film"), canvas = $("canvas"), ctx = canvas.getContext("2d");
const calm = matchMedia("(prefers-reduced-motion: reduce)"), host = window.webkit?.messageHandlers?.cinehomefx;
const HZ = 20;
let state, screen = "watch";                                    // which area is open
let doc = null, filmId = "", room = null, roomId = "", example = false;   // what the room drawing shows
let plan = {devices: [], cues: {}}, curves = {}, selected = null, view = "cues", span = 0, drag = null;

/* ---------- small helpers ---------- */
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const option = (value, text, more = {}) => el("option", {value, textContent: text, ...more});
const button = (text, onclick, more = {}) => el("button", {type: "button", textContent: text, onclick, ...more});
const info = d => ({...state.catalog[d.type], ...d});
const clock = t => { t = Math.max(0, t); const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = String(Math.floor(t % 60)).padStart(2, "0"); return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`; };
const span_ = s => s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
const call = async (action, body = {}) => {
  let r;
  try { r = await fetch("/api/" + action, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}); }
  catch { throw new Error("The program does not answer any more. Start it again."); }
  const data = await r.json();
  if (!r.ok) throw new Error(data.error);
  return data;
};
let noteTimer;
function note(text, bad = false) {
  $("note").textContent = text; $("note").className = bad ? "bad" : "";
  clearTimeout(noteTimer); noteTimer = setTimeout(() => $("note").textContent = "", bad ? 9000 : 4000);
}
const attempt = work => async (...a) => { try { return await work(...a); } catch (e) { note(e.message, true); } };
/* A button that shows it is busy and cannot be pressed twice. */
const busyButton = (text, work, more = {}) => { const b = button(text, async () => { b.disabled = true; try { await work(b); } catch (e) { note(e.message, true); } b.disabled = false; }, more); return b; };
function sure(title, text, yes) {
  const d = $("dialog");
  d.querySelector("h2").textContent = title; d.querySelector("p").textContent = text; d.querySelector("[value=yes]").textContent = yes;
  d.returnValue = ""; d.showModal();
  return new Promise(done => d.onclose = () => done(d.returnValue === "yes"));
}
async function pick() {
  const path = host ? await host.postMessage({ask: "file"}) : (await call("pick")).path;
  return path || null;
}
const fill = (select, value, ...options) => { select.replaceChildren(...options); select.value = value; if (select.selectedIndex < 0) select.selectedIndex = 0; };

const library = () => state.films.filter(f => !f.example && f.id !== "opened");

/* ---------- areas ---------- */
function go(name) {
  screen = name;
  for (const m of document.querySelectorAll("main")) m.hidden = m.id !== name;
  for (const b of document.querySelectorAll("[data-go]")) b.toggleAttribute("aria-current", b.dataset.go === name);
  if (name === "watch") { $("stage-watch").append(canvas); film.pause(); fake.playing = false; } else if (name === "room") $("stage-room").append(canvas);
  if (name !== "room") film.pause();
  selected = null; scrollTo(0, 0);
  return ({watch: showWatch, films: showFilms, room: showRoom, setup: showSetup})[name]();
}
async function reload() {
  const r = await fetch("/api/state");
  state = await r.json();
}
/* The effect file has changed outside the timeline: read it again. */
async function reopen() {
  await savedCues();
  const id = filmId; filmId = "";
  return open(state.films.some(f => f.id === id) ? id : "");
}
async function open(newFilm, newRoom) {
  if (newFilm !== undefined && newFilm !== filmId) {
    await savedCues();
    filmId = newFilm; chosen = null; forget("cues"); showCue();
    doc = newFilm ? await fetch("/api/films/" + newFilm).then(r => r.ok ? r.json() : null) : null;
  }
  if (newRoom !== undefined && (newRoom !== roomId || !room)) {
    await saved();
    example = !state.rooms[newRoom] && !!state.examples[newRoom];
    roomId = newRoom; room = structuredClone(state.rooms[newRoom] ?? state.examples[newRoom] ?? null);
    selected = null; puffs = []; forget("room");
  }
  return replan();
}

/* ---------- rooms are saved by themselves ---------- */
let saveTimer = null, past = [], saving = Promise.resolve(), before_ = "";
const driverOf = via => state.drivers[state.connections[via]?.type ?? via];
const undoButtons = document.querySelectorAll("[data-undo]");
const showUndo = () => { for (const b of undoButtons) b.disabled = !past.length; };
function remember(what = "room") {                             // called before a change of the room or of the effects
  if (what !== "cues") what = "room";                          // also used as an event handler
  const now = JSON.stringify(what === "room" ? room : doc.events);
  if (past.at(-1)?.now !== now) past = [...past, {what, now}].slice(-80);
  showUndo();
}
function forget(what) { past = past.filter(p => p.what !== what); showUndo(); }
function undo() {
  const last = past.at(-1);
  if (!last) return;
  past = past.slice(0, -1); showUndo();
  if (last.what === "cues") { doc.events = JSON.parse(last.now); if (cue()) describe(cue()); else { chosen = null; $("why").textContent = ""; } touchCues(); }
  else { room = JSON.parse(last.now); selected = null; listDevices(); fillSetup(); touch(); }
}
function touch(replanning = true) {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saved, 600);
  if (replanning) replan();
}
function saved() {
  if (saveTimer === null) return saving;
  clearTimeout(saveTimer); saveTimer = null;
  const data = structuredClone(room), id = roomId, copy = example;
  return saving = saving.then(async () => {
    if (copy) {                                                // examples stay as they are; the first change makes a copy
      const made = await call("new-room", {data: {...data, name: data.name === state.examples[id].name ? "My cinema" : data.name}});
      if (roomId === id) { roomId = made.room; example = false; if (data.name === state.examples[id].name) room.name = "My cinema"; }
      await reload(); if (screen === "room") roomChoices();
      return note("Your own room was made from the example");
    }
    await call("save-room", {room: id, data});
    state.rooms[id] = data;
    const o = [...$("rooms").options].find(o => o.value === id);
    if (o) o.textContent = data.name || id;
  }).catch(e => note("Not saved: " + e.message, true));
}
const picked = () => selected?.startsWith?.("seat:") ? room.seats[+selected.slice(5)] : room?.devices.find(d => d.id === selected);

/* ---------- plan ---------- */
let busy = false, again = false, tipTimer;
async function replan() {
  if (!doc || !room) { plan = {devices: [], cues: {}, coverage: 0}; curves = {}; $("pct").textContent = "–"; $("pctbar").style.width = 0; if (screen === "room") drawLanes(); return; }
  if (busy) { again = true; return; }
  busy = true;
  try {
    plan = await call("plan", {film: filmId, room});
    curves = Object.fromEntries(plan.devices.map(d => [d.id, curve(d)]));
    $("pct").textContent = Math.round(plan.coverage * 100) + " %";
    $("pctbar").style.width = plan.coverage * 100 + "%";
    if (screen === "room") drawLanes();
  } catch (e) { note("Could not work out the plan: " + e.message, true); }
  busy = false;
  if (again) { again = false; return replan(); }
  clearTimeout(tipTimer);
  if (screen === "room") tipTimer = setTimeout(tips, 350);
}
/* What is felt at the seat: devices need time to build up and to fade. */
function curve(d) {
  const n = Math.ceil(doc.duration * HZ) + 1, level = new Float32Array(n), which = new Int16Array(n).fill(-1);
  let k = 0, now = 0, last = -1;
  for (let i = 0; i < n; i++) {
    const t = i / HZ;
    while (k < d.steps.length && d.steps[k].to <= t) k++;
    const on = k < d.steps.length && d.steps[k].from <= t + 1 / HZ, aim = on ? d.steps[k].value : 0;
    if (on) last = k;
    const rate = 1 / HZ / Math.max(aim > now ? d.spin_up : d.spin_down, 0.05);
    now = aim > now ? Math.min(aim, now + rate) : Math.max(aim, now - rate);
    level[i] = now; which[i] = now > 0.01 ? last : -1;
  }
  return {level, which, steps: d.steps};
}
function feel(id, t) {
  const c = curves[id], i = Math.max(0, Math.min(Math.round(t * HZ), (c?.level.length ?? 1) - 1));
  return c && c.which[i] >= 0 ? {level: c.level[i], step: c.steps[c.which[i]]} : {level: 0, step: null};
}

async function tips() {
  if (!doc || !room) return $("tips").replaceChildren();
  const list = await call("advice", {film: filmId, room}).catch(() => []);
  $("tips").replaceChildren(...(list.length ? list.map(a => el("li", {}, el("b", {textContent: `+${Math.max(1, Math.round(a.gain * 100))} %`}),
    el("span", {textContent: a.label + (a.where ? `, ${a.where}` : "")}), button("Try it", () => addDevice(a.type, a.x, a.y))))
    : [el("li", {textContent: "This room is complete for this film."})]));
}

/* ---------- time: the film in the room editor, the television in the watch area ---------- */
const fake = {t: 0, playing: false};                           // for effect files without a film
let live = {time: null, at: 0, playing: false};
function time() {
  if (screen === "watch") return live.time === null ? null : live.time + (live.playing ? (performance.now() - live.at) / 1000 : 0);
  return film.hidden ? fake.t : film.currentTime;
}
const moving = () => screen === "watch" ? live.playing : film.hidden ? fake.playing : !film.paused;
function jump(t) { if (film.hidden) { fake.t = Math.max(0, t); } else film.currentTime = Math.max(0, t); }

/* ---------- timeline ---------- */
let win = [0, 1];
function windowAt(t) {
  const D = doc.duration;
  if (!span || span >= D) return [0, D];
  const a = Math.max(0, Math.min(D - span, Math.floor(t / (span * .8)) * span * .8));
  return [a, a + span];
}
function drawLanes() {
  if (grip) return;                                            // not under the finger that is moving a bar
  if (!doc) return $("lanes").replaceChildren();
  const [a, b] = win = windowAt(time() ?? 0), pos = t => (t - a) / (b - a) * 100, box = $("lanes"), kids = [];
  const lane = (name, items) => { const l = el("div", {className: "lane"}, ...items); l.onclick = seek; kids.push(el("div", {className: "name", textContent: name, title: name}), l); return l; };
  const bar = (from, to, color, level, cls, text) => {
    const n = el("button", {className: "bar " + cls, tabIndex: -1, title: text});
    n.setAttribute("aria-label", text);
    n.style.cssText = `left:${pos(from)}%;width:${(to - from) / (b - a) * 100}%;--c:${color};opacity:${.35 + .65 * level}`;
    n.onclick = e => { e.stopPropagation(); jump(from - 1); $("why").textContent = text; };
    n.onmouseenter = () => $("why").textContent = text;
    return n;
  };
  const inside = (f, t) => t > a && f < b;
  if (doc.scenes) {
    const l = lane("Scene", doc.scenes.filter(s => inside(s.t, s.end)).map(s => {
      const n = el("div", {textContent: s.setting, title: s.setting});
      n.style.cssText = `left:${pos(s.t)}%;width:${(s.end - s.t) / (b - a) * 100}%`;
      return n;
    }));
    l.className = "lane scenes";
  }
  if (view === "cues") {
    const HOW = {"ok": "", "stand-in": "Stand-in: ", "missing": "Device missing: ", "slow": "Devices too slow: ", "off": "Switched off: "};
    for (const fx of Object.keys(state.effects)) {
      const mine = doc.events.filter(e => e.effect === fx);
      if (mine.length) lane(state.effects[fx], mine.filter(e => inside(e.t, e.t + e.dur)).map(e => {
        const how = plan.cues[e.id]?.how ?? "off";
        return hold(bar(e.t, e.t + e.dur, COLOR[fx], e.level, how + (e.id === chosen ? " chosen" : ""), `${clock(e.t)}  ${HOW[how]}${state.effects[fx]} ${Math.round(e.level * 100)} %. ${e.why ?? ""}`), e.id);
      }));
    }
  } else {
    for (const d of plan.devices) {
      const me = room.devices.find(x => x.id === d.id);
      if (me) lane(me.name, d.steps.filter(s => inside(s.from, s.to)).map(s =>
        bar(s.from, s.to, s.color ?? COLOR[s.effect], s.value, "", `${clock(s.from)}  ${me.name} at ${Math.round(s.value * 100)} % for ${state.effects[s.effect].toLowerCase()}. ${s.note}`)));
    }
  }
  const head = el("div", {id: "head"});
  box.replaceChildren(...kids, head);
  $("legend").replaceChildren(...(view === "cues"
    ? [...[["ok", "arrives"], ["stand-in", "stand-in"], ["missing", "missing, too slow or switched off"]].map(([c, t]) => el("span", {}, el("i", {}, el("div", {className: "bar " + c})), t)),
      el("span", {textContent: "Click an effect to change it, drag it to move it."})]
    : [el("span", {textContent: "Bars show when devices switch. Slow devices start before the effect."})]));
}
function seek(e) {
  if (performance.now() - dropped < 80) return;                // the click that ends a drag
  const r = e.currentTarget.getBoundingClientRect();
  jump(win[0] + (e.clientX - r.left) / r.width * (win[1] - win[0]));
}

/* ---------- effects by hand ---------- */
let chosen = null, grip = null, dropped = 0, keysFor = "room", cueTimer = null, panel = null;
const cue = () => doc?.events.find(e => e.id === chosen);
const cents = x => Math.round(x * 100) / 100;
const exactClock = t => { const c = Math.round(t * 100), s = (c % 6000 / 100).toFixed(2).padStart(5, "0"), m = Math.floor(c / 6000); return m < 60 ? `${m}:${s}` : `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}:${s}`; };
const readClock = text => { const p = text.trim().replace(",", ".").split(":").map(Number); return p.length > 3 || !text.trim() || p.some(x => !(x >= 0)) ? null : p.reduce((a, x) => a * 60 + x, 0); };
const NEW = {wind: [3, .5], hit: [.4, .7], rumble: [3, .5], flash: [.2, .7, "#ffffff"], glow: [8, .5, "#e9ae42"], dark: [5, .8], mist: [10, .5], spray: [.5, .6], warmth: [8, .6], cool: [8, .5], scent: [10, .5], tilt: [2, .5]};
const WAYS = {"": "everywhere", front: "the front", left: "the left", right: "the right", back: "behind", above: "above"};

function choose(id, jumping = true) {
  chosen = id; keysFor = "cues";
  const e = cue();
  if (e && jumping) { jump(e.t - 1); describe(e); }
  drawLanes(); showCue();
}
const describe = e => $("why").textContent = `${exactClock(e.t)}  ${state.effects[e.effect]} ${Math.round(e.level * 100)} % for ${cents(e.dur)} s. ${e.why ?? ""}`;
const degrees = d => d === 0 ? "the front" : `${Math.abs(d)}° to the ${d < 0 ? "left" : "right"}`;
/* Every change by hand goes through here, so all of them can be undone. */
function change(work, again = false) {
  const e = cue();
  if (!e) return;
  if (!again) remember("cues");
  work(e);
  e.level = cents(Math.max(.05, Math.min(1, e.level)));
  e.t = cents(Math.max(0, Math.min(doc.duration - .1, e.t)));
  e.dur = cents(Math.max(.05, Math.min(doc.duration - e.t, e.dur)));
  e.src = "hand"; e.conf = 1;
  describe(e); touchCues();
}
function touchCues() {
  doc.events.sort((a, b) => a.t - b.t);
  drawLanes(); showCue();
  clearTimeout(cueTimer); cueTimer = setTimeout(savedCues, 250);
}
function savedCues() {
  if (cueTimer === null) return saving;
  clearTimeout(cueTimer); cueTimer = null;
  const mine = doc, events = structuredClone(doc.events);
  return saving = saving.then(async () => {
    const r = await call("save-effects", {film: filmId, events});
    if (r.copy) {                                              // examples stay as they are; the first change makes a copy
      await reload();
      filmId = r.film; shown = filmId + !!state.films.find(f => f.id === filmId)?.there;
      if (screen === "room") filmChoices();
      note("Your own copy was made from the example");
    } else Object.assign(state.films.find(f => f.id === filmId) ?? {}, {effects: events.length, edited: true});
    if (now.running && now.film === filmId) note("Saved. The effects that are running now keep the version they started with");
    replan();
  }).catch(async e => {
    note("Not saved: " + e.message, true);
    const there = await fetch("/api/films/" + filmId).then(r => r.ok ? r.json() : null).catch(() => null);
    if (there && doc === mine) { doc = there; forget("cues"); drawLanes(); showCue(); }
  });
}
function removeCue() { remember("cues"); const i = doc.events.findIndex(e => e.id === chosen); doc.events.splice(i, 1); chosen = null; $("why").textContent = "Deleted. Undo brings it back."; touchCues(); }
function addCue(e) {
  let n = 1;
  while (doc.events.some(x => x.id === "h" + n)) n++;
  remember("cues");
  doc.events.push({...e, id: "h" + n, src: "hand", conf: 1});
  chosen = "h" + n; keysFor = "cues"; touchCues();
}
function step(by) {
  const i = doc.events.findIndex(e => e.id === chosen) + by;
  if (doc.events[i]) choose(doc.events[i].id);
}

/* A bar in the timeline: press to choose, drag to move, drag an end to make it longer or shorter. */
function hold(bar, id) {
  const part = x => { const r = bar.getBoundingClientRect(); return r.width < 16 ? "move" : x - r.left < 6 ? "start" : r.right - x < 6 ? "end" : "move"; };
  bar.onclick = e => e.stopPropagation();
  bar.onpointerdown = p => {
    if (p.button) return;
    document.activeElement?.blur?.();
    const e = doc.events.find(e => e.id === id);
    grip = {e, how: part(p.clientX), x: p.clientX, t: e.t, dur: e.dur, scale: (win[1] - win[0]) / bar.parentNode.clientWidth, moved: false};
    bar.setPointerCapture(p.pointerId);
  };
  bar.onpointermove = p => {
    if (!grip) { bar.style.cursor = part(p.clientX) === "move" ? "grab" : "ew-resize"; return; }
    if (!grip.moved) {
      if (Math.abs(p.clientX - grip.x) < 4) return;
      grip.moved = true; remember("cues"); chosen = id; keysFor = "cues"; bar.classList.add("chosen");
    }
    const {e, how, t, dur} = grip, by = (p.clientX - grip.x) * grip.scale, end = t + dur;
    if (how === "move") e.t = Math.max(0, Math.min(doc.duration - dur, t + by));
    else if (how === "start") { e.t = Math.max(0, Math.min(end - .05, t + by)); e.dur = end - e.t; }
    else e.dur = Math.max(.05, Math.min(doc.duration - t, dur + by));
    bar.style.left = (e.t - win[0]) / (win[1] - win[0]) * 100 + "%"; bar.style.width = e.dur / (win[1] - win[0]) * 100 + "%";
    $("why").textContent = `${state.effects[e.effect]} from ${exactClock(e.t)} for ${cents(e.dur)} s`;
  };
  bar.onpointerup = bar.onpointercancel = () => {
    if (!grip) return;
    const moved = grip.moved;
    grip = null; dropped = performance.now();
    moved ? change(() => {}, true) : choose(id);
  };
  return bar;
}

/* The fields under the timeline for the chosen effect. Built once per effect, so typing is not interrupted. */
function showCue() {
  const e = screen === "room" && view === "cues" ? cue() : null, box = $("fxedit");
  box.hidden = !e;
  if (!e) { panel = null; return; }
  if (panel?.is !== e.id + e.effect) {
    const bound = (input, read, more) => { input.onchange = () => { const v = read(input); if (v === null) return fill_(); change(c => more(c, v)); }; return input; };
    const kind = bound(el("select", {}, ...Object.entries(state.effects).filter(([fx]) => fx !== "clear" || e.effect === "clear").map(([fx, label]) => option(fx, label))), i => i.value,
      (c, v) => { c.effect = v; const color = NEW[v]?.[2]; if (!color) delete c.color; else c.color ??= color; if (["hit", "flash"].includes(v) && c.dur > 2) c.dur = NEW[v][0]; });
    const start = bound(el("input", {autocomplete: "off", spellcheck: false}), i => readClock(i.value), (c, v) => c.t = v);
    const length = bound(el("input", {type: "number", min: .05, step: .1}), i => +i.value > 0 ? +i.value : null, (c, v) => c.dur = v);
    const level = bound(el("input", {type: "range", min: 5, max: 100, step: 5}), i => +i.value, (c, v) => c.level = v / 100), out = el("output");
    level.oninput = () => out.textContent = level.value + " %";
    const way = (key, none) => {
      const s = el("select", {}, ...Object.entries(WAYS).map(([v, label]) => option(v, v ? label : none)));
      return bound(s, i => i.value, (c, v) => { if (!v) delete c[key]; else c[key] = isNaN(v) ? v : +v; if (!c.from) delete c.to; });
    };
    const from = way("from", "everywhere"), to = way("to", "stays there");
    const color = bound(el("input", {type: "color"}), i => i.value, (c, v) => c.color = v);
    const why = bound(el("input", {maxLength: 300, autocomplete: "off"}), i => i.value, (c, v) => { c.why = v.trim(); if (!c.why) delete c.why; });
    panel = {is: e.id + e.effect, kind, start, length, level, out, from, to, color, why};
    panel.near = button("Zoom in", () => { $("span").value = 60; span = 60; jump(cue().t - 1); drawLanes(); showCue(); });
    panel.prev = button("‹", () => step(-1), {title: "Effect before this one", ariaLabel: "Effect before this one"}); panel.next = button("›", () => step(1), {title: "Next effect", ariaLabel: "Next effect"});
    box.replaceChildren(
      el("div", {className: "fields"}, el("label", {}, "Effect", kind), el("label", {}, "Start", start), el("label", {}, "Length in s", length),
        el("label", {className: "wide"}, el("span", {}, "Strength ", out), level), el("label", {}, "Comes from", from), el("label", {}, "Moves to", to), ...(NEW[e.effect]?.[2] ? [el("label", {}, "Colour", color)] : []), el("label", {className: "wide"}, "Note", why)),
      el("div", {className: "line"}, panel.prev, panel.next, button("Start here", () => change(c => c.t = time()), {title: "Move the effect to the current position of the film"}), panel.near,
        button("Duplicate", () => { const c = structuredClone(cue()); addCue({...c, t: cents(Math.min(doc.duration - c.dur, c.t + c.dur + .5))}); }), button("Delete", removeCue, {className: "push"})),
      el("p", {className: "soft", textContent: "Keys: ← → moves by 0.1 s, with Shift by 1 s. + and − change the strength. Delete removes the effect."}));
  }
  fill_();
}
function fill_() {
  const e = cue(), set = (input, value) => { if (input !== document.activeElement || input.type === "range" || input.tagName === "SELECT") input.value = value; };
  if (!e || !panel) return;
  for (const key of ["from", "to"]) if (e[key] !== undefined && ![...panel[key].options].some(o => o.value === String(e[key]))) panel[key].append(option(String(e[key]), degrees(e[key])));
  panel.kind.value = e.effect; panel.start.value = exactClock(e.t); set(panel.length, cents(e.dur)); set(panel.level, Math.round(e.level * 100)); panel.out.textContent = Math.round(e.level * 100) + " %";
  panel.from.value = String(e.from ?? ""); panel.to.value = String(e.to ?? ""); panel.to.disabled = !e.from; panel.color.value = e.color ?? NEW[e.effect]?.[2] ?? "#ffffff"; set(panel.why, e.why ?? "");
  panel.near.hidden = span && span <= 60 || doc.duration <= 60;
  const i = doc.events.indexOf(e); panel.prev.disabled = i <= 0; panel.next.disabled = i >= doc.events.length - 1;
}

/* ---------- devices ---------- */
function listDevices() {
  $("devices").replaceChildren(...room.devices.map(d => {
    const on = el("input", {type: "checkbox", checked: d.enabled !== false});
    on.setAttribute("aria-label", `Use ${d.name}`);
    on.onchange = () => { remember(); d.enabled = on.checked; touch(); };
    const pick = el("button", {className: "plain"}, el("strong", {textContent: d.name}), el("small", {id: "s-" + d.id, textContent: info(d).label}));
    pick.setAttribute("aria-expanded", selected === d.id);
    pick.onclick = () => { selected = selected === d.id ? null : d.id; keysFor = "room"; listDevices(); };
    const meter = el("div", {className: "meter"}, el("i", {id: "m-" + d.id}));
    const li = el("li", {className: selected === d.id ? "sel" : ""}, el("div", {className: "row"}, on, pick, meter));
    if (selected === d.id) {
      const name = el("input", {value: d.name ?? ""});
      name.onfocus = remember;
      name.oninput = () => { d.name = name.value; pick.firstChild.textContent = name.value; touch(false); };
      const type = el("select", {}, ...Object.entries(state.catalog).map(([id, c]) => option(id, c.label)));
      type.value = d.type;
      type.onchange = () => { remember(); if (d.name === state.catalog[d.type].label) d.name = state.catalog[type.value].label; d.type = type.value; listDevices(); touch(); };
      const via = el("select"), target = el("input", {value: d.target ?? ""}), list = el("datalist", {id: "targets-" + d.id}), hint = el("p");
      target.setAttribute("list", list.id);
      const own = el("optgroup", {label: "Hubs from the setup"}), direct = el("optgroup", {label: "Direct, without a hub"}), need = el("optgroup", {label: "Hubs that are not set up yet"});
      const connected = new Set(Object.values(state.connections).map(c => c.type));
      for (const [n, c] of Object.entries(state.connections)) own.append(option(n, `${state.drivers[c.type].label} (${n})`));
      for (const [n, dr] of Object.entries(state.drivers)) {
        if (!dr.needs_connection) direct.append(el("option", {value: n, textContent: dr.label}));
        else if (!connected.has(n)) need.append(el("option", {value: n, textContent: dr.label, disabled: true}));
      }
      via.append(el("option", {value: "", textContent: "not connected"}), ...[own, direct, need].filter(g => g.children.length));
      if (d.via && ![...via.options].some(o => o.value === d.via)) via.append(el("option", {value: d.via, textContent: `${d.via} (not in the setup)`}));
      via.value = d.via ?? "";
      const suggest = async () => {
        const dr = driverOf(d.via);
        target.placeholder = dr?.target ?? "";
        hint.textContent = !d.via ? "Without a connection the device is planned and shown, but never switched." : dr ? `Target: ${dr.target}` : "";
        list.replaceChildren();
        if (!d.via) return;
        if (["govee", "shelly", "shelly1", "shelly-dimmer", "wled"].includes(d.via) && !state.found) hint.textContent = "Searching the home network …";
        const found = await call("targets", {via: d.via, type: d.type}).catch(() => []);
        if (selected !== d.id) return;
        list.replaceChildren(...found.map(f => el("option", {value: f.value, label: f.label})));
        hint.textContent = (dr ? `Target: ${dr.target}. ` : "") + (found.length ? `${found.length} suggestions as you type.` : "");
      };
      via.onchange = () => { remember(); d.via = via.value; touch(false); suggest(); };
      target.onfocus = remember;
      target.oninput = () => { d.target = target.value; touch(false); };
      const del = button("Remove"), test = busyButton("Switch on for a moment", async () => note((await call("try-device", {device: d})).text));
      del.onclick = () => { remember(); room.devices = room.devices.filter(x => x !== d); selected = null; listDevices(); touch(); };
      const i = info(d), kind = {onoff: "on and off only", steps: `${i.steps?.length} steps`, level: "continuous"}[i.control];
      li.append(el("div", {className: "edit"}, el("label", {}, "Name", name), el("label", {}, "Kind", type), el("label", {}, "Connection", via), el("label", {}, "Target", target), list, hint,
        el("p", {textContent: `${Object.keys(i.provides).map(x => state.effects[x]).join(", ")}; ${kind}; start-up ${i.spin_up} s${d.live_audio ? "; runs off the bass channel" : ""}${i.follows_picture ? "; follows the TV picture and is never switched" : ""}${i.needs_watchdog ? "; only through a connection with an off-timer inside the device" : ""}`}), el("div", {className: "line"}, ...(i.follows_picture ? [] : [test]), del)));
      suggest();
    }
    return li;
  }));
}
function addDevice(type, x, y, more = {}) {
  remember();
  let n = 1;
  while (room.devices.some(d => d.id === type + n)) n++;
  const c = state.catalog[type];
  room.devices.push({id: type + n, type, name: c.label, x: x ?? room.size.w / 2, y: y ?? room.size.d / 2, via: "", target: "", ...more});
  selected = type + n;
  listDevices(); touch();
}

/* ---------- room setup ---------- */
function fillSetup() {
  $("rname").disabled = $("rw").disabled = $("rd").disabled = !room;
  $("rname").value = room.name ?? ""; $("rw").value = room.size.w; $("rd").value = room.size.d; $("seatn").textContent = room.seats.length;
  $("seatless").disabled = room.seats.length < 2;
  const s = room.strength ?? {}, changed = Object.keys(s).length;
  $("strengthnote").textContent = changed ? `${changed} changed` : "all at 100 %";
  $("strength").replaceChildren(...Object.entries(state.effects).filter(([fx]) => fx !== "clear").flatMap(([fx, label]) => {
    const range = el("input", {type: "range", min: 0, max: 150, step: 10, value: Math.round((s[fx] ?? 1) * 100), id: "st-" + fx});
    const out = el("output", {textContent: range.value === "0" ? "off" : range.value + " %"});
    range.onpointerdown = range.onkeydown = remember;
    range.oninput = () => {
      out.textContent = range.value === "0" ? "off" : range.value + " %";
      room.strength = {...room.strength, [fx]: range.value / 100};
      if (range.value === "100") delete room.strength[fx];
      const n = Object.keys(room.strength).length;
      $("strengthnote").textContent = n ? `${n} changed` : "all at 100 %";
      touch();
    };
    const name = el("label", {textContent: label}); name.htmlFor = range.id;
    return [name, range, out];
  }));
  const limits = room.limits ??= {}, flash = el("input", {type: "checkbox", checked: limits.flash !== false}), mist = el("input", {type: "number", min: 0, max: 7200, step: 30, value: limits.mist_seconds ?? 600});
  flash.onchange = () => { remember(); limits.flash = flash.checked; touch(); };
  mist.onchange = () => { remember(); limits.mist_seconds = Math.max(0, Math.min(7200, +mist.value || 0)); mist.value = limits.mist_seconds; touch(); };
  $("limits").replaceChildren(el("label", {}, flash, "Flashes (never more than 3 per second; switch them off if anyone is photosensitive)"), el("label", {}, mist, "seconds of mist per film at most"));
}
function resize(key, input) {
  const v = Math.round(Math.max(1, Math.min(30, +input.value || 0)) * 10) / 10;
  if (!input.value || v === room.size[key]) return;
  remember(); room.size[key] = v;
  for (const o of [...room.seats, ...room.devices]) { o.x = Math.min(o.x, room.size.w); o.y = Math.min(o.y, room.size.d); }
  touch();
}

/* ---------- room ---------- */
let S = 1, puffs = [];
const PAD = 14;
function fit() {
  const w = canvas.clientWidth, r = devicePixelRatio || 1;
  S = (w - 2 * PAD) / room.size.w;
  const h = room.size.d * S + 2 * PAD;
  canvas.style.height = h + "px";
  if (canvas.width !== Math.round(w * r) || canvas.height !== Math.round(h * r)) { canvas.width = Math.round(w * r); canvas.height = Math.round(h * r); }
  ctx.setTransform(r, 0, 0, r, PAD * r, PAD * r);
}
const middle = () => ({x: room.seats.reduce((a, s) => a + s.x, 0) / room.seats.length, y: room.seats.reduce((a, s) => a + s.y, 0) / room.seats.length});
const rgba = (hex, a) => `rgba(${parseInt(hex.slice(1, 3), 16)},${parseInt(hex.slice(3, 5), 16)},${parseInt(hex.slice(5, 7), 16)},${a})`;
function halo(x, y, r, color, a) {
  const g = ctx.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, rgba(color, a)); g.addColorStop(1, rgba(color, 0));
  ctx.fillStyle = g; ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
}
function glyph(icon, spin) {
  ctx.lineWidth = 1.6; ctx.lineCap = "round"; ctx.beginPath();
  if (icon === "fan") { ctx.rotate(spin); for (let i = 0; i < 3; i++) { ctx.rotate(Math.PI * 2 / 3); ctx.moveTo(0, 0); ctx.ellipse(0, -4.6, 2.3, 4.4, .35, 0, 7); } ctx.fill(); return; }
  if (icon === "light" || icon === "strobe") { ctx.arc(0, 0, 3.2, 0, 7); ctx.fill(); ctx.beginPath(); for (let i = 0; i < 8; i++) { const a = i * Math.PI / 4; ctx.moveTo(Math.cos(a) * 5.2, Math.sin(a) * 5.2); ctx.lineTo(Math.cos(a) * 7.6, Math.sin(a) * 7.6); } }
  else if (icon === "shaker") for (const r of [2, 4.6, 7.2]) { ctx.moveTo(r, 0); ctx.arc(0, 0, r, 0, 7); }
  else if (icon === "air") { ctx.arc(0, 0, 6.5, .6, 5.4); ctx.moveTo(3, -6.5); ctx.lineTo(4.8, -4.3); ctx.lineTo(2, -3.2); ctx.moveTo(2, 0); ctx.arc(0, 0, 2, 0, 7); }
  else if (icon === "cool") for (let i = 0; i < 3; i++) { const a = i * Math.PI / 3 + Math.PI / 6; ctx.moveTo(Math.cos(a) * 7, Math.sin(a) * 7); ctx.lineTo(-Math.cos(a) * 7, -Math.sin(a) * 7); }
  else if (icon === "mist") for (const y of [-4, 0, 4]) { ctx.moveTo(-6, y); ctx.bezierCurveTo(-3, y - 3, 0, y + 3, 6, y); }
  else if (icon === "spray") { ctx.moveTo(0, -7); ctx.bezierCurveTo(7, 2, 4, 7, 0, 7); ctx.bezierCurveTo(-4, 7, -7, 2, 0, -7); }
  else if (icon === "heat") for (const x of [-4, 0, 4]) { ctx.moveTo(x, 6); ctx.bezierCurveTo(x - 3, 2, x + 3, -2, x, -6); }
  else if (icon === "tilt") { ctx.moveTo(-7, 4); ctx.lineTo(7, -4); ctx.moveTo(0, 0); ctx.lineTo(0, 7); }
  else { ctx.moveTo(0, 6); ctx.bezierCurveTo(-8, 0, 0, -2, 0, -7); ctx.bezierCurveTo(0, -2, 8, 0, 0, 6); }
  ctx.stroke();
}
const spins = {};
function drawRoom(t, dt) {
  if (!room || !canvas.clientWidth) return;
  fit();
  const W = room.size.w * S, D = room.size.d * S, c = middle(), live = room.devices.filter(d => d.enabled !== false).map(d => ({d, i: info(d), ...sense(d.id, t)}));
  ctx.fillStyle = "#120f0d"; ctx.fillRect(-PAD, -PAD, W + 2 * PAD, D + 2 * PAD);
  ctx.save(); ctx.beginPath(); ctx.roundRect(0, 0, W, D, 5); ctx.clip();
  ctx.fillStyle = "#2a231e"; ctx.fillRect(0, 0, W, D);
  ctx.strokeStyle = "rgba(255,240,220,.035)"; ctx.lineWidth = 1;
  for (let x = 0; x < W; x += S * .5) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, D); ctx.stroke(); }
  let shake = 0, lean = 0;
  for (const {d, level, step} of live) {
    if (!step) continue;
    const x = d.x * S, y = d.y * S, fx = step.effect;
    if (fx === "flash") halo(x, y, S * 2.6, step.color ?? "#ffffff", .42 * level);          // softened on purpose
    if (fx === "glow") halo(x, y, S * 2.2, step.color ?? COLOR.glow, .6 * level);
    if (fx === "warmth") halo(x, y, S * 2.4, COLOR.warmth, .45 * level);
    if (fx === "rumble" || fx === "hit") shake = Math.max(shake, level);
    if (fx === "tilt") lean = level;
  }
  ctx.fillStyle = "#080706"; ctx.fillRect(W / 2 - S * .85, 3, S * 1.7, 6);
  const k = calm.matches ? 0 : shake * 2.6;
  for (const [n, s] of room.seats.entries()) {
    ctx.save();
    ctx.translate(s.x * S + (Math.random() - .5) * k, s.y * S + (Math.random() - .5) * k); ctx.rotate(lean * .08);
    ctx.fillStyle = shake > .02 ? "#d5503f" : "#8e3a30";
    ctx.beginPath(); ctx.roundRect(-S * .3, -S * .42, S * .6, S * .95, 7); ctx.fill();
    if (selected === "seat:" + n) { ctx.strokeStyle = "#f2e9dd"; ctx.lineWidth = 2.5; ctx.stroke(); }
    ctx.fillStyle = "rgba(255,235,220,.16)"; ctx.beginPath(); ctx.roundRect(-S * .22, S * .24, S * .44, S * .2, 5); ctx.fill();
    ctx.restore();
  }
  emit(live, c, moving() ? dt : 0);
  ctx.restore();
  for (const {d, i, level, step} of room.devices.map(d => live.find(l => l.d === d) ?? {d, i: info(d), level: 0, step: null})) {
    const color = step ? step.color ?? COLOR[step.effect] : "#b7a897", off = d.enabled === false;
    spins[d.id] = (spins[d.id] ?? 0) + level * dt * (calm.matches ? 2 : 16);
    ctx.save(); ctx.globalAlpha = off ? .35 : 1; ctx.translate(d.x * S, d.y * S);
    ctx.fillStyle = "#17120f"; ctx.strokeStyle = d.id === selected ? "#f2e9dd" : color; ctx.lineWidth = d.id === selected ? 2.5 : 1 + level * 1.5;
    if (i.above) ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.arc(0, 0, 12, 0, 7); ctx.fill(); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = ctx.strokeStyle = color; glyph(i.icon, spins[d.id]); ctx.restore();
  }
}
function emit(live, c, dt) {
  for (const {d, i, level, step} of live) {
    if (!step || level < .05 || !["wind", "mist", "spray", "cool", "scent", "clear"].includes(step.effect)) continue;
    if (Math.random() > level * dt * (calm.matches ? 6 : 45)) continue;
    const far = Math.hypot(c.x - d.x, c.y - d.y) || 1, above = i.above, a = above ? Math.random() * 7 : Math.atan2(c.y - d.y, c.x - d.x) + (Math.random() - .5) * .5;
    const v = {wind: 2.4, spray: 3, mist: .45, cool: .5, scent: .3, clear: .25}[step.effect] * (.5 + level / 2) * (above ? .45 : 1);
    puffs.push({x: d.x, y: d.y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, age: 0, life: step.effect === "wind" ? Math.min(1.5, (far + .5) / v) : 3, fx: step.effect, o: .25 + level * .55});
  }
  puffs = puffs.filter(p => (p.age += dt) < p.life).slice(-500);
  for (const p of puffs) {
    p.x += p.vx * dt; p.y += p.vy * dt;
    const a = p.o * Math.sin(Math.PI * Math.min(1, p.age / p.life));
    if (p.fx === "wind" || p.fx === "spray") {
      ctx.strokeStyle = rgba(COLOR[p.fx], a); ctx.lineWidth = p.fx === "spray" ? 2.2 : 1.5; ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(p.x * S, p.y * S); ctx.lineTo((p.x - p.vx * (p.fx === "spray" ? .03 : .09)) * S, (p.y - p.vy * (p.fx === "spray" ? .03 : .09)) * S); ctx.stroke();
    } else halo(p.x * S, p.y * S, S * (.15 + .3 * p.age / p.life), COLOR[p.fx], a * .55);
  }
}
const spot = e => { const r = canvas.getBoundingClientRect(); return {x: (e.clientX - r.left - PAD) / S, y: (e.clientY - r.top - PAD) / S}; };
const place = (d, x, y) => { d.x = Math.round(Math.max(0, Math.min(room.size.w, x)) * 100) / 100; d.y = Math.round(Math.max(0, Math.min(room.size.d, y)) * 100) / 100; touch(); };
canvas.onpointerdown = e => {
  if (screen !== "room" || !room) return;
  keysFor = "room";
  const p = spot(e), near = room.devices.map(d => ({d, q: Math.hypot(d.x - p.x, d.y - p.y) * S})).sort((a, b) => a.q - b.q)[0];
  const seat = room.seats.findIndex(s => Math.abs(p.x - s.x) < .32 && p.y - s.y > -.45 && p.y - s.y < .56);
  if (near && near.q <= 20) { drag = near.d; selected = drag.id; }          // devices lie on top of seats
  else if (seat >= 0) { drag = room.seats[seat]; selected = "seat:" + seat; }
  else return;
  remember(); canvas.setPointerCapture(e.pointerId); canvas.classList.add("drag"); listDevices();
};
canvas.onpointermove = e => { if (drag) { const p = spot(e); place(drag, p.x, p.y); } };
canvas.onpointerup = canvas.onpointercancel = () => { drag = null; canvas.classList.remove("drag"); };
addEventListener("keydown", e => {
  if (screen !== "room" || document.querySelector("dialog[open]") || e.target.closest?.("input, select, textarea, video")) return;
  if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "z") { e.preventDefault(); return undo(); }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (keysFor === "cues" && view === "cues" && cue()) {
    const by = {ArrowLeft: -.1, ArrowRight: .1}[e.key], louder = {"+": .05, "=": .05, "-": -.05, "−": -.05}[e.key];
    if (by) change(c => c.t += e.shiftKey ? by * 10 : by, e.repeat);
    else if (louder) change(c => c.level += louder, e.repeat);
    else if (e.key === "Delete" || e.key === "Backspace") removeCue();
    else return;
    return e.preventDefault();
  }
  const step = {ArrowLeft: [-.1, 0], ArrowRight: [.1, 0], ArrowUp: [0, -.1], ArrowDown: [0, .1]}[e.key], d = room && picked();
  if (!step || !d) return;
  e.preventDefault(); if (!e.repeat) remember(); place(d, d.x + step[0], d.y + step[1]);
});

/* What a device does at a moment: planned from the effect file, in the watch area only while the effects run. */
function sense(id, t) {
  const nothing = {level: 0, step: null};
  if (t === null || !doc) return nothing;
  if (screen !== "watch") return feel(id, t);
  const f = feel(id, t);
  if (!now.running || !room.devices.find(d => d.id === id)?.via) return nothing;
  return !now.report?.exact && ["flash", "hit"].includes(f.step?.effect) ? nothing : f;
}

/* ---------- room area ---------- */
function roomChoices() {
  const own = Object.entries(state.rooms).map(([id, r]) => option(id, r.name || id)), examples = el("optgroup", {label: "Examples"}, ...Object.entries(state.examples).map(([id, r]) => option(id, r.name)));
  fill($("rooms"), roomId, ...own, examples);
  $("delroom").disabled = !state.rooms[roomId];
}
const filmChoices = () => fill($("rfilm"), filmId, ...state.films.map(f => option(f.id, f.title + (f.example ? " (example)" : ""))));
async function showRoom() {
  if (!room) await open(undefined, state.rooms[state.last_room] ? state.last_room : Object.keys(state.rooms)[0] ?? Object.keys(state.examples)[0]);
  if (!doc) await open((state.films.find(f => f.id === state.opened) ?? state.films.find(f => f.there && !f.example) ?? state.films.find(f => f.there) ?? state.films[0])?.id ?? "");
  roomChoices();
  filmChoices(); $("addfx").disabled = !doc;
  listDevices(); fillSetup(); await screenFor(filmId); replan();
}
let shown = null;
async function screenFor(id) {
  const f = state.films.find(f => f.id === id);
  if (shown === id + f?.there) return;
  shown = id + f?.there; film.removeAttribute("src"); film.load(); fake.t = 0; fake.playing = false; $("scrub").max = doc?.duration ?? 1;
  const without = text => { film.hidden = true; $("nofilm").hidden = false; $("nofilmtext").textContent = text; $("linkfilm").hidden = !f || f.example || f.there; };
  if (!f) return without("Add a film in the Films area to see its effects here.");
  if (!f.there) return without(f.path ? `The film file has moved: ${f.path}` : "This effect file has no film file yet. The effects can be played without a picture.");
  without("One moment …");
  try {
    const r = await call("preview", {film: id});
    if (r.ready) { film.src = "/media/" + id; film.hidden = false; $("nofilm").hidden = true; }
    else { without("Browsers cannot play this format. A small copy is being made; the picture appears here when it is done."); waiting.set(r.job, () => { shown = null; if (filmId === id && screen === "room") screenFor(id); }); watchJobs(); }
  } catch (e) { without(e.message); }
}
film.onerror = () => { if (film.getAttribute("src")) note("The preview cannot be played", true); };

/* ---------- watch area ---------- */
let now = {running: false, log: [], devices: {}}, lastLog = 0, chosenFilm = "", asking = false;
async function showWatch() {
  fill($("wfilm"), chosenFilm, option("", "Recognise by title"), ...library().map(f => option(f.id, f.title)));
  const own = Object.entries(state.rooms);
  if (example || !room) await open(undefined, state.rooms[now.room] ? now.room : state.rooms[state.last_room] ? state.last_room : own[0]?.[0] ?? "");
  fill($("wroom"), roomId, ...(own.length ? own.map(([id, r]) => option(id, r.name || id)) : [option("", "No room yet")]));
  const steps = [["Choose what plays the film", !!state.player, "setup"], ["Build your room", own.some(([, r]) => r.devices.length), "room"], ["Add a film", library().length > 0, "films"]];
  $("ready").hidden = steps.every(s => s[1]);
  $("steps").replaceChildren(...steps.map(([text, done, where], i) => el("li", {className: done ? "done" : ""}, el("i", {textContent: done ? "✓" : i + 1}), el("span", {textContent: text}), button(done ? "Change" : "Do it", () => go(where)))));
  listWatched(); showNow(); poll();
}
function listWatched() {
  $("wroomname").textContent = room?.name ?? "No room yet";
  $("wdevices").replaceChildren(...(room?.devices ?? []).filter(d => d.enabled !== false).map(d => el("li", {}, el("div", {className: "row"},
    el("div", {}, el("strong", {textContent: d.name}), el("small", {id: "ws-" + d.id, textContent: d.via ? "" : "not connected"})), el("div", {className: "meter"}, el("i", {id: "wm-" + d.id}))))));
}
async function poll() {
  if (asking) return;
  asking = true;
  try {
    const was = now.running, got = await call("now", {since: lastLog});
    const entries = got.log;
    if (got.running && !was) { $("log").replaceChildren(); }
    now = got;
    if (entries.length) {
      lastLog = entries.at(-1).n;
      if ($("log").firstElementChild?.className === "soft") $("log").replaceChildren();
      $("log").prepend(...entries.reverse().map(e => el("li", {}, el("time", {textContent: e.t == null ? "" : clock(e.t)}),
        el("span", {textContent: e.text ?? `${e.device}: ${e.value ? Math.round(e.value * 100) + " %" : e.back ? "as before the film" : "off"}${e.why ? ", " + e.why : ""}`}))));
      while ($("log").children.length > 200) $("log").lastElementChild.remove();
    }
    live = {time: now.film_time ?? null, at: performance.now(), playing: !!now.report?.playing};
    const f = chosenFilm || now.film;
    if (screen === "watch" && f && f !== filmId) await open(f);
    if (screen === "watch" && !f) { live.time = null; }
    if (host && was !== now.running) host.postMessage({running: now.running, live: now.live});
  } catch (e) { now = {...now, trouble: e.message, report: null}; }
  asking = false;
  if (screen === "watch") showNow();
  showSide();
}
function showNow() {
  const r = now.report, f = state.films.find(f => f.id === (chosenFilm || now.film));
  $("nowapp").textContent = r ? `${r.app} is ${r.playing ? "playing" : "paused"}` : "";
  $("nowtitle").textContent = r ? r.title || "Title not revealed" : now.trouble === "No player is set up yet" ? "No player yet" : now.trouble ? "The player does not answer" : "Nothing is playing";
  $("nowtime").textContent = r && r.position != null ? "" : now.trouble && state.player ? now.trouble : "";
  $("nowmatch").textContent = !r ? "" : f ? `Effects: ${f.title}, ${f.effects} in total${r.exact ? "" : ". The position is coarse, so flashes and impacts stay off"}`
    : r.title ? "There is no effect file with this title. Choose the film below if you have it under another name." : "Choose the film below, because this app does not say what it plays.";
  const other = r?.title && chosenFilm && now.film !== chosenFilm || now.running && r?.title && f && ![f.title, ...f.aka].some(t => t.toLowerCase() === r.title.toLowerCase()) && chosenFilm;
  $("same").hidden = !other;
  if (other && $("same").dataset.is !== r.title + chosenFilm) {
    $("same").dataset.is = r.title + chosenFilm;
    $("same").replaceChildren(button(`"${r.title}" is always ${f?.title ?? "this film"}`, attempt(async () => { await call("same-title", {film: chosenFilm, title: r.title}); await reload(); note("Remembered. Next time it starts by itself."); $("same").hidden = true; showWatch(); })));
  }
  $("start").textContent = now.running ? "Stop, everything off" : "Start";
  const real = document.querySelector("[name=mode]:checked").value === "live";
  $("start").classList.toggle("live", now.running ? now.live : real);
  for (const x of [$("wfilm"), $("wroom"), ...document.querySelectorAll("[name=mode]")]) x.disabled = now.running;
  $("start").disabled = !now.running && (!roomId || !state.player || !library().length);
  $("startnote").textContent = now.error || (now.running ? now.live ? "The devices follow the film." : "Rehearsal is running, nothing is switched." : "");
  $("startnote").className = now.error ? "bad" : "soft";
  $("shift").hidden = !now.running || !now.film && !chosenFilm;
  $("shiftnow").textContent = now.shift ? `${Math.abs(now.shift).toFixed(1)} s ${now.shift > 0 ? "earlier" : "later"}` : "in time";
  $("keepshift").hidden = !now.shift;
}
$("start").onclick = attempt(async () => {
  $("start").disabled = true;
  try {
    if (now.running) { $("startnote").textContent = "Switching everything off …"; await call("stop"); }
    else {
      const real = document.querySelector("[name=mode]:checked").value === "live";
      if (real) {
        const mine = room.devices.filter(d => d.enabled !== false), ready = mine.filter(d => d.via), rest = mine.filter(d => !d.via);
        if (!await sure("Switch devices for real?", `${ready.length ? "These devices will be switched:\n" + ready.map(d => "• " + d.name).join("\n") : "No device in this room is connected yet."}${rest.length ? "\n\nNot connected, so they stay off:\n" + rest.map(d => "• " + d.name).join("\n") : ""}`, "Start live")) return;
      }
      await saved(); await savedCues();
      lastLog = 0;
      await call("start", {room: roomId, film: chosenFilm, live: real});
      state.last_room = roomId;
    }
  } finally { $("start").disabled = false; await poll(); showNow(); }
});
$("wfilm").onchange = attempt(async () => { chosenFilm = $("wfilm").value; await open(chosenFilm || now.film || ""); showNow(); });
$("wroom").onchange = attempt(async () => { await open(undefined, $("wroom").value); listWatched(); });
for (const x of document.querySelectorAll("[name=mode]")) x.onchange = showNow;
for (const b of document.querySelectorAll("[data-by]")) b.onclick = attempt(async () => { now.shift = (await call("shift", {by: +b.dataset.by})).shift; showNow(); });
$("keepshift").onclick = attempt(async () => { await call("keep-shift"); note("Remembered for this film in this app"); await poll(); });

/* ---------- jobs, visible everywhere ---------- */
let jobs = [], jobTimer = null;
const waiting = new Map();                                     // job number -> what to do when it is done
async function watchJobs() {
  clearTimeout(jobTimer);
  try { jobs = await call("jobs"); } catch { return; }
  let news = false, rewritten = false;
  for (const j of jobs) if (!["waiting", "running"].includes(j.state) && !told.has(j.id)) {
    told.add(j.id); news = true; rewritten ||= j.writes && j.film === filmId;
    note(j.state === "done" ? `${j.label}: done` : j.state === "failed" ? `${j.label}: ${j.notes.at(-1)}` : `${j.label}: stopped`, j.state === "failed");
    if (j.state === "done") waiting.get(j.id)?.();
    waiting.delete(j.id);
  }
  if (news) { await reload(); if (rewritten) await reopen(); if (screen === "films") listFilms(); if (screen === "setup") showSetup(); if (screen === "watch") showWatch(); }
  if (screen === "films") listJobs();
  showSide();
  if (jobs.some(j => ["waiting", "running"].includes(j.state))) jobTimer = setTimeout(watchJobs, 1000);
}
const told = new Set();
const meter = share => el("div", {className: "bar-line"}, el("i", {style: `width:${Math.round(share * 100)}%`}));
const progressText = j => j.state === "waiting" ? "waiting" : `${j.step} ${Math.round(j.share * 100)} %${j.left != null ? `, about ${span_(j.left)} left` : ""}`;
function listJobs() {
  $("jobs").replaceChildren(...jobs.filter(j => ["waiting", "running", "failed"].includes(j.state)).map(j => el("li", {},
    el("div", {className: "line"}, el("strong", {textContent: j.label}), el("span", {className: j.state === "failed" ? "bad" : "soft", textContent: j.state === "failed" ? j.notes.at(-1) : progressText(j)}),
      ...(j.state === "failed" ? [] : [button("Stop", attempt(async () => { await call("cancel", {job: j.id}); watchJobs(); }), {className: "push"})])),
    ...(j.state === "failed" ? [] : [meter(j.share)]), ...(j.notes.length > 1 || j.state === "running" && j.notes.length ? [el("small", {textContent: j.notes.join(" · ")})] : []))));
}
let sideIs = "";
function showSide() {
  const j = jobs.find(j => j.state === "running"), is = JSON.stringify([now.running, now.live, screen === "watch", j && progressText(j)]);
  if (is === sideIs) return;
  sideIs = is;
  $("side").replaceChildren(
    ...(now.running && screen !== "watch" ? [el("div", {className: "running"}, el("b", {textContent: now.live ? "Effects are live" : "Rehearsal is running"}), busyButton("Stop", async () => { await call("stop"); await poll(); }))] : []),
    ...(j && screen !== "films" ? [el("div", {}, el("b", {textContent: j.label}), el("span", {textContent: progressText(j)}), meter(j.share))] : []));
}

/* ---------- films area ---------- */
let openFilm = null;
function showFilms() { $("sharedfirst").checked = state.shared_first; closeOffer(); listFilms(); listShelf(); watchJobs(); }
const service = () => state.services[state.ai.use];
function listFilms() {
  listJobs();
  const own = library();
  $("filmlist").replaceChildren(...(own.length ? [] : [el("li", {className: "soft", textContent: "No film of your own yet. The example can be looked at right away."})]), ...own.map(filmRow), ...state.films.filter(f => f.example).map(filmRow));
}
function filmRow(f) {
  const look = button("Look at the effects", attempt(async () => { await open(f.id); go("room"); }));
  const facts = [clock(f.duration), `${f.effects} effects`, f.example ? "example" : f.directed ? "with AI direction" : "measured only", ...(f.edited ? ["changed by hand"] : []), ...(f.there ? [] : ["no film file"])];
  const li = el("li", {}, el("div", {className: "top"}, el("div", {}, el("strong", {textContent: (f.series ? f.series + ": " : "") + f.title}), el("small", {textContent: facts.join(" · ")})),
    ...(!f.example && f.there ? [button(f.directed ? "Ask the AI again" : f.stopped ? "Go on with the AI" : "Add AI direction", attempt(() => direct(f)))] : []), look,
    ...(f.example ? [] : [busyButton("Share", () => share(f))]),
    ...(f.example ? [] : [button(openFilm === f.id ? "Close" : "More", () => { openFilm = openFilm === f.id ? null : f.id; listFilms(); })])));
  if (openFilm === f.id) {
    const title = el("input", {value: f.title}), aka = el("input", {value: f.aka.join("; "), placeholder: "separated by semicolons"}), series = el("input", {value: f.series, placeholder: "only for episodes"});
    const form = el("form", {}, el("div", {className: "fields"}, el("label", {}, "Title", title), el("label", {}, "Other titles, as players report them", aka), el("label", {}, "Series", series)),
      el("div", {className: "line"}, el("button", {textContent: "Save"}),
        ...(f.there ? [button("Measure again without AI", attempt(async () => { if (!f.directed && !f.edited || await sure("Measure again?", `The effects ${f.directed ? "from the AI " : ""}are replaced by measured ones only.${byHand(f)}`, "Measure again")) { await call("direct", {film: f.id, how: "measure"}); watchJobs(); } })),
          button("Pictures for another AI", attempt(async () => { await call("direct", {film: f.id, how: "stills"}).then(r => waiting.set(r.job, () => call("show", {film: f.id}))); watchJobs(); }), {title: "Writes a picture per scene and the questions, so that any AI or a person can answer them by hand"}),
          ...(f.answer ? [button("Use answer.json", attempt(async () => { if (!f.edited || await sure("Use answer.json?", "The effects are made anew from the answer." + byHand(f), "Use it")) { await call("direct", {film: f.id, how: "answer"}); watchJobs(); } }))] : [])]
          : [button("Choose the film file", attempt(() => link(f)))]),
        busyButton("Look for shared effects", () => sharedFor(f)),
        ...(f.before ? [button("Go back to the version before", attempt(async () => { await savedCues(); await call("swap-version", {film: f.id}); await reload(); if (filmId === f.id) await reopen(); listFilms(); note("The version before is back. The same button returns to the newer one."); }), {title: "The effects before the last analysis or the last shared file"})] : []),
        button("Remove from the library", attempt(async () => { if (await sure(`Remove "${f.title}"?`, "The effect file is deleted. The film itself stays where it is.", "Remove")) { await call("forget-film", {film: f.id}); if (filmId === f.id) await open(""); openFilm = null; await reload(); listFilms(); } }), {className: "push"})));
    form.onsubmit = attempt(async e => { e.preventDefault(); await call("edit-film", {film: f.id, title: title.value, aka: aka.value.split(";"), series: series.value}); await reload(); openFilm = null; listFilms(); note("Saved"); });
    li.append(form);
  }
  return li;
}
async function direct(f) {
  const s = service();
  if (!s) { if (await sure("No AI chosen yet", "Choose an AI service or a model on your own computer in the setup first.", "Go to the setup")) go("setup"); return; }
  const mine = state.ai.services[state.ai.use] ?? {}, model = mine.model || s.model, asks = Math.ceil((f.scenes || 1) / s.per_request);
  if (!model) { go("setup"); throw new Error("Choose a model first"); }
  const size = f.scenes ? `${f.scenes} scenes in ${asks} questions, answered by ${model}.` : `Answered by ${model}.`;
  await savedCues();
  const local = s.local || state.ai.use === "custom" && /localhost|127\.0\.0\.1|\.local|\/\/(10|192\.168)\./.test(mine.url || s.url);
  const text = (local ? `${size}\n\nThe model runs on your own equipment; no picture leaves it. This can take hours for a whole film. It can be stopped and continued later.`
    : `${size}\n\nOne picture per scene (six small stills) is sent to ${s.label}. The service bills this to your account there.`) + byHand(f);
  if (await sure(`AI direction for "${f.title}"`, text, "Start")) { await call("direct", {film: f.id, how: "ai"}); watchJobs(); }
}
const link = async f => { const path = await pick(); if (path) { const r = await call("link-film", {film: f.id, path}); await reload(); if (r.note) note(r.note, true); shown = null; screen === "films" ? listFilms() : showRoom(); } };
const byHand = f => state.films.find(x => x.id === f.id)?.edited ? "\n\nYou have changed effects of this film by hand. They are not part of the new version, but the present one is kept: \"More\", then \"Go back to the version before\"." : "";
$("addfilm").onclick = attempt(async () => {
  const path = await pick();
  if (!path) return;
  $("addfilm").disabled = true;
  try {
    const r = await call("shared-for", {path});
    if (!r.matches.length) return await add(path);
    offer(`Somebody has already shared effects for "${r.title}"`, r.matches, {path}, [button("Analyse the film myself", attempt(async () => { closeOffer(); await add(path); }))]);
  } finally { $("addfilm").disabled = false; }
});
async function add(path) {
  const r = await call("add-film", {path});
  if (r.film) { await reload(); note("Added to the library"); listFilms(); } else watchJobs();
}

/* ---------- shared effect files ---------- */
const about = m => [clock(m.duration), `${m.effects} effects`, m.directed ? "with AI direction" : "measured only", ...(m.edited ? ["refined by hand"] : [])].join(" · ");
const fullTitle = m => (m.series ? m.series + ": " : "") + m.title;
const closeOffer = () => $("offer").replaceChildren();
function offer(title, matches, target, more = []) {
  $("offer").replaceChildren(el("section", {}, el("h2", {textContent: title}), el("ul", {}, ...matches.map(m => el("li", {}, el("div", {}, el("strong", {textContent: fullTitle(m)}),
    el("small", {textContent: about(m)}), Math.abs(m.differs) > 5 ? el("small", {className: "bad", textContent: `Your film is ${span_(Math.abs(m.differs))} ${m.differs > 0 ? "longer" : "shorter"}. It is probably another cut, so the effects may come at the wrong time.`}) : ""),
    busyButton("Use these effects", () => take(m, target))))), el("div", {className: "line"}, ...more, button("Cancel", closeOffer))));
  scrollTo(0, 0);
}
async function take(m, target) {
  await savedCues();
  const r = await call("take-shared", {file: m.file, ...target});
  closeOffer(); await reload();
  if (r.film === filmId) await reopen();
  if (shelf) shelf = await call("shared").catch(() => shelf);
  listFilms(); listShelf();
  note(r.note || `"${fullTitle(m)}" is ready. Nothing had to be analysed.`, !!r.note);
}
async function sharedFor(f) {
  const r = await call("shared-for", {film: f.id});
  if (!r.matches.length) return note(`Nobody has shared effects for "${f.title}" yet`);
  offer(`Shared effects for "${f.title}"`, r.matches, {film: f.id});
  $("offer").querySelector("h2").after(el("p", {className: "soft", textContent: "They replace the present effects of this film. The present version is kept and can be brought back."}));
}
let shelf = null;
async function browse() {
  shelf = await call("shared");
  $("shelf").hidden = false; $("browse").hidden = true;
  listShelf();
}
function listShelf() {
  if (!shelf) return;
  const asked = $("sharedsearch").value.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = shelf.filter(m => asked.every(w => [m.title, m.series, ...m.aka].join(" ").toLowerCase().includes(w)));
  $("sharedlist").replaceChildren(...hits.slice(0, 100).map(m => el("li", {}, el("div", {}, el("strong", {textContent: fullTitle(m)}), el("small", {textContent: about(m)})),
    m.mine ? el("small", {textContent: "in your library"}) : busyButton("Add", () => take(m, {})))),
    ...(hits.length > 100 ? [el("li", {className: "soft", textContent: `${hits.length - 100} more. Type a title to narrow the list.`})] : hits.length ? [] : [el("li", {className: "soft", textContent: shelf.length ? "Nothing with this title yet." : "The collection is still empty."})]));
}
$("browse").onclick = attempt(async () => { $("browse").disabled = true; try { await browse(); } finally { $("browse").disabled = false; } });
$("sharedsearch").oninput = listShelf;
$("sharedfirst").onchange = attempt(() => call("shared-first", {on: $("sharedfirst").checked}));

async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; }
  catch { $("share").querySelector("details").open = true; $("sharetext").select(); return document.execCommand("copy"); }
}
async function share(f) {
  await savedCues();
  const r = await call("share", {film: f.id}), d = $("share");
  d.querySelector("h2").textContent = `Share the effects for "${f.title}"`;
  $("sharefacts").textContent = r.same ? "Exactly this version is already in the shared collection. There is nothing left to do."
    : `${r.there ? "The collection already has effects for this film. Yours would be proposed as an improvement." : "Everybody who has this film can then use your effects without analysing it."}\n\nThe titles, the names of the scenes, the ${r.effects} effects and their notes${r.timing ? ", as well as the time shift for the apps you watch it in," : ""} become public, together with your GitHub name. The film, pictures from it, your devices and your room are not in the file.${r.trouble ? "\n\n" + r.trouble + ". So it is not known whether somebody has shared this film already." : ""}`;
  $("sharetext").value = r.text;
  const copied = el("small", {className: "good"});
  $("sharesteps").hidden = $("shareterms").hidden = r.same;
  $("sharesteps").replaceChildren(
    el("li", {}, button("Copy the file", async () => copied.textContent = await copy(r.text) ? "Copied" : "Select the text below and copy it"), " ", copied),
    el("li", {}, el("a", {href: r.address, target: "_blank", rel: "noreferrer", textContent: "Open the page on GitHub"}), " and sign in. An account there is free."),
    el("li", {}, r.there ? "Replace the text in the large field with the copied one." : "Paste into the large field. The name of the file above it is ", ...(r.there ? [] : [el("code", {textContent: r.file}), "."])),
    el("li", {textContent: "Confirm with the green button and propose the change. As soon as it is accepted, everybody finds it here."}));
  $("reveal").onclick = attempt(() => call("reveal", {film: f.id}));
  d.showModal();
}

/* ---------- setup area ---------- */
let draftPlayer = null, draftHub = null, draftAi = null;
function showSetup() { listFound(); playerForm(); listHubs(); aiForm(); listTools(); }
const result = () => el("output", {className: "result"});
const say = (out, text, bad) => { out.textContent = text; out.className = "result " + (bad ? "bad" : "good"); };
const field = (label, value, more = {}) => { const input = el("input", {value: value ?? "", autocomplete: "off", spellcheck: false, ...more}); return [el("label", {}, label, input), input]; };

$("discover").onclick = async () => {
  $("discover").disabled = true; $("found").replaceChildren(el("li", {className: "soft", textContent: "Searching, about 5 seconds …"}));
  try { state.found = await call("discover"); } catch (e) { note(e.message, true); }
  $("discover").disabled = false; listFound();
};
function listFound() {
  if (!state.found) return $("found").replaceChildren();
  $("found").replaceChildren(...(state.found.length ? state.found.map(f => {
    const where = f.target ?? f.url ?? f.host, hub = state.drivers[f.kind]?.needs_connection;
    const known = f.player ? state.player?.type === f.kind && [state.player.host, state.player.url].includes(where) : hub && Object.values(state.connections).some(c => c.type === f.kind && [c.url, c.host].includes(where));
    const warn = f.ready === false ? ". Network debugging is still off on this device" : "";
    const act = f.player ? button("Use as player", attempt(async () => {
        if (f.kind === "android") { await call("save-player", {type: "android", fields: {host: f.host}}); await reload(); listFound(); playerForm(); note("Saved as player"); }
        else { draftPlayer = {type: f.kind, url: f.url}; playerForm(); $("playerform").scrollIntoView({behavior: "smooth", block: "center"}); }
      })) : hub ? button("Set up", () => { draftHub = {type: f.kind, url: f.url, host: f.host, port: f.port}; listHubs(); $("hubs").lastElementChild.scrollIntoView({behavior: "smooth", block: "center"}); })
      : button("Add to the room", attempt(async () => { await go("room"); addDevice(f.kind.startsWith("shelly") ? "fan_plug" : "bulb", undefined, undefined, {name: f.name, via: f.kind, target: f.target}); note("Added. Check the kind of device, then drag it to its place in the room."); }));
    return el("li", {}, el("span", {}, el("b", {textContent: f.name}), el("br"), el("small", {textContent: `${f.what}, ${where}${warn}`})), known ? el("span", {className: "good", textContent: "in use", style: "flex:none"}) : act);
  }) : [el("li", {className: "soft", textContent: "Nothing answered. Both sides must be on the same network."})]));
}
function playerForm() {
  const p = draftPlayer ?? state.player ?? {type: ""}, kind = state.players[p.type], type = el("select", {}, option("", "None"), ...Object.entries(state.players).map(([id, k]) => option(id, k.label)));
  type.value = p.type;
  type.onchange = () => { draftPlayer = type.value === state.player?.type ? null : {type: type.value}; playerForm(); };
  const out = result(), inputs = {}, same = state.player?.type === p.type;
  const hubs = p.type === "android" ? Object.entries(state.connections).filter(([, c]) => c.type === "homeassistant") : [], through = el("select", {}, option("", "Directly over the network"), ...hubs.map(([n]) => option(n, `Through Home Assistant (${n})`)));
  through.value = hubs.length && p.via || "";
  through.onchange = () => { draftPlayer = {...p, via: through.value}; playerForm(); };
  const asked = through.value ? [{key: "device", label: "Entity of the player in Home Assistant", example: "media_player.shield"}] : kind?.fields ?? [];
  const fields = asked.map(f => {
    const secret = f.key === "secret", [label, input] = field(f.label + (f.optional ? " (optional)" : ""), secret ? "" : p[f.key], {type: secret ? "password" : "text", placeholder: secret && same && p.has_secret ? "saved, leave empty to keep it" : f.example ?? ""});
    inputs[f.key] = input; return label;
  });
  const save = el("button", {textContent: p.type ? "Save and test" : "Save"}), form = $("playerform");
  form.replaceChildren(el("div", {className: "fields"}, el("label", {}, "Kind", type), ...(hubs.length ? [el("label", {}, "Reached", through)] : []), ...fields), ...(kind?.note && !through.value ? [el("p", {className: "soft", textContent: kind.note})] : []), el("div", {className: "line"}, save, out));
  form.onsubmit = async e => {
    e.preventDefault(); save.disabled = true; say(out, "One moment …");
    try {
      const {secret, ...rest} = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value]));
      await call("save-player", {type: p.type, fields: {...(p.port ? {port: p.port} : {}), via: through.value, ...rest}, secret: secret ?? ""});
      draftPlayer = null; await reload(); listFound();
      if (p.type) say(out, (await call("check", {what: "player"})).text); else say(out, "Saved");
    } catch (err) { say(out, err.message, true); }
    save.disabled = false;
  };
}
function listHubs() {
  fill($("addhub"), "", option("", "Add a hub"), ...Object.entries(state.drivers).filter(([, d]) => d.connect).map(([id, d]) => option(id, d.label)));
  $("addhub").onchange = () => { if ($("addhub").value) { draftHub = {type: $("addhub").value}; listHubs(); } };
  const items = Object.entries(state.connections).map(([name, c]) => hubRow(name, c));
  if (draftHub) items.push(hubRow("", draftHub));
  $("hubs").replaceChildren(...(items.length ? items : [el("li", {className: "soft", textContent: "No hub yet."})]));
}
function hubRow(name, c) {
  const d = state.drivers[c.type], out = result(), inputs = {};
  const fields = Object.entries(d.connect).map(([key, text]) => {
    const secret = key === "secret", [label, input] = field(text, secret ? "" : c[key], {type: secret ? "password" : "text", placeholder: secret && c.has_secret ? "saved, leave empty to keep it" : ""});
    inputs[key] = input; return label;
  });
  const save = el("button", {textContent: "Save and test"}), form = el("form", {}, el("div", {className: "fields"}, ...fields));
  const pair = c.type !== "hue" ? [] : [busyButton("Get a key from the bridge", async () => { const r = await call("pair-hue", {url: inputs.url.value}); draftHub = null; await reload(); listHubs(); note((await call("check", {what: "connection", name: r.name})).text); })];
  form.append(...(pair.length ? [el("p", {className: "soft", textContent: "Press the round button on the bridge, then within 30 seconds the button here. The key is saved by itself."})] : []), el("div", {className: "line"}, ...pair, save,
    ...(name ? [button("Remove", attempt(async () => { if (await sure(`Remove ${d.label}?`, "Devices that use it stay in the rooms but are not switched any more.", "Remove")) { await call("forget-connection", {name}); await reload(); listHubs(); } }))] : [button("Cancel", () => { draftHub = null; listHubs(); })]), out));
  form.onsubmit = async e => {
    e.preventDefault(); save.disabled = true; say(out, "One moment …");
    try {
      const {secret, ...rest} = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value]));
      const r = await call("save-connection", {type: c.type, fields: rest, secret: secret ?? "", name});
      await reload(); const text = (await call("check", {what: "connection", name: r.name})).text;
      if (!name) { draftHub = null; listHubs(); note(text); } else say(out, text);
    } catch (err) { say(out, err.message, true); }
    save.disabled = false;
  };
  return el("li", {}, name ? el("details", {}, el("summary", {}, el("b", {textContent: d.label}), el("small", {textContent: `${name}, ${c.url ?? c.host ?? ""}`})), form) : el("div", {}, el("b", {textContent: d.label}), form));
}
let modelNames = {};
function aiForm() {
  const use = draftAi ?? state.ai.use, s = state.services[use], mine = state.ai.services[use] ?? {}, form = $("aiform"), out = result();
  const group = (label, fit) => el("optgroup", {label}, ...Object.entries(state.services).filter(([id, x]) => fit(id, x)).map(([id, x]) => option(id, x.label)));
  const kind = el("select", {}, option("", "No AI, measuring only"), group("Online, billed by the service", (id, x) => !x.local && id !== "custom"), group("On your own computer or network", (id, x) => x.local || id === "custom"));
  kind.value = use; kind.onchange = () => { draftAi = kind.value; aiForm(); };
  const parts = [el("label", {}, "Service", kind)];
  let url, key, model;
  if (s) {
    if (s.local || s.ask_url) { const [l, i] = field("Address", mine.url || s.url); url = i; parts.push(l); }
    if (s.key) { const [l, i] = field(s.key, "", {type: "password", placeholder: mine.has_secret ? "saved, leave empty to keep it" : ""}); key = i; parts.push(l); }
    const [l, i] = field("Model", mine.model || s.model, {placeholder: "e.g. from the list"}); model = i; parts.push(l);
    const list = el("datalist", {id: "models"}, ...(modelNames[use] ?? []).map(m => option(m, m))); model.setAttribute("list", "models"); parts.push(list);
  }
  const store = () => call("save-ai", {use, model: model?.value.trim() ?? "", url: url?.value.trim() ?? "", secret: key?.value ?? ""}).then(reload).then(() => { draftAi = null; });
  const needs = use === "claude" && !state.claude_ready;
  const line = el("div", {className: "line"}, el("button", {textContent: "Save"}), ...(!s || needs ? [] : [
    busyButton("Show models", async () => { say(out, "Asking for the models …"); try { await store(); modelNames[use] = (await call("models")).models; aiForm(); note(`${modelNames[use].length} models. Choose one in the model field; it must be able to look at pictures.`); } catch (e) { say(out, e.message, true); } }),
    busyButton("Test with one scene", async () => { say(out, "Showing it one scene from the example …"); try { await store(); const r = await call("check", {what: "ai"}); say(out, `${r.text} (${r.seconds} s per scene)`); } catch (e) { say(out, e.message, true); } })]), out);
  form.replaceChildren(el("div", {className: "fields"}, ...parts), ...(needs ? [el("div", {className: "line"}, el("span", {className: "soft", textContent: "Claude needs Anthropic's library, a one-time download from the Python package index."}), busyButton("Install it", async () => { await store(); await call("install-claude"); watchJobs(); }))] : []),
    ...(s ? [el("p", {className: "soft", textContent: s.local || use === "custom" ? `${s.note}. The pictures go only to this address.` : `For every scene of a film one picture is sent to ${s.label}. The test sends one picture from the example.`})] : []), line);
  form.onsubmit = async e => { e.preventDefault(); try { await store(); aiForm(); note("Saved"); } catch (err) { say(out, err.message, true); } };
}
function listTools() {
  const need = {ffmpeg: "reads films", adb: "asks Android TV, Fire TV and Nvidia Shield"};
  $("tools").replaceChildren(...Object.entries(need).map(([t, why]) => el("li", {}, el("span", {}, el("b", {textContent: t}), ` ${why}`), el("span", {className: state.tools[t] ? "good" : "bad", style: "flex:none", textContent: state.tools[t] ? "found" : "missing"}))));
  $("quit").hidden = !!host;
}
$("showhome").onclick = attempt(() => call("show"));
$("quit").onclick = attempt(async () => { await saved(); await savedCues(); await call("quit"); document.body.replaceChildren(el("p", {style: "padding:40px", textContent: "CineHomeFX has ended. You can close this window."})); });

/* ---------- loop ---------- */
let before = performance.now();
function tick(ts) {
  const dt = Math.min(.1, (ts - before) / 1000);
  before = ts;
  requestAnimationFrame(tick);
  if (screen !== "room" && screen !== "watch") return;
  if (film.hidden && fake.playing && screen === "room") { fake.t = Math.min(doc?.duration ?? 0, fake.t + dt); if (fake.t >= (doc?.duration ?? 0)) fake.playing = false; }
  const t = time();
  drawRoom(t, dt);
  if (screen === "watch") {
    const r = now.report;
    if (r && r.position != null) $("nowtime").textContent = clock(r.position + (r.playing ? (performance.now() - live.at) / 1000 : 0)) + (doc && live.time !== null ? ` of ${clock(doc.duration)}` : "");
    for (const d of room?.devices ?? []) {
      const m = $("wm-" + d.id), s = $("ws-" + d.id); if (!m) continue;
      const f = sense(d.id, t);
      m.style.width = f.level * 100 + "%"; m.style.background = f.step ? f.step.color ?? COLOR[f.step.effect] : "";
      const text = f.step ? f.step.note || state.effects[f.step.effect] : d.via ? "ready" : "not connected";
      if (s.textContent !== text) s.textContent = text;
    }
    return;
  }
  if (!doc) return;
  const w = windowAt(t);
  if (!grip && (w[0] !== win[0] || w[1] !== win[1])) drawLanes();
  if (film.hidden) { if (document.activeElement !== $("scrub")) $("scrub").value = t; $("play").textContent = fake.playing ? "Pause" : `Play without a picture (${clock(t)})`; }
  const lane = document.querySelector(".lane"), head = $("head");
  if (lane && head) head.style.left = lane.offsetLeft + (t - win[0]) / (win[1] - win[0]) * lane.clientWidth + "px";
  for (const d of room?.devices ?? []) {
    const f = d.enabled === false ? {level: 0} : sense(d.id, t), m = $("m-" + d.id), s = $("s-" + d.id);
    if (m) { m.style.width = f.level * 100 + "%"; m.style.background = f.step ? f.step.color ?? COLOR[f.step.effect] : ""; }
    const text = f.step ? f.step.note || state.effects[f.step.effect] : info(d).label;
    if (s && s.textContent !== text) s.textContent = text;
  }
  const scene = doc.scenes?.find(s => s.t <= t && t < s.end)?.setting ?? "", active = [...new Set(doc.events.filter(e => e.t <= t && t < e.t + e.dur).map(e => state.effects[e.effect]))].join(", ");
  if ($("now").dataset.is !== scene + active) { $("now").dataset.is = scene + active; $("now").replaceChildren(el("b", {textContent: scene}), active ? (scene ? ": " : "") + active : ""); }
}

/* ---------- start ---------- */
for (const b of document.querySelectorAll("[data-go]")) b.onclick = () => go(b.dataset.go);
$("rooms").onchange = attempt(async e => { await open(undefined, e.target.value); showRoom(); });
$("rfilm").onchange = attempt(async e => { await open(e.target.value); showRoom(); });
$("add").onchange = e => { if (e.target.value) addDevice(e.target.value); e.target.value = ""; };
$("span").onchange = e => { span = +e.target.value; drawLanes(); showCue(); };
$("addfx").onchange = e => {
  const fx = e.target.value, [dur, level, color] = NEW[fx] ?? []; e.target.value = "";
  if (!doc || !dur) return;
  if (view !== "cues") document.querySelector("[data-view=cues]").click();
  addCue({t: cents(Math.max(0, Math.min(doc.duration - dur, time()))), dur, effect: fx, level, ...(color ? {color} : {})});
};
for (const b of document.querySelectorAll("[data-view]")) b.onclick = () => { view = b.dataset.view; document.querySelectorAll("[data-view]").forEach(x => x.setAttribute("aria-pressed", x === b)); drawLanes(); showCue(); };
for (const b of undoButtons) b.onclick = undo;
$("newroom").onclick = attempt(async () => { const r = await call("new-room", {name: "New room"}); await reload(); await open(undefined, r.room); showRoom(); $("rname").select(); });
$("delroom").onclick = attempt(async () => {
  if (!await sure(`Delete "${room.name}"?`, "The room and the position of its devices are deleted. This cannot be undone.", "Delete")) return;
  clearTimeout(saveTimer); saveTimer = null; await call("delete-room", {room: roomId}); room = null; roomId = ""; await reload(); showRoom();
});
$("rname").onfocus = () => room && remember();
$("rname").oninput = () => { room.name = $("rname").value; touch(false); };
$("rw").onchange = () => resize("w", $("rw"));
$("rd").onchange = () => resize("d", $("rd"));
$("seatmore").onclick = () => {
  remember();
  const last = room.seats[room.seats.length - 1];
  room.seats.push({x: Math.round(Math.min(room.size.w, last.x + .8) * 100) / 100, y: last.y});
  selected = "seat:" + (room.seats.length - 1); fillSetup(); listDevices(); touch();
};
$("seatless").onclick = () => {
  if (room.seats.length < 2) return;
  remember();
  room.seats.splice(selected?.startsWith?.("seat:") ? +selected.slice(5) : room.seats.length - 1, 1);
  selected = null; fillSetup(); touch();
};
$("play").onclick = () => { if (fake.t >= doc.duration) fake.t = 0; fake.playing = !fake.playing; };
$("scrub").oninput = () => fake.t = +$("scrub").value;
$("linkfilm").onclick = attempt(() => link(state.films.find(f => f.id === filmId)));
addEventListener("beforeunload", () => { saved(); savedCues(); });

(async () => {
  await reload();
  fill($("add"), "", option("", "Add a device"), ...Object.entries(state.catalog).map(([id, c]) => option(id, c.label)));
  fill($("addfx"), "", option("", "Add an effect"), ...Object.entries(state.effects).filter(([fx]) => fx !== "clear").map(([fx, label]) => option(fx, label)));
  go(state.opened ? "room" : "watch");
  requestAnimationFrame(tick);
  watchJobs();
  setInterval(() => { if (screen === "watch" || now.running) poll(); }, 1000);
})().catch(e => note(e.message, true));
