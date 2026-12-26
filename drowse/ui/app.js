"use strict";
// The Drowse window. Plain JavaScript; it talks only to the app on this computer.

const $ = (s, root = document) => root.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...kids.flat().filter((k) => k != null && k !== false));
  return node;
};
const svg = (tag, attrs = {}) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};
const get = async (path) => (await fetch(path, { cache: "no-store" })).json();
const post = async (path, body = {}) => {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const answer = await r.json();
  if (!r.ok) throw new Error(answer.error || r.statusText);
  return answer;
};

// Inside the Drowse app: one page at a time, chosen by the app, without this sidebar.
const EMBEDDED = new URLSearchParams(location.search).has("embedded");
if (EMBEDDED) document.documentElement.classList.add("embedded");
let S = null; // full state
let L = {}; // live state
let browserList = [];

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 1800);
}

// --- time helpers ---
const minutesOf = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + m; };
const hhmm = (mins) => `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
const clockTime = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
const position = (s) => {
  const t = Math.floor(s), h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, x = String(t % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${x}` : `${m}:${x}`;
};
const duration = (sec) => (sec >= 90 ? `${Math.round(sec / 60)} min` : `${Math.max(0, Math.round(sec))} s`);
function inNight(settings, date = new Date()) {
  const start = minutesOf(settings.night_start), end = minutesOf(settings.night_end);
  const now = date.getHours() * 60 + date.getMinutes();
  if (start === end) return true;
  return start < end ? now >= start && now < end : now >= start || now < end;
}
const nightOf = (iso) => { const d = new Date(iso); if (d.getHours() < 12) d.setDate(d.getDate() - 1); return d; };
const dayLabel = (iso) => nightOf(iso).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

// --- saving settings, a moment after the last change ---
let pending = {};
function save(changes) {
  Object.assign(pending, changes);
  Object.assign(S.settings, changes);
  clearTimeout(save.timer);
  save.timer = setTimeout(async () => {
    const body = pending;
    pending = {};
    try {
      S.settings = await post("/api/settings", body);
      toast("Saved");
    } catch (error) {
      toast(`Not saved: ${error.message}`);
    }
    refresh();
  }, 450);
}

// --- the dial ---
function knob(container, o) {
  const size = 132, r = 52, c = size / 2, sweep = 270;
  const box = el("div");
  const dial = svg("svg", { class: "knob", viewBox: `0 0 ${size} ${size}`, role: "slider", tabindex: "0", "aria-label": o.label });
  const point = (deg, radius = r) => [c + radius * Math.sin((deg * Math.PI) / 180), c - radius * Math.cos((deg * Math.PI) / 180)];
  const arc = (from, to) => {
    const [x1, y1] = point(from), [x2, y2] = point(to);
    return `M${x1} ${y1}A${r} ${r} 0 ${to - from > 180 ? 1 : 0} 1 ${x2} ${y2}`;
  };
  const track = svg("path", { class: "track", d: arc(-135, 135), fill: "none", "stroke-width": 9, "stroke-linecap": "round" });
  const value = svg("path", { class: "value", fill: "none", "stroke-width": 9, "stroke-linecap": "round" });
  const thumb = svg("circle", { class: "thumb", r: 8 });
  const big = svg("text", { x: c, y: c + 4, "text-anchor": "middle" });
  const unit = svg("text", { class: "unit", x: c, y: c + 24, "text-anchor": "middle" });
  dial.append(track, value, thumb, big, unit);
  const label = el("div", { class: "knob-label" }, o.label);
  const note = el("p", { class: "knob-note" });
  box.append(dial, label, note);
  container.replaceChildren(box);

  let current = o.value;
  const angleOf = (v) => -135 + ((v - o.min) / (o.max - o.min)) * sweep;
  const snap = (v) => Math.min(o.max, Math.max(o.min, Math.round(v / o.step) * o.step));
  function draw() {
    const a = angleOf(current);
    value.setAttribute("d", a > -134.5 ? arc(-135, a) : "");
    const [x, y] = point(a);
    thumb.setAttribute("cx", x);
    thumb.setAttribute("cy", y);
    const [text, u] = o.format(current);
    big.textContent = text;
    unit.textContent = u;
    dial.setAttribute("aria-valuemin", o.min);
    dial.setAttribute("aria-valuemax", o.max);
    dial.setAttribute("aria-valuenow", current);
    dial.setAttribute("aria-valuetext", `${text} ${u}`);
    dial.classList.toggle("locked", Boolean(o.locked));
    dial.setAttribute("aria-readonly", o.locked ? "true" : "false");
    note.textContent = typeof o.note === "function" ? o.note(current) : o.note || "";
  }
  function set(v) {
    if (o.locked) return;
    v = snap(v);
    if (v !== current) {
      current = v;
      draw();
      o.change(v);
    }
  }
  function fromPointer(event) {
    const rect = dial.getBoundingClientRect();
    let deg = (Math.atan2(event.clientX - rect.left - rect.width / 2, -(event.clientY - rect.top - rect.height / 2)) * 180) / Math.PI;
    deg = Math.max(-135, Math.min(135, deg));
    set(o.min + ((deg + 135) / sweep) * (o.max - o.min));
  }
  dial.addEventListener("pointerdown", (e) => { if (o.locked) return; dial.setPointerCapture(e.pointerId); fromPointer(e); });
  dial.addEventListener("pointermove", (e) => { if (dial.hasPointerCapture(e.pointerId)) fromPointer(e); });
  dial.addEventListener("wheel", (e) => { if (o.locked) return; e.preventDefault(); set(current + (e.deltaY < 0 ? o.step : -o.step)); }, { passive: false });
  dial.addEventListener("keydown", (e) => {
    const big = o.step * 5;
    const moves = { ArrowUp: o.step, ArrowRight: o.step, ArrowDown: -o.step, ArrowLeft: -o.step, PageUp: big, PageDown: -big };
    if (e.key in moves) set(current + moves[e.key]);
    else if (e.key === "Home") set(o.min);
    else if (e.key === "End") set(o.max);
    else return;
    e.preventDefault();
  });
  draw();
  return { update(next) { Object.assign(o, next); if ("value" in next) current = next.value; draw(); } };
}

function knobs(root) {
  const s = S.settings, learned = S.learned || {};
  const smart = s.smart_first && learned.minutes;
  const minutes = (v) => [String(v), v === 1 ? "minute" : "minutes"];
  knob($("#k-first", root) || root.querySelector("[data-k=first]"), {
    label: "First check", min: 5, max: 120, step: 5,
    value: smart ? learned.minutes : s.first_check_min, locked: Boolean(smart), format: minutes,
    note: smart ? `Learned from ${learned.nights} nights` : "After something starts playing",
    change: (v) => save({ first_check_min: v }),
  });
  knob($("#k-interval", root) || root.querySelector("[data-k=interval]"), {
    label: "Then every", min: 5, max: 60, step: 5, value: s.interval_min, format: minutes,
    note: "After each time you answer", change: (v) => save({ interval_min: v }),
  });
  knob($("#k-answer", root) || root.querySelector("[data-k=answer]"), {
    label: "Time to answer", min: 15, max: 300, step: 15, value: s.bar_seconds,
    format: (v) => (v < 60 ? [String(v), "seconds"] : [`${Math.floor(v / 60)}:${String(v % 60).padStart(2, "0")}`, "minutes"]),
    note: "How long the bar takes to cross", change: (v) => save({ bar_seconds: v }),
  });
  const undo = $("#k-undo", root) || root.querySelector("[data-k=undo]");
  if (undo) knob(undo, {
    label: "After “good night”", min: 5, max: 60, step: 5, value: s.undo_seconds, format: (v) => [String(v), "seconds"],
    note: "Time to take it back", change: (v) => save({ undo_seconds: v }),
  });
  const duck = $("#k-duck", root) || root.querySelector("[data-k=duck]");
  if (duck) knob(duck, {
    label: "Volume while asking", min: 10, max: 100, step: 5, value: Math.round(s.duck_volume * 100), format: (v) => [String(v), "%"],
    note: "So the microphone hears you", change: (v) => save({ duck_volume: v / 100 }),
  });
  const note = $("#smart-note");
  if (note) {
    note.textContent = learned.minutes
      ? `You usually fall asleep about ${learned.minutes} minutes in, going by your last ${learned.nights} nights. The first check goes there: half the time you'll still be awake to answer it, half the time you'll already be asleep, and each night sharpens the estimate.`
      : `Drowse learns once it has ${learned.needed || 3} nights where you fell asleep; ${learned.nights || 0} so far. Until then it uses the dial below.`;
  }
}

// --- the night-hours ring ---
function ring(container) {
  const size = 270, c = size / 2, r = 88;
  const box = svg("svg", { viewBox: `0 0 ${size} ${size}`, role: "group", "aria-label": "On-duty hours" });
  const point = (mins, radius = r) => { const a = (mins / 1440) * 2 * Math.PI; return [c + radius * Math.sin(a), c - radius * Math.cos(a)]; };
  box.append(svg("circle", { cx: c, cy: c, r, fill: "none", stroke: "var(--line)", "stroke-width": 14 }));
  for (let h = 0; h < 24; h++) {
    const [x1, y1] = point(h * 60, r + 12), [x2, y2] = point(h * 60, r + (h % 6 ? 15 : 19));
    box.append(svg("line", { x1, y1, x2, y2, stroke: "var(--faint)", "stroke-width": 1 }));
  }
  for (const h of [0, 6, 12, 18]) {
    const [x, y] = point(h * 60, r + 34);
    const t = svg("text", { x, y: y + 4, "text-anchor": "middle", fill: "var(--faint)", "font-size": 11 });
    t.textContent = hhmm(h * 60);
    box.append(t);
  }
  const span = svg("path", { fill: "none", stroke: "var(--amber)", "stroke-width": 14, "stroke-linecap": "round" });
  const label = svg("text", { x: c, y: c - 2, "text-anchor": "middle", fill: "var(--text)", "font-size": 19, "font-weight": 600 });
  const sub = svg("text", { x: c, y: c + 20, "text-anchor": "middle", fill: "var(--soft)", "font-size": 12 });
  box.append(span, label, sub);
  const values = { night_start: minutesOf(S.settings.night_start), night_end: minutesOf(S.settings.night_end) };
  const handles = {};
  for (const key of ["night_start", "night_end"]) {
    const h = svg("circle", { class: "handle", r: 11, tabindex: 0, role: "slider", "aria-label": key === "night_start" ? "On duty from" : "Until" });
    handles[key] = h;
    box.append(h);
    const set = (mins) => {
      values[key] = ((Math.round(mins / 15) * 15) % 1440 + 1440) % 1440;
      draw();
      save({ [key]: hhmm(values[key]) });
    };
    h.addEventListener("pointerdown", (e) => h.setPointerCapture(e.pointerId));
    h.addEventListener("pointermove", (e) => {
      if (!h.hasPointerCapture(e.pointerId)) return;
      const rect = box.getBoundingClientRect();
      const x = e.clientX - rect.left - rect.width / 2, y = e.clientY - rect.top - rect.height / 2;
      set(((Math.atan2(x, -y) / (2 * Math.PI)) * 1440 + 1440) % 1440);
    });
    h.addEventListener("keydown", (e) => {
      const step = { ArrowUp: 15, ArrowRight: 15, ArrowDown: -15, ArrowLeft: -15, PageUp: 60, PageDown: -60 }[e.key];
      if (step) { e.preventDefault(); set(values[key] + step); }
    });
  }
  function draw() {
    const { night_start: a, night_end: b } = values;
    const length = (b - a + 1440) % 1440 || 1440;
    const [x1, y1] = point(a), [x2, y2] = point(a + length - 0.01);
    span.setAttribute("d", `M${x1} ${y1}A${r} ${r} 0 ${length > 720 ? 1 : 0} 1 ${x2} ${y2}`);
    for (const [key, h] of Object.entries(handles)) {
      const [x, y] = point(values[key]);
      h.setAttribute("cx", x);
      h.setAttribute("cy", y);
      h.setAttribute("aria-valuetext", hhmm(values[key]));
    }
    label.textContent = `${hhmm(a)} – ${hhmm(b)}`;
    sub.textContent = `${Math.floor(length / 60)} h${length % 60 ? ` ${length % 60} min` : ""} a night`;
  }
  draw();
  container.replaceChildren(box);
}

// --- the sleep chart: one range per night, with the first check as a reference line ---
function chart(container, points, reference) {
  if (!points.length) {
    container.replaceChildren(el("p", { class: "empty" }, "Nothing yet. Each night you fall asleep adds a line here."));
    return;
  }
  const W = 720, H = 260, left = 44, right = 120, top = 14, bottom = 30;
  const most = Math.max(30, reference || 0, ...points.map((p) => p.to));
  const ceiling = Math.ceil(most / 15) * 15;
  const y = (m) => top + (1 - m / ceiling) * (H - top - bottom);
  const slot = (W - left - right) / points.length;
  const x = (i) => left + slot * (i + 0.5);
  const box = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `When you fell asleep on ${points.length} nights` });
  const step = ceiling <= 60 ? 15 : ceiling <= 150 ? 30 : 60;
  for (let m = 0; m <= ceiling; m += step) {
    box.append(svg("line", { class: "grid", x1: left, x2: W - right, y1: y(m), y2: y(m) }));
    const t = svg("text", { class: "axis", x: left - 8, y: y(m) + 4, "text-anchor": "end" });
    t.textContent = m;
    box.append(t);
  }
  const every = Math.ceil(points.length / 8);
  points.forEach((p, i) => {
    if (i % every === 0 || i === points.length - 1) {
      const t = svg("text", { class: "axis", x: x(i), y: H - 8, "text-anchor": "middle" });
      t.textContent = nightOf(p.date).toLocaleDateString([], { day: "numeric", month: "short" });
      box.append(t);
    }
  });
  if (reference) {
    box.append(svg("line", { class: "ref", x1: left, x2: W - right, y1: y(reference), y2: y(reference) }));
    const t = svg("text", { class: "ref-label", x: W - right + 8, y: y(reference) + 4 });
    t.textContent = `First check: ${reference} min`;
    box.append(t);
  }
  const tip = $("#tip");
  points.forEach((p, i) => {
    box.append(svg("line", { class: "range", x1: x(i), x2: x(i), y1: y(p.from), y2: y(p.to) }));
    const hit = svg("rect", { class: "hit", x: x(i) - Math.max(8, slot / 2), width: Math.max(16, slot), y: top, height: H - top - bottom, tabindex: 0, "aria-label": `${dayLabel(p.date)}: asleep between ${Math.round(p.from)} and ${Math.round(p.to)} minutes in` });
    const mid = svg("circle", { class: "mid", cx: x(i), cy: y(p.middle), r: 4.5 });
    const show = (event) => {
      tip.replaceChildren(el("b", {}, dayLabel(p.date)), `Asleep between ${Math.round(p.from)} and ${Math.round(p.to)} minutes in`, p.show ? el("div", { class: "soft" }, p.show) : null);
      tip.hidden = false;
      const rect = event.target.getBoundingClientRect();
      tip.style.left = `${Math.min(innerWidth - 270, rect.left + rect.width / 2 + 12)}px`;
      tip.style.top = `${event.clientY ? event.clientY - 20 : rect.top + 40}px`;
    };
    hit.addEventListener("pointermove", show);
    hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", () => (tip.hidden = true));
    hit.addEventListener("blur", () => (tip.hidden = true));
    box.append(hit, mid);
  });
  container.replaceChildren(box);
}

function table(container, points) {
  container.replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Night"), el("th", {}, "Last awake"), el("th", {}, "Asleep by"), el("th", {}, "Watching"))),
    el("tbody", {}, points.map((p) => el("tr", {}, el("td", {}, dayLabel(p.date)), el("td", {}, `${Math.round(p.from)} min`), el("td", {}, `${Math.round(p.to)} min`), el("td", {}, p.show || ""))))));
}

const REASONS = {
  no_answer: "You didn’t answer", said_no: "You said good night", asked: "You asked to shut down",
  after_episode: "The episode ended", no_microphone: "No microphone was working",
};

function nightItem(n) {
  const asleep = n.reason === "no_answer" && n.awake && n.asked ? `Fell asleep between ${clockTime(n.awake)} and ${clockTime(n.asked)}` : REASONS[n.reason] || "";
  const what = [n.show, n.episode].filter(Boolean).join(", ") + (n.position != null ? `, at ${position(n.position)}` : "");
  return el("li", {}, el("div", {}, dayLabel(n.shutdown)), el("div", {}, asleep,
    what ? el("small", {}, what) : null,
    el("small", {}, `${n.practice ? "Practice: the PC stayed on" : "PC off"} at ${clockTime(n.shutdown)}. Answered ${n.answered} ${n.answered === 1 ? "check" : "checks"}.`)));
}

// --- pages ---
let switching = false; // while the switch is on its way to the app
function renderTonight() {
  const s = S.settings, night = inNight(s);
  const hours = s.night_start === s.night_end ? "at any time" : `from ${s.night_start} to ${s.night_end}`;
  const sites = s.youtube ? "Netflix or YouTube" : "Netflix";
  const eyebrow = L.enabled && s.practice ? "Practice mode is on: the PC won’t shut down" : "";
  const title = L.enabled ? "Sleep mode is on" : "Sleep mode is off";
  let lede;
  if (L.state === "checking") lede = "It’s asking right now. Say yes, or press any key.";
  else if (L.state === "undo") lede = "It’s about to shut the PC down. Say stop, or press any key, to cancel.";
  else if (!L.enabled) lede = "Watch with no limits: it won’t ask, listen or shut the PC down until you switch it on again.";
  else if (L.skipping) lede = `You asked it to stop for tonight. It starts again after ${s.night_end}.`;
  else if (L.state === "watching" || L.state === "blind") lede = `It’s watching over you now, until ${s.night_end}. If you fall asleep, it shuts the PC down.`;
  else if (!night) lede = `It will work tonight, ${hours}, while ${sites} plays. There’s nothing else you need to do.`;
  else lede = `It’s working now, ${hours}. Play something on ${sites} and it starts counting.`;
  $("#t-eyebrow").textContent = eyebrow;
  $("#t-title").textContent = title;
  $("#t-lede").textContent = lede;
  $("#t-next").textContent = L.next_check != null ? duration(L.next_check) : "–";
  $("#t-next-note").textContent = L.next_check != null ? "if you don’t touch anything" : `First check ${S.first} min after you press play${S.settings.smart_first && S.learned?.minutes ? ", learned" : ""}`;
  $("#t-playing").textContent = L.playing?.show || "Nothing";
  $("#t-episode").textContent = L.playing?.episode || "";
  const last = S.history[S.history.length - 1];
  if (last) {
    $("#t-last").textContent = last.reason === "no_answer" && last.asked ? `Asleep by ${clockTime(last.asked)}` : REASONS[last.reason] || "";
    $("#t-last-note").textContent = [last.show, last.episode].filter(Boolean).join(", ");
  }
  $("#t-resume").hidden = !(L.enabled && L.skipping);
  if (!switching) $("#power").checked = L.enabled;
  $("#t-power").classList.toggle("on", L.enabled);
}

function renderSleep() {
  const learned = S.learned || { points: [] };
  const reference = S.settings.smart_first && learned.minutes ? learned.minutes : null;
  $("#s-lede").textContent = learned.minutes
    ? `Usually about ${learned.minutes} minutes after you start watching, going by ${learned.nights} nights.`
    : `After ${learned.needed || 3} nights Drowse knows your rhythm and times the first check to match.`;
  chart($("#s-chart"), learned.points || [], reference);
  table($("#s-table"), learned.points || []);
  const items = [...S.history].reverse().map(nightItem);
  $("#s-nights").replaceChildren(...(items.length ? items : [el("li", { class: "empty" }, "No nights yet.")]));
}

const pillIcon = { on: "M5 12l4 4 10-10", off: "M6 6l12 12M18 6L6 18", missing: "M12 5v14M5 12h14" };
function browserCard(b, container) {
  const profiles = b.profiles || [];
  const missing = profiles.some((p) => p.state !== "on");
  const card = el("div", { class: "browser" });
  const pills = profiles.map((p) => {
    const icon = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
    icon.append(svg("path", { d: pillIcon[p.state] }));
    const text = { on: "Added", off: "Added, but turned off", missing: "Not added" }[p.state];
    return el("span", { class: `pill ${p.state}` }, icon, profiles.length > 1 ? `${p.name}: ${text}` : text);
  });
  const top = el("div", { class: "browser-top" },
    el("div", { class: "mono", "aria-hidden": "true" }, b.name[0]),
    el("div", { class: "grow" }, el("div", { class: "name" }, b.name), b.supported ? pills : el("span", { class: "pill" }, "Not supported")),
    b.supported && missing ? el("button", { class: "primary", type: "button", onclick: () => connect(b, card) }, `Add to ${b.name.replace("Google ", "").replace("Microsoft ", "")}`) : null);
  card.append(top);
  if (!b.supported) card.append(el("p", { class: "soft", style: "margin:10px 0 0" }, "Firefox only accepts extensions that Mozilla has signed, so Drowse can’t work in it. Watch in another browser on nights you want Drowse."));
  if (profiles.some((p) => p.state === "off")) card.append(el("p", { class: "soft", style: "margin:10px 0 0" }, `Turn on “Drowse for Netflix” at ${b.page}.`));
  if (container.dataset.open === b.id && missing) card.append(guide(b));
  return card;
}

function guide(b) {
  return el("div", { class: "guide" },
    el("p", {}, `${b.name} is open at its extensions page. There:`),
    el("ol", {}, b.steps.map((s) => el("li", {}, s))),
    el("div", { class: "path" }, el("code", {}, S.extension),
      el("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(S.extension); toast("Copied"); } }, "Copy")),
    el("p", { class: "soft", style: "margin:10px 0 0" }, "The folder is already on your clipboard. This turns green by itself once it works."));
}

async function connect(b, card) {
  try {
    await post("/api/browser", { id: b.id });
    card.parentElement.dataset.open = b.id;
    toast(`Opened ${b.name}`);
    renderBrowsers(card.parentElement);
  } catch (error) {
    toast(`Couldn’t open ${b.name}: ${error.message}`);
  }
}

function renderBrowsers(container = $("#b-list")) {
  if (!browserList.length) {
    container.replaceChildren(el("p", { class: "soft" }, "Looking for browsers…"));
    return;
  }
  const before = JSON.stringify(container.dataset.shown || "");
  const shown = JSON.stringify(browserList) + container.dataset.open;
  if (before === JSON.stringify(shown)) return; // nothing changed: keep focus where it is
  container.dataset.shown = shown;
  container.replaceChildren(...browserList.map((b) => browserCard(b, container)));
}

async function loadBrowsers() {
  try {
    const was = JSON.stringify(browserList);
    browserList = await get("/api/browsers");
    if (was && was !== "[]" && was !== JSON.stringify(browserList)) {
      const added = browserList.some((b) => b.profiles.some((p) => p.state === "on")) && !JSON.parse(was).some((b) => b.profiles.some((p) => p.state === "on"));
      if (added) toast("Connected");
    }
  } catch { /* the app is restarting */ }
  for (const list of document.querySelectorAll(".browser-list")) renderBrowsers(list);
  banner();
}

function banner() {
  const box = $("#banner");
  const connected = browserList.some((b) => b.profiles.some((p) => p.state === "on"));
  if (L.problem) {
    box.className = "banner bad";
    box.replaceChildren(el("span", {}, `Voice recognition isn’t working: ${L.problem}. A key or the mouse still answers.`));
  } else if (browserList.length && !connected) {
    box.className = "banner";
    box.replaceChildren(el("span", {}, "Drowse isn’t in any browser yet, so it can’t see what’s playing."), el("button", { class: "primary", type: "button", onclick: () => (location.hash = "#browsers") }, "Add it"));
  } else {
    box.hidden = true;
    return;
  }
  box.hidden = false;
}

const KIND_TEXT = {
  awake: "counts as awake", asleep: "means good night", snooze: "asks again later", after_episode: "waits for the episode to end",
  stop_tonight: "stops for tonight", shutdown_now: "shuts down", cancel: "cancels a countdown", unclear: "wasn’t clear, so you’d get an extra minute",
};
async function micList(select) {
  try {
    const names = await get("/api/mics");
    const current = S.settings.microphone;
    select.replaceChildren(el("option", { value: "auto" }, "Automatic: a headset when it’s on, otherwise the laptop’s"),
      ...names.map((n) => el("option", { value: n }, n)));
    select.value = names.includes(current) || current === "auto" ? current : "auto";
  } catch { /* keep the automatic choice */ }
}
function micCard(root) {
  const button = $("#m-test", root) || root.querySelector("[data-m=test]");
  button.onclick = async () => {
    const on = !L.testing;
    await post("/api/mic", { on });
    L.testing = on;
    button.textContent = on ? "Stop the test" : "Test the microphone";
    root.querySelector(".m-live, #m-live").hidden = !on;
    if (on) pollMic(root, button);
  };
}
async function pollMic(root, button) {
  const live = root.querySelector(".m-live, #m-live");
  while (!live.hidden) {
    try { L = { ...L, ...(await get("/api/live")) }; } catch { break; }
    if (!L.testing) break;
    root.querySelector(".m-device, #m-device").textContent = L.microphone ? `Listening with ${L.microphone}` : "Opening the microphone…";
    const level = Math.round(Math.min(1, L.level * 2.5) * 100);
    const meter = root.querySelector(".meter");
    meter.firstElementChild.style.width = `${level}%`;
    meter.setAttribute("aria-valuenow", level);
    const heard = root.querySelector(".heard");
    if (L.heard) {
      heard.replaceChildren("Heard “", el("b", {}, L.heard.said || "…"), `”: ${KIND_TEXT[L.heard.kind] || "not an answer"}`);
    } else if (!L.hearing) {
      heard.textContent = "Loading voice recognition. The first time takes a few seconds…";
    } else {
      heard.textContent = "Say “yes”, or “give me 30 more minutes”.";
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  live.hidden = true;
  button.textContent = "Test the microphone";
}

function bindSettings(root = document) {
  for (const input of root.querySelectorAll("[data-setting]")) {
    const key = input.dataset.setting;
    if (input.type === "checkbox") input.checked = Boolean(S.settings[key]);
    else if (input.tagName === "SELECT" && key !== "microphone") input.value = S.settings[key];
    if (input.dataset.bound) continue;
    input.dataset.bound = "1";
    input.addEventListener("change", () => {
      save({ [key]: input.type === "checkbox" ? input.checked : input.value });
      if (key === "smart_first") setTimeout(() => knobs(document), 600);
    });
  }
}

function renderSettings() {
  $("#st-folder").textContent = `${S.history.length} nights, kept in ${S.folder}. Sound is never saved.`;
}

// --- moving around ---
function show(page) {
  const known = ["tonight", "sleep", "timing", "browsers", "microphone", "settings"];
  page = known.includes(page) ? page : "tonight";
  for (const section of document.querySelectorAll(".page")) section.classList.toggle("active", section.id === page);
  for (const link of document.querySelectorAll(".side a")) link.toggleAttribute("aria-current", link.dataset.page === page);
  for (const link of document.querySelectorAll(".side a")) if (link.dataset.page === page) link.setAttribute("aria-current", "page");
  if (page === "browsers") loadBrowsers();
  if (page === "timing") knobs(document);
  if (page === "sleep") renderSleep();
  if (page === "settings") { ring($("#ring")); renderSettings(); }
  document.title = `Drowse · ${page[0].toUpperCase()}${page.slice(1)}`;
}

function sideState() {
  const on = L.enabled && ["watching", "checking", "undo", "blind"].includes(L.state);
  $("#side-state").replaceChildren(el("span", { class: `dot${on ? " on" : ""}` }), !L.enabled ? "Off" : on ? "On, watching now" : L.skipping ? "On, but not tonight" : "On");
}

async function refresh() {
  try {
    S = await get("/api/state");
  } catch {
    gone();
    return false;
  }
  L = { ...L, ...S };
  renderTonight();
  sideState();
  bindSettings();
  return true;
}

// The app has closed. Come back by itself when it does.
function gone() {
  document.body.replaceChildren(el("main", {}, el("h1", {}, "Drowse is closed"), el("p", { class: "lede" }, "Open it from the Start menu and this window comes back.")));
  S = null;
  setInterval(() => get("/api/live").then(() => location.replace("/"), () => {}), 1500);
}

async function tick() {
  if (!S) return;
  const opened = L.opened;
  try { L = { ...L, ...(await get("/api/live")) }; } catch { return; }
  // The user clicked the moon or the Start menu while this window was open.
  if (L.opened !== opened && $("#welcome").hidden && !EMBEDDED) { location.hash = "#tonight"; show("tonight"); }
  if (S) { renderTonight(); sideState(); }
}

// --- first run ---
function welcome() {
  const box = $("#welcome");
  box.hidden = false;
  const steps = [
    () => {
      const list = el("div", { class: "browser-list" });
      setTimeout(loadBrowsers);
      return [el("h1", {}, "Add Drowse to your browser"),
        el("p", { class: "lede" }, "So it can see what you’re watching. Add it to every browser you watch Netflix or YouTube in. You can come back to this later."), list];
    },
    () => {
      const card = el("div", { class: "card" },
        el("label", { class: "field" }, "Microphone", el("select", { "data-setting": "microphone", id: "w-mic" })),
        el("div", { class: "actions" }, el("button", { class: "primary", type: "button", "data-m": "test" }, "Test the microphone")),
        el("div", { class: "m-live", hidden: true }, el("p", { class: "soft m-device" }),
          el("div", { class: "meter", role: "meter", "aria-label": "Microphone level", "aria-valuemin": 0, "aria-valuemax": 100 }, el("i")),
          el("p", { class: "heard", "aria-live": "polite" })));
      setTimeout(() => { micList($("#w-mic")); micCard(card); bindSettings(card); });
      return [el("h1", {}, "Check that it hears you"), el("p", { class: "lede" }, "Press the button and say “yes”, the way you would from bed."), card];
    },
    () => {
      const grid = el("div", { class: "knobs" }, el("div", { class: "knob-wrap", "data-k": "first" }), el("div", { class: "knob-wrap", "data-k": "interval" }), el("div", { class: "knob-wrap", "data-k": "answer" }));
      setTimeout(() => knobs(grid));
      return [el("h1", {}, "When should it ask?"), el("p", { class: "lede" }, "Once it has seen three of your nights, Drowse times the first check by itself. You can change all of this later."), grid];
    },
  ];
  let at = 0;
  const render = () => {
    [...$("#w-steps").children].forEach((li, i) => li.className = i < at ? "done" : i === at ? "now" : "");
    $("#w-body").replaceChildren(...steps[at]());
    $("#w-back").hidden = at === 0;
    $("#w-next").textContent = at === steps.length - 1 ? "Done" : "Next";
  };
  $("#w-back").onclick = () => { at -= 1; render(); };
  $("#w-next").onclick = async () => {
    if (L.testing) await post("/api/mic", { on: false }).catch(() => {});
    if (at < steps.length - 1) { at += 1; render(); return; }
    await post("/api/welcomed");
    box.hidden = true;
    history.replaceState(null, "", "/#tonight");
    $("#app").hidden = false;
    show("tonight");
  };
  render();
}

// --- start ---
(async () => {
  if (!(await refresh())) return;
  $("#t-trial").onclick = async () => { await post("/api/trial"); toast("The check appears on the screen showing your browser"); };
  $("#t-resume").onclick = async () => { await post("/api/tonight"); setTimeout(tick, 300); };
  $("#power").onchange = async (e) => {
    switching = true;
    L.enabled = e.target.checked;
    renderTonight();
    try { await post("/api/switch", { on: e.target.checked }); }
    catch { toast("That didn’t work. Try again."); }
    switching = false;
    await tick();
  };
  $("#s-table-toggle").onclick = (e) => {
    const t = $("#s-table"), c = $("#s-chart");
    t.hidden = !t.hidden; c.hidden = !t.hidden;
    e.target.textContent = t.hidden ? "Show as a table" : "Show as a chart";
  };
  const twoStep = (button, label, action) => {
    let armed = 0;
    button.onclick = async () => {
      if (Date.now() - armed > 4000) { armed = Date.now(); button.textContent = "Press again to confirm"; setTimeout(() => (button.textContent = label), 4000); return; }
      await action();
    };
  };
  twoStep($("#st-clear"), "Clear history", async () => { await post("/api/clear"); await refresh(); renderSettings(); toast("History cleared"); });
  micCard(document);
  micList($("#microphone-select"));
  loadBrowsers();
  addEventListener("hashchange", () => show(location.hash.slice(1)));
  if (new URLSearchParams(location.search).has("welcome") && !S.welcomed) welcome();
  else { $("#app").hidden = false; show(location.hash.slice(1)); }
  setInterval(tick, 1000);
  setInterval(() => { if (!$("#browsers").classList.contains("active") && $("#welcome").hidden) return; loadBrowsers(); }, 2500);
  setInterval(() => S && refresh(), 15000);
})();
