const STALE_S = 15 * 60;
const KIND_STYLE = {
  perimeter: { color: "#ffd400", weight: 2.5, fillOpacity: 0.06 },
  river: { color: "#3fa7ff", weight: 5, opacity: 0.9 },
  house: { color: "#ffffff", weight: 1, dashArray: "4 4", fillOpacity: 0.06 },
  sleep: { color: "#7fd3ff", weight: 2, fillOpacity: 0.15 },
  default: { color: "#ffffff", weight: 2, fillOpacity: 0.1 },
};

const DEFAULT_PROPS = {
  perimeter: { margin_m: 15 }, river: { width_m: 35 }, house: { range_m: 5000 },
  sleep: { radius_m: 40, from: "21:00", to: "06:00" },
  polygon: {}, line: { width_m: 30 }, point: { range_m: 150 },
};
const propsFor = (kind, geom) => ({ ...(DEFAULT_PROPS[kind] || DEFAULT_PROPS[geom]) });
const GEOM_MIN = { polygon: 3, line: 2, point: 1 };
const HOUSE_SVG = `<svg viewBox="0 0 24 24" width="26" height="26"><path d="M3 11 12 3l9 8v10h-6v-6H9v6H3z"
  fill="#fff" stroke="#1f3a2b" stroke-width="1.6" stroke-linejoin="round"/><path d="M10.5 9.5a2.5 2.5 0 0 1 3 0M9 8a4.6 4.6 0 0 1 6 0"
  fill="none" stroke="#2f6bff" stroke-width="1.4" stroke-linecap="round"/></svg>`;

const MOON_SVG = `<svg viewBox="0 0 24 24" width="26" height="26"><circle cx="12" cy="12" r="11" fill="#12324a" stroke="#7fd3ff" stroke-width="1.5"/>
  <path d="M15.5 6.5a6.5 6.5 0 1 0 2 9.5 5.2 5.2 0 0 1-2-9.5z" fill="#ffe9a8"/></svg>`;
const SUN_SVG = `<svg viewBox="0 0 24 24" width="18" height="18"><circle cx="12" cy="12" r="4.5" fill="#ffc83d"/><g stroke="#ffc83d" stroke-width="2" stroke-linecap="round">
  <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/></g></svg>`;
const POINT_ICON = { house: HOUSE_SVG, sleep: MOON_SVG };

const COW_PIXELS = [
  ".................K....",
  "...........K......K...",
  "............K.KKKKKKKK",
  "........KKK.KKKKKWKKPK",
  "........KPKKKKWWWWKKKK",
  "........KKKKKKWWWWWWK.",
  "..........KKKKWWWWWWK.",
  "KK....KKKKKWWWWWWWKWWK",
  "KK..KKKKKKKWWKWWWWWWWK",
  ".KKKKKKKKWKWWWWKKKKKKK",
  "..KKKKKKWWKWWWKPPPPPKK",
  "..KKKKKWWWWKWWKPKPKPK.",
  "..KWWWWWWWWWKKKPPPPK..",
  "..KWWWWKKKWWWWKKKKKK..",
  "..KKWWWKKKWWWWWWWK....",
  "..KKWWWWWKWWWKKWWK....",
  "..KWWWWWWWWWKKWWWK....",
  "..KWWWWWWWWWWWWWK.....",
  "..KWWKWWKKKWWKWWK.....",
  "...KKKKKKK.KKKKKK.....",
  "...KKKKKKK.KKKKKK.....",
];
const COW_FILL = { K: "#1b1b24", P: "#f2a7b8", W: "#ffffff" };

const COW_SVG = (() => {
  const runs = { body: "", back: "", front: "" };
  COW_PIXELS.forEach((row, y) => {
    for (let x = 0; x < row.length;) {
      const ch = row[x];
      let n = 1;
      while (row[x + n] === ch) n++;
      if (ch !== ".") {
        const part = y < 19 ? "body" : x < 10 ? "back" : "front";
        runs[part] += `<rect x="${x}" y="${y}" width="${n}" height="1" fill="${COW_FILL[ch]}"/>`;
      }
      x += n;
    }
  });
  return `<svg class="cow-px" viewBox="0 -1 22 22" shape-rendering="crispEdges"><g class="px-body">${runs.body}</g>`
    + `<g class="px-back">${runs.back}</g><g class="px-front">${runs.front}</g></svg>`;
})();

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const ago = (ts) => {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  return s < 60 ? `${s | 0}s ago` : s < 3600 ? `${(s / 60) | 0}m ago` : `${(s / 3600).toFixed(1)}h ago`;
};
const hm = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const dur = (s) => (s < 60 ? `${Math.round(s)} s` : s < 3600 ? `${Math.round(s / 60)} min`
  : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`);
const km = (m) => (m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(2)} km`);
const pct = (p) => `${Math.round(p * 100)}%`;
const label = (c) => c.name || c.collar_id;
const get = (u) => fetch(u).then((r) => r.json());

const setLive = (id, close) => fetch("api/sim", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ live: id, close }) }).catch(() => {});
let simClock = null, lastPath = 0;
const send = (method, u, body) => fetch(u, {
  method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body),
}).then(async (r) => { if (!r.ok) throw new Error((await r.json()).error || r.status); return r.json(); });

let map, heatLayer, featLayer, editLayer, pathLayer, cowLayer;
const markers = {};
let cows = [], selected = null, selectedTs = null;

(async function boot() {
  const farm = await get("api/farm");
  $("#farm-name").textContent = farm.name;
  const r = farm.tiles.radius_m, [lat, lon] = farm.center;
  const dLat = r / 111320, dLon = r / (111320 * Math.cos(lat * Math.PI / 180));
  map = L.map("map", { minZoom: farm.tiles.min_zoom, maxZoom: 20, zoomControl: false, renderer: L.svg({ padding: 1 }) }).setView(farm.center, 16);
  L.control.zoom({ position: "bottomleft" }).addTo(map);

  if (farm.tiles.source) L.tileLayer(farm.tiles.source, { maxNativeZoom: 19, maxZoom: 20 }).addTo(map);
  L.tileLayer("tiles/{z}/{x}/{y}.jpg", {
    minZoom: farm.tiles.min_zoom, maxNativeZoom: farm.tiles.max_zoom, maxZoom: 20,
    attribution: farm.tiles.attribution, bounds: [[lat - dLat, lon - dLon], [lat + dLat, lon + dLon]],
  }).addTo(map);

  for (const [name, z] of [["path", 610], ["pathTop", 620], ["cows", 640], ["edit", 660]]) map.createPane(name).style.zIndex = z;
  featLayer = L.layerGroup().addTo(map);
  heatLayer = L.heatLayer([], { radius: 14, blur: 16, max: 3, maxZoom: 16, minOpacity: 0.1 }).addTo(map);
  pathLayer = L.layerGroup().addTo(map);
  cowLayer = L.layerGroup().addTo(map);
  editLayer = L.layerGroup().addTo(map);

  map.on("zoomstart", () => map.getContainer().classList.add("no-glide"));
  map.on("zoomend", () => setTimeout(() => map.getContainer().classList.remove("no-glide"), 60));
  map.on("zoomend", () => { heatLayer.setOptions(heatScaled()); declutterLabels(); });
  map.on("moveend", declutterLabels);
  map.on("zoomend", () => featLayer.eachLayer((g) => g.eachLayer && g.eachLayer((l) => l._m && l.setStyle({ weight: metresToPx(l._m) }))));

  const clock = L.control({ position: "topright" });
  clock.onAdd = () => L.DomUtil.create("div", "clock");
  clock.addTo(map);
  const health = L.control({ position: "bottomright" });
  health.onAdd = () => {
    const el = L.DomUtil.create("div", "health");
    L.DomEvent.disableClickPropagation(el);
    L.DomEvent.disableScrollPropagation(el);
    el.addEventListener("click", (e) => {
      if (e.target.closest(".h-min")) return el.classList.toggle("min");
      const row = e.target.closest("[data-id]");
      if (row) select(row.dataset.id);
    });
    return el;
  };
  health.addTo(map);
  tickClock();
  setInterval(tickClock, 15000);

  bindToolbar();
  await loadFeatures();
  refresh();
  loadHeat();
  setInterval(() => { if (!selected) refresh(); }, 10000);
  setInterval(() => { if (selected) refresh(); }, 1000);
  setInterval(() => { if (selected) setLive(selected); }, 10000);
  setInterval(loadHeat, 60000);
})();

function tickClock() {
  get("api/sim").then((s) => { if (s.clock !== simClock) { simClock = s.clock; tickClock(); } }).catch(() => {});
  const now = new Date(), mins = now.getHours() * 60 + now.getMinutes();
  const sleep = (typeof features !== "undefined" ? features : []).find((f) => f.kind === "sleep") || { props: {} };
  const from = sleep.props.from || "21:00", to = sleep.props.to || "06:00";
  const toMin = (s) => Number(s.split(":")[0]) * 60 + Number(s.split(":")[1]);
  const a = toMin(from), b = toMin(to);
  const night = simClock ? simClock === "night" : a <= b ? mins >= a && mins < b : mins >= a || mins < b;
  const el = document.querySelector(".clock");
  if (!el) return;
  el.classList.toggle("night", night);
  el.innerHTML = `${night ? MOON_SVG.replace(/26/g, "18") : SUN_SVG}
    <div><b>${now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</b>
    <small>${now.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}</small>
    <small>${simClock ? `forced ${simClock} (sim) · ` : ""}${night ? `sleep time (${from}–${to})` : `daytime · sleep at ${from}`}</small></div>`;
}

const isStale = (c) => !c.ts || Date.now() / 1000 - c.ts > STALE_S;
const cowClass = (c) => ["cow", `s-${c.status || "ok"}`, c.missing && "missing", c.collar_id === selected && "sel",
  selected && c.collar_id !== selected && "dim"]
  .filter(Boolean).join(" ");
const age = (born) => {
  if (!born) return null;
  const b = new Date(born), n = new Date();
  let m = (n.getFullYear() - b.getFullYear()) * 12 + n.getMonth() - b.getMonth() - (n.getDate() < b.getDate() ? 1 : 0);
  return m < 0 || isNaN(m) ? null : m < 24 ? `${m} months` : `${Math.floor(m / 12)} y ${m % 12} m`;
};

const cowLabel = (c) => {
  const top = (c.alerts || []).find((a) => a.verdict !== "false" && a.verdict !== "known"), intent = intents[c.collar_id];
  if (!top && !intent) return "";
  return `<span class="side-label ${top ? top.severity : ""}"><b>${esc(label(c))}</b>${top ? `<i>${esc(top.title)}</i>` : ""}`
    + `${intent ? `<small>${esc(intent)}</small>` : ""}</span>`;
};
const cowHtml = (c) => (c.missing ? '<span class="miss-label">MISSING</span>' : "") + ($("#t-labels").checked ? cowLabel(c) : "");
const useSprites = () => $("#t-icons").checked;

const spriteClass = (c) => {
  const m = markers[c.collar_id] || {};
  return useSprites() ? ` sprite${Date.now() - (m._movedAt || 0) < 12000 ? " walk" : ""}${m._west ? " west" : ""}` : "";
};
const cowIcon = (c) => useSprites()
  ? L.divIcon({ className: cowClass(c) + spriteClass(c), iconSize: [30, 30], html: COW_SVG + cowHtml(c) })
  : L.divIcon({ className: cowClass(c), iconSize: [20, 20], html: cowHtml(c) });
let intents = {};

let lastAlerts = 0, refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try { await refreshNow(); } finally { refreshing = false; }
}
async function refreshNow() {
  [cows, intents] = await Promise.all([get("api/cows"), get("api/sim").then((s) => s.intents || {}).catch(() => ({}))]);
  const out = cows.filter((c) => c.outside).length;
  const miss = cows.filter((c) => c.missing).length, night = cows.filter((c) => c.out_at_night).length;
  const odd = cows.filter((c) => c.unusual).length;
  const nAct = cows.filter((c) => c.status === "act").length, nWatch = cows.filter((c) => c.status === "watch").length;
  $("#summary").textContent = nAct || nWatch
    ? [nAct && `${nAct} need action`, nWatch && `${nWatch} to watch`, cows.length - nAct - nWatch && `${cows.length - nAct - nWatch} OK`].filter(Boolean).join(" · ")
    : `All ${cows.length} cows OK`;
  renderList();
  if (Date.now() - lastAlerts > 9000) { lastAlerts = Date.now(); loadAlerts(); }
  if (selected) renderStatus();
  for (const c of cows) {
    if (c.last_lat == null) continue;
    let m = markers[c.collar_id];
    if (!m) {
      m = markers[c.collar_id] = L.marker([c.last_lat, c.last_lon], { pane: "cows", riseOnHover: true,
        icon: cowIcon(c) })
        .on("click", () => select(c.collar_id)).addTo(cowLayer);
      m._cls = cowClass(c) + spriteClass(c) + cowHtml(c);
    }
    const was = m.getLatLng();
    if (was.lat !== c.last_lat || was.lng !== c.last_lon) {
      if (map.distance(was, [c.last_lat, c.last_lon]) > 1.5) { m._movedAt = Date.now(); m._west = c.last_lon < was.lng; }
      m.setLatLng([c.last_lat, c.last_lon]);
    }
    const tip = `<b>${esc(label(c))}</b> · ${(c.alerts || []).map((a) => esc(a.title)).join(", ") || "OK"}<br>`
      + `${c.missing ? "last seen here " : ""}${ago(c.ts)}`;
    if (m.getTooltip()) m.setTooltipContent(tip); else m.bindTooltip(tip, { direction: "top", offset: [0, -10] });
  }
  refreshMarkerClasses();
  const cur = cows.find((c) => c.collar_id === selected);

  renderHealth();
  if (cur && cur.ts !== selectedTs && Date.now() - lastPath > 10000) { selectedTs = cur.ts; lastPath = Date.now(); loadPath(true); }
}

function refreshMarkerClasses() {
  for (const c of cows) {
    const m = markers[c.collar_id], cls = cowClass(c) + spriteClass(c) + cowHtml(c);
    if (m && m._cls !== cls) { m.setIcon(cowIcon(c)); m._cls = cls; }
  }
  declutterLabels();
}

function declutterLabels() {
  const order = cows.slice().sort((a, b) => (b.collar_id === selected) - (a.collar_id === selected)
    || RANK[a.status || "ok"] - RANK[b.status || "ok"]);
  const placed = [], dots = [];
  for (const c of cows) {
    const el = markers[c.collar_id] && markers[c.collar_id].getElement();
    if (el) { const r = el.getBoundingClientRect(); if (r.width) dots.push([c.collar_id, r]); }
  }
  const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  for (const c of order) {
    const el = markers[c.collar_id] && markers[c.collar_id].getElement(), lab = el && el.querySelector(".side-label");
    if (!lab) continue;
    lab.style.visibility = "";
    const r = lab.getBoundingClientRect();
    const important = c.collar_id === selected || (c.status && c.status !== "ok");
    const clash = placed.some((p) => hit(p, r)) || (!important && dots.some(([id, d]) => id !== c.collar_id && hit(d, r)));
    if (clash) lab.style.visibility = "hidden"; else placed.push(r);
  }
}

const ageColor = (a) => `hsl(${42 - 30 * a}, 100%, ${72 - 22 * a}%)`;
const RANK = { act: 0, watch: 1, ok: 2 };
function renderList() {
  const ul = $("#cows");

  const sorted = cows.slice().sort((a, b) => RANK[a.status || "ok"] - RANK[b.status || "ok"] || label(a).localeCompare(label(b)));
  sorted.forEach((c, i) => {
    let li = ul.querySelector(`li[data-id="${CSS.escape(c.collar_id)}"]`);
    if (!li) { li = document.createElement("li"); li.dataset.id = c.collar_id; }
    if (ul.children[i] !== li) ul.insertBefore(li, ul.children[i] || null);
    const st = c.status || "ok", top = (c.alerts || [])[0];
    li.className = [isStale(c) && "stale", c.fix === 0 && "nofix", c.outside && "outside", c.missing && "missing",
      c.collar_id === selected && "sel", `s-${st}`].filter(Boolean).join(" ");
    const html = `<div class="name">${esc(label(c))}</div><div class="word">${st === "act" ? "Act now" : st === "watch" ? "Watch" : "OK"}</div>
      ${top ? `<div class="todo ${st}">${esc(top.title)}${c.alerts.length > 1 ? ` (+${c.alerts.length - 1} more)` : ""}</div>` : ""}
      <div class="meta">${ago(c.ts)} · ${c.temp_c ?? "–"} °C · ${km(c.dist_24h_m)} today · ${c.batt_mv ? (c.batt_mv / 1000).toFixed(2) + " V" : "–"}</div>`;
    if (li._html !== html) { li.innerHTML = html; li._html = html; }
  });
}

let alertsList = [];
async function loadAlerts() {
  alertsList = await get("api/alerts?days=7");
  const open = alertsList.filter((a) => !a.closed && !a.verdict);
  $("#alert-count").textContent = open.length || "";
  const show = $("#a-closed").checked ? alertsList : alertsList.filter((a) => !a.closed);
  const html = show.map((a) => `<li data-cow="${esc(a.collar_id || "")}" class="s-${a.severity}${a.closed ? " closed" : ""}">
      <div class="name">${esc(a.name || a.collar_id || "Herd")}</div><div class="todo ${a.severity}">${esc(a.title)}</div>
      <div class="meta">${esc(a.reason)}. ${esc(a.action)}</div>
      <div class="muted">opened ${ago(a.opened)}${a.closed ? ` · closed ${ago(a.closed)}` : ""}</div>
      <div class="acts">${[["real", "Real"], ["false", "False alarm"], ["known", "Known reason"]].map(([v, t]) =>
        `<button data-alert="${a.id}" data-v="${v}" class="${a.verdict === v ? "on" : ""}">${t}</button>`).join("")}</div></li>`).join("")
    || '<li class="muted">No alerts. All animals OK.</li>';
  const ul = $("#alerts");
  if (ul._html !== html) { ul.innerHTML = html; ul._html = html; }
  if (selected) renderTimeline();
}

function renderStatus() {
  const c = cows.find((x) => x.collar_id === selected);
  if (!c) return;
  const st = c.status || "ok", el = $("#d-status");
  el.className = st;
  const html = `<b>${st === "ok" ? "She's fine. Nothing to do." : st === "act" ? "Go and see her now" : "Keep an eye on her today"}</b>`
    + (c.alerts || []).map((a) => `<p><b>${esc(a.title)}</b>: ${esc(a.reason)}. ${esc(a.action)}${a.verdict ? ` <i>(marked ${a.verdict})</i>` : ""}</p>`).join("");
  if (el._html !== html) { el.innerHTML = html; el._html = html; }
}

let tlDaily = [], tlLog = [];

function chart(el, { rows, t0, t1, marks = [], tick }) {
  const W = el.clientWidth || 320, RH = 58, PAD = 8, EV = marks.length ? 20 : 0, H = rows.length * RH + EV + 18;
  const x = (t) => PAD + (t - t0) / (t1 - t0) * (W - PAD - 40);
  let s = "";
  rows.forEach((r, k) => {
    const top = k * RH, v = r.pts.map((p) => p[1]);
    let lo = v.length ? Math.min(...v) : 0, hi = v.length ? Math.max(...v) : 1;
    if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
    const y = (val) => top + 24 + (1 - (val - lo) / (hi - lo)) * (RH - 32);
    r.y = y;
    const last = r.pts.at(-1);
    s += `<text class="c-lab" x="${PAD}" y="${top + 13}">${esc(r.label)} <tspan class="c-val">${last ? last[1].toFixed(r.dp) + " " + r.unit : "no data"}</tspan></text>`
      + `<line class="c-grid" x1="${PAD}" x2="${W - 34}" y1="${y(hi)}" y2="${y(hi)}"/><line class="c-grid" x1="${PAD}" x2="${W - 34}" y1="${y(lo)}" y2="${y(lo)}"/>`
      + `<text class="c-ax" x="${W - PAD}" y="${y(hi) + 3}" text-anchor="end">${hi.toFixed(r.dp)}</text>`
      + `<text class="c-ax" x="${W - PAD}" y="${y(lo) + 3}" text-anchor="end">${lo.toFixed(r.dp)}</text>`;
    if (r.pts.length > 1) {
      const d = r.pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join("");
      s += `<path class="c-area" d="${d}L${x(last[0]).toFixed(1)} ${y(lo)}L${x(r.pts[0][0]).toFixed(1)} ${y(lo)}Z"/><path class="c-line" d="${d}"/>`
        + `<circle class="c-dot" cx="${x(last[0])}" cy="${y(last[1])}" r="3"/>`;
    }
  });
  const base = rows.length * RH;
  for (const m of marks) {
    const cx = x(m.ts).toFixed(1), cy = base + 10;
    s += m.kind === "alert"
      ? `<path d="M${cx} ${cy - 6}l5 9h-10z" fill="${m.color}"><title>${esc(m.title)}</title></path>`
      : `<rect x="${cx - 3.5}" y="${cy - 3}" width="7" height="7" fill="${m.color}"><title>${esc(m.title)}</title></rect>`;
  }
  tick.forEach(([t, txt], i) => { s += `<text class="c-ax" x="${x(t)}" y="${H - 4}" text-anchor="${i ? "middle" : "start"}">${txt}</text>`; });
  s += `<line class="c-cross" y1="0" y2="${base + EV}" hidden/>`;
  if (el._s === s) return;
  el._s = s;
  el.innerHTML = `<svg width="${W}" height="${H}">${s}</svg><div class="c-tip" hidden></div>`;
  const svg = el.firstChild, cross = svg.querySelector(".c-cross"), tip = el.lastChild;
  svg.onmouseleave = () => { cross.setAttribute("hidden", ""); tip.hidden = true; };
  svg.onmousemove = (e) => {
    const px = e.offsetX, t = t0 + (px - PAD) / (W - PAD - 40) * (t1 - t0);
    if (t < t0 || t > t1) return svg.onmouseleave();
    cross.removeAttribute("hidden"); cross.setAttribute("x1", px); cross.setAttribute("x2", px);
    const near = (pts) => pts.reduce((b, p) => (!b || Math.abs(p[0] - t) < Math.abs(b[0] - t) ? p : b), null);
    tip.innerHTML = `<b>${new Date(t * 1000).toLocaleString([], (t1 - t0) > 2 * 86400
      ? { weekday: "short", day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit" })}</b>`
      + rows.map((r) => { const p = near(r.pts); return `<div>${esc(r.label)} <b>${p ? p[1].toFixed(r.dp) + " " + r.unit : "–"}</b></div>`; }).join("");
    tip.hidden = false;
    tip.style.left = Math.min(px + 10, W - tip.offsetWidth - 2) + "px";
  };
}

function renderTimeline() {
  const now = Math.floor(Date.now() / 60000) * 60, t0 = now - 30 * 86400;
  const dayT = (d) => new Date(d.day + "T12:00").getTime() / 1000;
  const row = (label, key, unit, dp) => ({ label, unit, dp,

    pts: tlDaily.filter((d) => d[key] != null && dayT(d) >= t0 && dayT(d) < now - 43200).map((d) => [dayT(d), d[key]]) });
  const marks = alertsList.filter((a) => (a.collar_id === selected || a.collar_id == null) && a.opened >= t0)
    .map((a) => ({ ts: a.opened, kind: "alert", color: a.severity === "act" ? "#d32f2f" : "#e08a00",
      title: `${a.title} · ${new Date(a.opened * 1000).toLocaleString()}` }))
    .concat(tlLog.filter((e) => e.ts >= t0).map((e) => ({ ts: e.ts, kind: "log", color: "#1c2420",
      title: `${e.kind}${e.value != null ? " " + e.value : ""} · ${new Date(e.ts * 1000).toLocaleDateString()} ${e.notes || ""}` })));
  const tick = [];
  for (let d = 28; d >= 0; d -= 7) tick.push([now - d * 86400, d ? new Date((now - d * 86400) * 1000).toLocaleDateString([], { day: "numeric", month: "short" }) : "today"]);
  chart($("#h-chart"), { t0, t1: now, marks, tick, rows: [
    row("Resting", "rest_h", "h", 1), row("Grazing", "graze_h", "h", 1), row("Walking", "walk_h", "h", 1),
    row("Collar temp.", "temp_avg", "°C", 1)] });
}

async function renderTemp() {
  const id = selected, now = Date.now() / 1000;

  const pts = (await get(`api/cows/${encodeURIComponent(id)}/track?hours=24&bucket=600`)).filter((r) => r.temp_c != null);
  if (id !== selected) return;
  const series = pts.map((r) => [r.ts, r.temp_c]);
  const tick = [];
  for (let h = 24; h >= 0; h -= 6) tick.push([now - h * 3600, h ? new Date((now - h * 3600) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "now"]);
  chart($("#temp-chart"), { t0: now - 86400, t1: now, tick, rows: [{ label: "Collar temperature", unit: "°C", dp: 1, pts: series }] });
}

let daily = [];
const fmtM = (v, unit) => v == null ? "–" : `${unit === "°C" && v > 0 ? "+" : ""}${v.toFixed(1)} ${unit}`;
const rowClass = (m) => m.flag ? "bad" : m.z != null && Math.abs(m.z) > 2 ? "watch" : "";
const status = (c) => c.unusual ? ["bad", "Unusual"] : c.health && c.health.reasons ? ["ok", "Normal"] : ["learn", "Learning"];

function renderHealth() {
  const el = document.querySelector(".health");
  if (!el) return;
  const c = selected && cows.find((x) => x.collar_id === selected);
  const min = '<button class="h-min" title="Collapse / expand">–</button>';
  el.hidden = !!c;
  if (c) return renderDaily();
  let html;
  {
    const odd = cows.filter((x) => x.status && x.status !== "ok"), learning = cows.filter((x) => status(x)[0] === "learn").length;
    const meta = (cows.find((x) => x.health) || { health: { metrics: {} } }).health.metrics;
    const med = (k) => {
      const v = cows.map((x) => x.health && x.health.metrics[k] && x.health.metrics[k].today).filter((v) => v != null)
        .sort((a, b) => a - b);
      return v.length ? v[v.length >> 1] : null;
    };
    html = `<div class="h-head"><b>Herd health</b> <span class="pill ${odd.length ? "bad" : "ok"}">${odd.length ? `${odd.length} need attention` : "all OK"}</span>
      ${learning ? `<span class="pill learn">${learning} learning</span>` : ""}${min}</div>
      ${odd.map((x) => `<div class="h-cow" data-id="${esc(x.collar_id)}"><b>${esc(label(x))}</b>
        <span>${(x.alerts || []).map((al) => esc(al.title)).join(" · ")}</span></div>`).join("")}
      <table><tr><th>Herd, last 24 h</th><th>median</th></tr>
      ${["rest", "graze", "walk", "sleep_area", "dist_km", "milk"].filter((k) => meta[k]).map((k) =>
        `<tr><td>${esc(meta[k].label)}</td><td>${fmtM(med(k), meta[k].unit)}</td></tr>`).join("")}</table>
      <p class="h-note">Each cow is compared with her own usual days. Click one for details.</p>`;
  }
  if (el._html !== html) { el.innerHTML = html; el._html = html; }
}

async function loadLog() {
  const id = selected;
  const rows = await get(`api/cows/${encodeURIComponent(id)}/health?days=60`);
  if (id !== selected) return;
  tlLog = rows;
  renderTimeline();
  $("#hlog-list").innerHTML = rows.map((e) => `<li><span class="muted">${new Date(e.ts * 1000).toLocaleDateString()}</span>
    <span class="kind k-${esc(e.kind)}">${esc(e.kind)}</span>${e.value != null ? ` ${e.value}${e.kind === "milk" ? " kg" : ""}` : ""}
    ${e.notes ? ` · ${esc(e.notes)}` : ""}<button data-del="${e.id}" title="Delete">×</button></li>`).join("")
    || '<li class="muted">Nothing logged yet.</li>';
}

async function loadDaily() {
  const id = selected;
  const all = await get(`api/cows/${encodeURIComponent(id)}/daily?days=30`);
  if (id !== selected) return;
  tlDaily = all;
  const rows = all.slice(-14);
  daily = rows;
  renderTimeline();
  renderHealth();
  renderDaily();
}

const hrs = (v) => v == null ? "–" : `${v} h`;
const DAY_COLS = [
  ["Distance", (d) => km(d.dist_m), (d) => d.dist_m / 1000, "dist_km"],
  ["Down", (d) => dur(d.down_min * 60), (d) => d.down_min],
  ["Bouts", (d) => d.down_bouts, (d) => d.down_bouts],
  ["Resting", (d) => hrs(d.rest_h), (d) => d.rest_h, "rest"],
  ["Grazing", (d) => hrs(d.graze_h), (d) => d.graze_h, "graze"],
  ["Walking", (d) => hrs(d.walk_h), (d) => d.walk_h, "walk"],
  ["Sleep area", (d) => hrs(d.sleep_h), (d) => d.sleep_h, "sleep_area"],
  ["Temp °C", (d) => d.temp_avg ?? "–", (d) => d.temp_avg, "temp"],
  ["Milk", (d) => d.milk_kg == null ? "–" : `${d.milk_kg} kg`, (d) => d.milk_kg, "milk"],
];
const SAME_UNIT = new Set(["dist_km", "rest", "graze", "walk", "sleep_area", "milk"]);

const TREND_H = 20;
function trend(vals, usual, now, cls, col) {
  const pts = vals.map((v, i) => [i, v]).filter((p) => p[1] != null);
  const all = pts.map((p) => p[1]).concat(usual ?? [], now ?? []);
  if (pts.length < 2 && now == null) return "";
  let lo = Math.min(...all), hi = Math.max(...all);
  if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
  const n = vals.length, x = (i) => 2 + i / n * 96, y = (v) => TREND_H - 3 - (v - lo) / (hi - lo) * (TREND_H - 6);
  const dot = (i, v, c) => `<line class="${c}" x1="${x(i)}" x2="${x(i)}" y1="${y(v)}" y2="${y(v)}"/>`;
  return `<svg class="trend ${cls}" data-col="${col}" viewBox="0 0 100 ${TREND_H}" preserveAspectRatio="none">`
    + (usual != null ? `<line class="t-usual" x1="0" x2="100" y1="${y(usual)}" y2="${y(usual)}"/>` : "")
    + (pts.length > 1 ? `<polyline points="${pts.map(([i, v]) => `${x(i)},${y(v)}`).join(" ")}"/>` : "")
    + (now != null ? dot(n, now, "t-now") : "") + `<line class="t-cross" x1="0" x2="0" y1="0" y2="${TREND_H}" hidden/>`
    + `</svg>`;
}
let trendTips = [];

function renderDaily() {
  const c = selected && cows.find((x) => x.collar_id === selected);
  if (!c || !daily.length) return;
  const ms = (c.health && c.health.metrics) || {}, today = new Date().toISOString().slice(0, 10);
  const past = daily.filter((d) => d.day !== today), cur = daily.find((d) => d.day === today);
  const day = (d) => new Date(d.day + "T12:00").toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  const tip = (m) => m ? ` title="last 24 h ${fmtM(m.today, m.unit)} · usual ${fmtM(m.usual, m.unit)}${m.base === "herd" ? " (herd)" : ""}"` : "";
  const todayRow = cur ? `<tr class="today"><th>Today</th>${DAY_COLS.map(([, f, , k]) =>
    `<td class="${k && ms[k] ? rowClass(ms[k]) : ""}"${tip(ms[k])}>${f(cur) ?? "–"}</td>`).join("")}</tr>` : "";
  const n = past.length;
  trendTips = DAY_COLS.map(([, f, , k]) => {
    const m = k && ms[k], tips = past.map((d, i) => ({ at: (2 + i / n * 96) / 100, day: day(d), text: f(d) ?? "–" }));
    if (m && SAME_UNIT.has(k) && m.today != null) tips.push({ at: 0.98, day: "Last 24 h", text: fmtM(m.today, m.unit), now: true });
    return { tips, usual: m && m.usual != null ? fmtM(m.usual, m.unit) + (m.base === "herd" ? " (herd)" : "") : null };
  });
  const trendRow = `<tr class="trends"><th>14 days<br><small>- - usual</small></th>${DAY_COLS.map(([, , num, k], col) => {
    const m = k && ms[k], comparable = m && SAME_UNIT.has(k);
    return `<td>${trend(past.map(num), comparable ? m.usual : null, comparable ? m.today : null, m ? rowClass(m) : "", col)}</td>`;
  }).join("")}</tr>`;
  const html = `<thead><tr><th>Day by day</th>${DAY_COLS.map(([l]) => `<th>${l}</th>`).join("")}</tr>${todayRow}${trendRow}</thead>
    <tbody>${past.slice().reverse().map((d) => `<tr><th>${day(d)}</th>${DAY_COLS.map(([, f]) => `<td>${f(d) ?? "–"}</td>`).join("")}</tr>`).join("")}</tbody>`;
  const t = $("#daily");
  if (t._html !== html) { t.innerHTML = html; t._html = html; }
  document.body.style.setProperty("--daily-h", $("#daily-bar").offsetHeight + "px");
}

async function select(id) {
  if (selected === id) return;
  setLive(id, selected); selected = id; refresh();
  selectedTs = (cows.find((c) => c.collar_id === id) || {}).ts;
  const cow = cows.find((c) => c.collar_id === id) || { collar_id: id };
  $("#detail").hidden = false; $("#daily-bar").hidden = false;
  $("#d-title").textContent = label(cow);
  for (const k of ["name", "breed", "birth_date", "notes"]) $("#profile").elements[k].value = cow[k] || "";
  $("#d-age").textContent = age(cow.birth_date) ? `${age(cow.birth_date)} old` : "";
  daily = []; tlDaily = []; tlLog = [];
  renderStatus();
  document.body.classList.add("detail-open");
  $("#t-heat-sel").checked = true;
  renderList();
  refreshMarkerClasses();
  renderHealth();
  P = null;
  loadPath().then(loadHeat);
  renderTemp();
  loadLog();
  loadDaily();
}

const STAY_COLOR = (s) => (!s.down ? "#e9e9e9" : s.down.p_rest >= 0.5 ? "#2f6bff" : "#ffa31a");
const stayWhat = (s) => !s.down ? "Standing / grazing in place"
  : `Cow down · resting ${pct(s.down.p_rest)} · eating ${pct(s.down.p_eating)}`;
const bearing = (a, b) => Math.atan2((b[1] - a[1]) * Math.cos(a[0] * Math.PI / 180), b[0] - a[0]) * 180 / Math.PI;
const ARROW = (deg, color) => `<svg width="14" height="14" viewBox="-7 -7 14 14" style="transform:rotate(${deg}deg)">
  <path d="M0 -6 5 5 0 2 -5 5z" fill="${color}" stroke="#000" stroke-width=".8"/></svg>`;
let P = null;
const ll = (p) => [p[0], p[1]];
let pathRenderer, ghost, hoverTip, highlight;

function spline(pts, steps = 6) {
  if (pts.length < 3) return pts.slice();
  const out = [pts[0]];
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(i - 1, 0)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(i + 2, pts.length - 1)];
    for (let k = 1; k <= steps; k++) {
      const t = k / steps, t2 = t * t, t3 = t2 * t;
      out.push([0, 1].map((d) => 0.5 * (2 * p1[d] + (-p0[d] + p2[d]) * t + (2 * p0[d] - 5 * p1[d] + 4 * p2[d] - p3[d]) * t2
        + (-p0[d] + 3 * p1[d] - 3 * p2[d] + p3[d]) * t3)));
    }
  }
  return out;
}

function positionAt(t) {
  const path = P.path;
  if (t <= path[0][2]) return path[0];
  for (let i = 1; i < path.length; i++) {
    if (path[i][2] >= t) {
      const a = path[i - 1], b = path[i], f = (t - a[2]) / Math.max(b[2] - a[2], 1);
      return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, t];
    }
  }
  return path[path.length - 1];
}

async function loadPath(keepScrub = false) {
  const id = selected;

  const prev = keepScrub && P ? Number($("#scrub").value) : null;
  const wasAtEnd = !P || prev >= P.t1 - 30;
  if (!id) return;

  const v = $("#path-hours").value, bed = v === "bed", hours = bed ? 36 : Number(v);
  const tl = await get(`api/cows/${encodeURIComponent(id)}/timeline?hours=${hours}${bed ? "&since=sleep" : ""}`);
  if (id !== selected) return;
  pathLayer.clearLayers();
  pathRenderer = pathRenderer || L.canvas({ pane: "path", tolerance: 8, padding: 1 });
  const now = Date.now() / 1000;
  const oldT0 = P && P.t0;
  P = { path: tl.path, segs: tl.segments, t0: Math.min(tl.t0 ?? now - hours * 3600, now - 600), t1: now, stopNo: new Map(), since: tl.t0 ?? now - hours * 3600 };
  if (oldT0 && Math.abs(oldT0 - P.t0) > 60) loadHeat();
  $("#scrub").min = P.t0; $("#scrub").max = P.t1; $("#scrub").value = P.t1;
  if (P.path.length) drawPath();
  renderItinerary(bed ? "since she arrived at the sleeping area" : `in the last ${hours} h`);
  if (prev !== null && !wasAtEnd) scrubTo(prev); else scrubTo(P.t1, false);
}

function drawPath() {
  const { path, segs, t0, t1 } = P;
  const age = (ts) => Math.max(0, Math.min(1, (ts - t0) / (t1 - t0)));

  let run = [path[0]];
  const runs = [];
  for (let i = 1; i < path.length; i++) {
    if (path[i][3]) { runs.push(run); run = [];
      L.polyline([ll(path[i - 1]), ll(path[i])], { renderer: pathRenderer, color: "#bbb", weight: 2, dashArray: "4 6", interactive: false }).addTo(pathLayer);
    }
    if (!run.length || run[run.length - 1][0] !== path[i][0] || run[run.length - 1][1] !== path[i][1]) run.push(path[i]);
    else run[run.length - 1] = path[i];
  }
  runs.push(run);

  const legs = [];
  for (const r of runs) {
    if (r.length < 2) continue;
    const all = [];
    for (let i = 0; i < r.length - 1; i++) {
      const piece = spline(r.slice(Math.max(0, i - 1), i + 3).map(ll), 8);
      const off = i === 0 ? 0 : 8;
      const leg = piece.slice(off, off + 9);
      all.push(...(i ? leg.slice(1) : leg));
      legs.push([leg, age(r[i + 1][2])]);
    }
    L.polyline(all, { renderer: pathRenderer, color: "#000", weight: 14, opacity: 0.35, interactive: false }).addTo(pathLayer);
  }
  for (const [leg, a] of legs)
    L.polyline(leg, { renderer: pathRenderer, color: ageColor(a), weight: 9 + 2 * a, opacity: 1, interactive: false }).addTo(pathLayer);

  let acc = 0;
  for (let i = 1; i < path.length; i++) {
    if (path[i][3]) continue;
    const d = map.distance(ll(path[i - 1]), ll(path[i]));
    acc += d;
    if (acc > 60 && d > 8) {
      acc = 0;
      const p = path[i - 1], q = path[i];
      L.marker([(p[0] + q[0]) / 2, (p[1] + q[1]) / 2], { pane: "pathTop", interactive: false,
        icon: L.divIcon({ className: "arrow", html: ARROW(bearing(p, q), ageColor(age(q[2]))), iconSize: [16, 16] }) }).addTo(pathLayer);
    }
  }

  for (let h = Math.ceil(t0 / 3600) * 3600; h < t1; h += 3600) {
    if (h < path[0][2] || h > path[path.length - 1][2]) continue;
    const pos = positionAt(h);
    if (segs.some((s) => s.type === "stay" && map.distance([s.lat, s.lon], ll(pos)) < 25)) continue;
    L.marker([pos[0], pos[1]], { pane: "pathTop", interactive: false,
      icon: L.divIcon({ className: "tick", html: `<span>${hm(h)}</span>`, iconSize: [0, 0] }) }).addTo(pathLayer);
  }

  L.marker([path[0][0], path[0][1]], { pane: "pathTop", interactive: false,
    icon: L.divIcon({ className: "start-flag", html: `<span>start ${hm(path[0][2])}</span>`, iconSize: [10, 10] }) }).addTo(pathLayer);
  let n = 0;
  segs.forEach((s, k) => {
    if (s.type !== "stay") return;
    P.stopNo.set(k, ++n);
    const size = Math.round(18 + Math.min(16, Math.sqrt(s.duration_s / 60) * 2));
    s.marker = L.marker([s.lat, s.lon], { pane: "pathTop",
      icon: L.divIcon({ className: "stop", iconSize: [size, size],
        html: `<span style="background:${STAY_COLOR(s)};opacity:${(0.6 + 0.4 * age(s.end)).toFixed(2)}">${n}</span>` }) })
      .bindTooltip(`<b>#${n}</b> ${hm(s.start)}–${hm(s.end)} (${dur(s.duration_s)})<br>${stayWhat(s)}` +
        (s.down ? `<br><small>confidence ${pct(s.down.confidence)} · down from GNSS, rest/eat from ${s.down.source || "bout length"}</small>` : ""), { direction: "top" })
      .on("click", () => scrubTo(s.start))
      .addTo(pathLayer);
  });

  L.polyline(path.map((p) => [p[0], p[1]]), { renderer: pathRenderer, weight: 18, opacity: 0 })
    .on("mousemove", (e) => {
      let best = 0, bd = Infinity;
      path.forEach((p, i) => { const d = map.distance(ll(p), e.latlng); if (d < bd) { bd = d; best = i; } });
      hoverTip = hoverTip || L.tooltip({ direction: "top", offset: [0, -6], className: "time-tip" });
      hoverTip.setLatLng(e.latlng).setContent(`${hm(path[best][2])} · click to jump here`).addTo(map);
      e.target._hoverT = path[best][2];
    })
    .on("mouseout", () => hoverTip && hoverTip.remove())
    .on("click", (e) => e.target._hoverT && scrubTo(e.target._hoverT))
    .addTo(pathLayer);
}

function renderItinerary(when) {
  const { segs } = P;
  const stays = segs.filter((s) => s.type === "stay"), moves = segs.filter((s) => s.type === "move");
  const down = stays.filter((s) => s.down), rest = down.filter((s) => s.down.p_rest >= 0.5);
  $("#path-sum").innerHTML = segs.length ? `
    <span><b>${km(moves.reduce((a, s) => a + s.dist_m, 0))}</b> walked</span>
    <span><b>${stays.length}</b> stops</span>
    <span><b>${dur(down.reduce((a, s) => a + s.duration_s, 0))}</b> down</span>
    <span><b>${rest.length}</b> rest · <b>${down.length - rest.length}</b> eating</span>` : `No positions ${when}.`;
  $("#itin").innerHTML = segs.map((s, k) => ({ s, k })).reverse().map(({ s, k }) => s.type === "stay"
    ? `<li data-k="${k}"><span class="num" style="background:${STAY_COLOR(s)}">${P.stopNo.get(k) || "•"}</span>
        <div><b>${hm(s.start)}–${hm(s.end)}</b> · ${dur(s.duration_s)}<br><small>${stayWhat(s)}</small></div></li>`
    : `<li data-k="${k}" class="it-move"><span class="num">${s.gap ? "⋯" : "↝"}</span>
        <div>${hm(s.start)}–${hm(s.end)} · ${s.gap ? "no data part of the way · " : ""}walked ${km(s.dist_m)}
        ${s.end > s.start ? `<small>(${(s.dist_m / Math.max(s.end - s.start, 1) * 3.6).toFixed(1)} km/h)</small>` : ""}</div></li>`).join("");
}

function highlightSeg(k) {
  if (highlight) { highlight.remove(); highlight = null; }
  const s = P && P.segs[k];
  if (!s) return;
  const pts = P.path.slice(s.i0, s.i1 + 1).map((p) => [p[0], p[1]]);
  if (s.type === "stay" || pts.length < 2) {
    highlight = L.circleMarker([s.lat ?? pts[0][0], s.lon ?? pts[0][1]], { pane: "pathTop", radius: 22, color: "#fff", weight: 3, fill: false }).addTo(map);
  } else {
    highlight = L.polyline(pts, { pane: "pathTop", color: "#fff", weight: 9, opacity: 0.85, interactive: false }).addTo(map);
  }
}

function focusSeg(k) {
  const s = P && P.segs[k];
  if (!s) return;
  if (s.type === "stay") map.setView([s.lat, s.lon], Math.max(map.getZoom(), 18));
  else map.fitBounds(L.latLngBounds(P.path.slice(s.i0, s.i1 + 1).map((p) => [p[0], p[1]])), { maxZoom: 18, padding: [60, 60] });
  scrubTo(s.start);
}

function scrubTo(t, show = true) {
  if (!P || !P.path.length) { $("#scrub-time").textContent = ""; return; }
  t = Math.max(P.t0, Math.min(P.t1, t));
  $("#scrub").value = t;
  const before = t < P.path[0][2];
  const pos = positionAt(t);
  const k = P.segs.findIndex((s) => s.start <= t && t <= s.end);
  const s = P.segs[k];
  $("#scrub-time").innerHTML = before ? `${hm(t)} · no data yet` :
    `<b>${hm(t)}</b> · ${!s ? "" : s.type === "stay" ? `stop #${P.stopNo.get(k)} · ${stayWhat(s)}` : s.gap ? "no data (out of range?)" : "walking"}`;
  for (const li of document.querySelectorAll("#itin li")) li.classList.toggle("now", Number(li.dataset.k) === k);
  if (!show) { if (ghost) ghost.remove(); ghost = null; return; }
  ghost = ghost || L.marker(ll(pos), { pane: "cows", interactive: false, icon: L.divIcon({ className: "ghost", iconSize: [22, 22] }) });
  ghost.setLatLng([pos[0], pos[1]]).addTo(map);
  const row = document.querySelector("#itin li.now");
  if (row) row.scrollIntoView({ block: "nearest" });
}

async function loadHeat() {
  if (!$("#t-heat").checked) return heatLayer.setLatLngs([]);

  const own = $("#t-heat-sel").checked && selected;
  $("#t-heat-hours").disabled = !!own;
  $("#t-heat-hours").title = own ? "Following the cow's path window (set it in her panel)" : "Heatmap period";

  let u = own ? `api/heatmap?since=${Math.floor(P ? P.since : Date.now() / 1000 - 86400)}&cell=10`
    : `api/heatmap?hours=${$("#t-heat-hours").value}&cell=10`;
  if (own) u += `&collar_id=${encodeURIComponent(selected)}`;
  const cells = await get(u);

  heatBase = own ? { max: 0.9, radius_m: 45 } : { max: 3, radius_m: 26 };
  heatLayer.setOptions(heatScaled());
  heatLayer.setLatLngs(cells);
}

let heatBase = { max: 3, radius_m: 26 };
const heatScaled = () => {

  const r = Math.min(60, Math.max(4, metresToPx(heatBase.radius_m)));
  return { max: heatBase.max, radius: r, blur: r * 1.1, maxZoom: map.getZoom() };
};

let features = [], editing = false, drawing = null;

async function loadFeatures() {
  features = await get("api/features");
  drawFeatures();
}

const metresToPx = (m) => {
  const mpp = 40075016.686 * Math.cos(map.getCenter().lat * Math.PI / 180) / 2 ** (map.getZoom() + 8);
  return Math.max(2, m / mpp);
};

function shapeFor(f) {
  const style = { ...(KIND_STYLE[f.kind] || KIND_STYLE.default), interactive: editing };
  const g = L.layerGroup();
  const tip = (l) => (editing ? l.bindTooltip(`${esc(f.name || f.kind)} (${esc(f.kind)})`, { sticky: true }) : l);
  if (f.geom === "point") {
    if (f.props.range_m && $("#t-signal").checked) {
      L.circle(f.coords[0], { ...style, radius: f.props.range_m, interactive: false }).addTo(g);
    }
    if (f.kind === "sleep") {
      L.circle(f.coords[0], { ...style, radius: f.props.radius_m || 40, interactive: false }).addTo(g);
    }
    L.marker(f.coords[0], { interactive: editing,
      icon: L.divIcon({ className: "house", html: POINT_ICON[f.kind] || HOUSE_SVG, iconSize: [26, 26] }) })
      .bindTooltip(f.kind === "sleep" ? `${esc(f.name || "Sleeping point")} · cows sleep here ${esc(f.props.from || "21:00")}–${esc(f.props.to || "06:00")}`
        : `${esc(f.name || f.kind)}${f.props.range_m ? ` · LoRa range ~${km(f.props.range_m)}` : ""}`)
      .addTo(g);
  } else if (f.geom === "line") {
    if (f.props.width_m) {
      Object.assign(L.polyline(f.coords, { color: style.color, opacity: 0.25, weight: metresToPx(f.props.width_m),
        lineCap: "round", lineJoin: "round", interactive: false }), { _m: f.props.width_m }).addTo(g);
    }
    tip(L.polyline(f.coords, style)).addTo(g);
  } else {
    if (f.props.margin_m) {
      Object.assign(L.polyline([...f.coords, f.coords[0]], { color: style.color, opacity: 0.22,
        weight: metresToPx(2 * f.props.margin_m), lineJoin: "round", interactive: false }), { _m: 2 * f.props.margin_m }).addTo(g);
    }
    tip(L.polygon(f.coords, style)).addTo(g);
  }
  return g;
}

function drawFeatures() {
  featLayer.clearLayers();
  editLayer.clearLayers();
  if (!$("#t-feat").checked) return;
  for (const f of features) {
    const shape = shapeFor(f).addTo(featLayer);
    if (editing) {
      shape.eachLayer((l) => l.on("click", (e) => { L.DomEvent.stop(e); featurePopup(f, e.latlng); }));
      addHandles(f);
    }
  }
  if (drawing) drawing.preview.addTo(editLayer);
}

const handle = (ll, cls, size) => L.marker(ll, { pane: "edit", draggable: true, icon: L.divIcon({ className: cls, iconSize: [size, size] }) });

function addHandles(f) {
  const n = f.coords.length, min = GEOM_MIN[f.geom];
  f.coords.forEach((p, i) => {
    handle(p, f.geom === "point" ? "node big" : "node", f.geom === "point" ? 16 : 12)
      .on("drag", (e) => { f.coords[i] = [e.latlng.lat, e.latlng.lng]; liveRedraw(); })
      .on("dragend", () => saveFeature(f))
      .on("click", (e) => f.geom === "point" && featurePopup(f, e.latlng))
      .on("contextmenu", () => {
        if (n <= min) return alert(`A ${f.geom} needs at least ${min} node(s). Click the shape to delete it instead.`);
        f.coords.splice(i, 1);
        saveFeature(f);
      })
      .addTo(editLayer);
  });
  if (f.geom === "point") return;

  const segs = f.geom === "polygon" ? n : n - 1;
  for (let i = 0; i < segs; i++) {
    const a = f.coords[i], b = f.coords[(i + 1) % n];
    handle([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], "mid", 9)
      .on("click", (e) => { f.coords.splice(i + 1, 0, [e.latlng.lat, e.latlng.lng]); saveFeature(f); })
      .on("dragend", (e) => { const ll = e.target.getLatLng(); f.coords.splice(i + 1, 0, [ll.lat, ll.lng]); saveFeature(f); })
      .addTo(editLayer);
  }

  if (f.geom === "line") {
    for (const [end, prev, at] of [[f.coords[n - 1], f.coords[n - 2], n], [f.coords[0], f.coords[1], 0]]) {
      const ext = [end[0] + (end[0] - prev[0]) * 0.35, end[1] + (end[1] - prev[1]) * 0.35];
      handle(ext, "ext", 14)
        .bindTooltip("drag or click to extend")
        .on("click", () => { f.coords.splice(at, 0, ext); saveFeature(f); })
        .on("dragend", (e) => { const ll = e.target.getLatLng(); f.coords.splice(at, 0, [ll.lat, ll.lng]); saveFeature(f); })
        .addTo(editLayer);
    }
  }
}

function liveRedraw() {
  featLayer.clearLayers();
  for (const g of features) shapeFor(g).addTo(featLayer);
}

async function saveFeature(f) {
  try {
    if (f.id) await send("PUT", `api/features/${f.id}`, f);
    else f.id = (await send("POST", "api/features", f)).id;
  } catch (err) { alert(`Could not save: ${err.message}`); }
  await loadFeatures();
  refresh();
}

function featurePopup(f, latlng) {
  const props = { ...propsFor(f.kind, f.geom), ...f.props };
  const div = L.DomUtil.create("div", "feat-form");
  div.innerHTML = `<label>Name <input name="name" value="${esc(f.name)}"></label>
    <label>Kind <input name="kind" value="${esc(f.kind)}" list="kinds"></label>
    <datalist id="kinds">${Object.keys(KIND_STYLE).filter((k) => k !== "default").map((k) => `<option value="${k}">`).join("")}</datalist>
    ${Object.entries(props).map(([k, v]) => `<label>${esc(k)} <input data-prop="${esc(k)}" value="${esc(v)}"></label>`).join("")}
    <div><button data-a="save">Save</button> <button data-a="del">Delete shape</button></div>`;
  const pop = L.popup().setLatLng(latlng).setContent(div).openOn(map);
  div.addEventListener("click", async (e) => {
    const a = e.target.dataset.a;
    if (a === "save") {
      f.name = div.querySelector("[name=name]").value || null;
      f.kind = div.querySelector("[name=kind]").value || f.kind;
      f.props = {};
      for (const inp of div.querySelectorAll("[data-prop]")) {
        if (inp.value === "") continue;
        f.props[inp.dataset.prop] = isNaN(Number(inp.value)) ? inp.value : Number(inp.value);
      }
      map.closePopup(pop);
      saveFeature(f);
    } else if (a === "del" && confirm(`Delete "${f.name || f.kind}"?`)) {
      map.closePopup(pop);
      await send("DELETE", `api/features/${f.id}`);
      await loadFeatures();
      refresh();
    }
  });
}

function startDrawing(kind, geom) {
  stopDrawing();
  drawing = { kind, geom, name: null, props: propsFor(kind, geom), coords: [],
    preview: L.polyline([], { ...(KIND_STYLE[kind] || KIND_STYLE.default), pane: "edit" }).addTo(editLayer) };
  document.body.classList.add("drawing");
  map.doubleClickZoom.disable();
  $("#t-finish").hidden = geom === "point";
  $("#edit-hint").textContent = geom === "point" ? `Click the map to place the ${kind}. Esc cancels.`
    : `Click the map to add ${kind} nodes, then press Finish (or double-click). Esc cancels.`;
}

function stopDrawing() {
  if (drawing) drawing.preview.remove();
  drawing = null;
  document.body.classList.remove("drawing");
  map.doubleClickZoom.enable();
  $("#t-finish").hidden = true;
  $("#edit-hint").textContent = "Drag a node to move it · click a ◦ midpoint to add one · drag a ⊕ past a line's end to extend it · right-click a node to delete it · click a shape to edit or delete it";
}

async function finishDrawing() {
  const d = drawing;
  if (!d) return;
  if (d.coords.length < GEOM_MIN[d.geom]) return alert(`Need at least ${GEOM_MIN[d.geom]} nodes.`);
  stopDrawing();
  await saveFeature({ kind: d.kind, geom: d.geom, name: null, props: d.props, coords: d.coords });
}

function bindToolbar() {
  $("#t-cows").onchange = (e) => (e.target.checked ? cowLayer.addTo(map) : cowLayer.remove());
  $("#tb-toggle").onclick = () => {
    const open = $("#toolbar").classList.toggle("collapsed") === false;
    $("#tb-toggle").setAttribute("aria-expanded", open);
  };
  $("#t-heat").onchange = $("#t-heat-hours").onchange = $("#t-heat-sel").onchange = loadHeat;
  $("#t-feat").onchange = $("#t-signal").onchange = drawFeatures;
  $("#t-edit").onclick = () => {
    editing = !editing;
    $("#t-edit").classList.toggle("on", editing);
    $("#edit-tools").hidden = !editing;
    if (!editing) stopDrawing();
    $("#t-feat").checked = true;
    drawFeatures();
  };
  for (const b of document.querySelectorAll("[data-new]")) b.onclick = () => startDrawing(b.dataset.new, b.dataset.geom);
  $("#t-finish").onclick = finishDrawing;

  map.on("click", (e) => {
    if (!drawing) return;
    const last = drawing.coords[drawing.coords.length - 1];
    if (last && map.distance(last, e.latlng) < 1) return;
    drawing.coords.push([e.latlng.lat, e.latlng.lng]);
    if (drawing.geom === "point") return finishDrawing();
    drawing.preview.setLatLngs(drawing.geom === "polygon" ? [...drawing.coords, drawing.coords[0]] : drawing.coords);
  });
  map.on("dblclick", () => drawing && finishDrawing());
  document.addEventListener("keydown", (e) => e.key === "Escape" && stopDrawing());

  for (const b of document.querySelectorAll("#tabs button")) b.onclick = () => {
    for (const o of document.querySelectorAll("#tabs button")) o.classList.toggle("on", o === b);
    $("#cows").hidden = b.dataset.tab !== "cows";
    $("#alerts-pane").hidden = b.dataset.tab !== "alerts";
  };
  $("#a-closed").onchange = loadAlerts;
  $("#alerts").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-alert]");
    if (b) {
      const a = alertsList.find((x) => String(x.id) === b.dataset.alert);
      const verdict = a && a.verdict === b.dataset.v ? null : b.dataset.v;
      const note = verdict && verdict !== "real" ? prompt("Note (optional): why?") : null;
      await send("PUT", `api/alerts/${b.dataset.alert}`, { verdict, note: note || null });
      return refresh();
    }
    const li = e.target.closest("li[data-cow]");
    if (li && li.dataset.cow) select(li.dataset.cow);
  });
  $("#cows").addEventListener("click", (e) => {
    const li = e.target.closest("li");
    if (li) select(li.dataset.id);
  });
  $("#itin").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-k]");
    if (li) focusSeg(Number(li.dataset.k));
  });
  $("#itin").addEventListener("mouseover", (e) => {
    const li = e.target.closest("li[data-k]");
    if (li) highlightSeg(Number(li.dataset.k));
  });
  $("#itin").addEventListener("mouseleave", () => highlightSeg(-1));
  $("#scrub").oninput = () => scrubTo(Number($("#scrub").value));
  $("#path-hours").onchange = () => loadPath().then(loadHeat);

  const tTip = document.createElement("div");
  tTip.className = "c-tip t-tip"; tTip.hidden = true; document.body.appendChild(tTip);
  $("#daily").addEventListener("mousemove", (e) => {
    const svg = e.target.closest("svg.trend");
    for (const o of document.querySelectorAll("svg.trend .t-cross:not([hidden])")) if (!svg || !svg.contains(o)) o.setAttribute("hidden", "");
    if (!svg) { tTip.hidden = true; return; }
    const r = svg.getBoundingClientRect(), f = (e.clientX - r.left) / r.width, col = trendTips[svg.dataset.col];
    if (!col || !col.tips.length) return;
    const p = col.tips.reduce((b, t) => (Math.abs(t.at - f) < Math.abs(b.at - f) ? t : b));
    const cross = svg.querySelector(".t-cross");
    cross.setAttribute("x1", p.at * 100); cross.setAttribute("x2", p.at * 100); cross.removeAttribute("hidden");
    tTip.innerHTML = `<b>${esc(p.day)}</b> ${esc(String(p.text))}${col.usual ? `<br><span class="muted">usual ${esc(col.usual)}</span>` : ""}`;
    tTip.hidden = false;
    tTip.style.left = Math.min(e.clientX + 12, innerWidth - tTip.offsetWidth - 4) + "px";
    tTip.style.top = (r.top - tTip.offsetHeight - 6) + "px";
  });
  $("#daily").addEventListener("mouseleave", () => {
    tTip.hidden = true;
    for (const o of document.querySelectorAll("svg.trend .t-cross")) o.setAttribute("hidden", "");
  });
  $("#t-labels").onchange = $("#t-icons").onchange = () => refreshMarkerClasses();
  $("#close").onclick = () => {
    $("#detail").hidden = true; $("#daily-bar").hidden = true; setLive(null, selected); selected = null;
    document.body.classList.remove("detail-open");
    $("#t-heat-sel").checked = false;
    pathLayer.clearLayers();
    highlightSeg(-1);
    if (ghost) { ghost.remove(); ghost = null; }
    daily = [];
    renderList(); refreshMarkerClasses(); loadHeat(); renderHealth();
  };
  $("#hlog").elements.date.valueAsDate = new Date();
  $("#hlog").elements.kind.onchange = (e) => { $("#hlog").elements.value.placeholder = e.target.value === "milk" ? "kg" : "value"; };
  $("#hlog").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target.elements, day = f.date.valueAsDate, today = new Date().toDateString();

    const ts = !day || new Date(day.getTime() + day.getTimezoneOffset() * 60000).toDateString() === today
      ? Math.floor(Date.now() / 1000)
      : Math.floor(new Date(f.date.value + "T12:00").getTime() / 1000);
    try {
      await send("POST", `api/cows/${encodeURIComponent(selected)}/health`, {
        kind: f.kind.value, ts, notes: f.notes.value || null, value: f.value.value === "" ? null : Number(f.value.value) });
    } catch (err) { return alert(err.message); }
    f.value.value = ""; f.notes.value = "";
    loadLog(); loadDaily(); refresh();
  });
  $("#hlog-list").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-del]");
    if (!b || !confirm("Delete this entry?")) return;
    await send("DELETE", `api/health/${b.dataset.del}`);
    loadLog(); loadDaily(); refresh();
  });
  $("#profile").addEventListener("submit", async (e) => {
    e.preventDefault();
    await send("PUT", `api/cows/${encodeURIComponent(selected)}`, Object.fromEntries(new FormData(e.target)));
    await refresh();
    $("#d-title").textContent = label(cows.find((c) => c.collar_id === selected));
  });
}
