const STALE_S = 15 * 60; // no reading for 15 min = stale
const KIND_STYLE = { // unknown kinds fall back to "default"; add more here freely
  perimeter: { color: "#ffd400", weight: 2.5, fillOpacity: 0.06 },
  river: { color: "#3fa7ff", weight: 5, opacity: 0.9 },
  house: { color: "#ffffff", weight: 1, dashArray: "4 4", fillOpacity: 0.06 },
  tower: { color: "#c9a4ff", weight: 2, dashArray: "6 5", fillOpacity: 0.07 },
  sleep: { color: "#7fd3ff", weight: 2, fillOpacity: 0.15 }, // where the cows should spend the night // future idea: relays collars -> house
  default: { color: "#ffffff", weight: 2, fillOpacity: 0.1 },
};
// props offered in the editor, by kind (then by geometry); any other prop already on a feature is shown too
const DEFAULT_PROPS = {
  perimeter: { margin_m: 15 }, river: { width_m: 35 }, house: { range_m: 150 }, tower: { range_m: 400 },
  sleep: { radius_m: 40, from: "21:00", to: "06:00" },
  polygon: {}, line: { width_m: 30 }, point: { range_m: 150 },
};
const propsFor = (kind, geom) => ({ ...(DEFAULT_PROPS[kind] || DEFAULT_PROPS[geom]) });
const GEOM_MIN = { polygon: 3, line: 2, point: 1 };
const HOUSE_SVG = `<svg viewBox="0 0 24 24" width="26" height="26"><path d="M3 11 12 3l9 8v10h-6v-6H9v6H3z"
  fill="#fff" stroke="#1f3a2b" stroke-width="1.6" stroke-linejoin="round"/><path d="M10.5 9.5a2.5 2.5 0 0 1 3 0M9 8a4.6 4.6 0 0 1 6 0"
  fill="none" stroke="#2f6bff" stroke-width="1.4" stroke-linecap="round"/></svg>`;

const TOWER_SVG = `<svg viewBox="0 0 24 24" width="26" height="26"><path d="M12 7 7 22M12 7l5 15M8.6 17h6.8M10 12.5h4"
  fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/><path d="M12 7 7 22M12 7l5 15M8.6 17h6.8M10 12.5h4"
  fill="none" stroke="#5b2fb0" stroke-width="1.4" stroke-linecap="round"/><circle cx="12" cy="6" r="2" fill="#b98cff" stroke="#fff"/>
  <path d="M7.5 3.5a6 6 0 0 0 0 5M16.5 3.5a6 6 0 0 1 0 5" fill="none" stroke="#b98cff" stroke-width="1.4" stroke-linecap="round"/></svg>`;
const MOON_SVG = `<svg viewBox="0 0 24 24" width="26" height="26"><circle cx="12" cy="12" r="11" fill="#12324a" stroke="#7fd3ff" stroke-width="1.5"/>
  <path d="M15.5 6.5a6.5 6.5 0 1 0 2 9.5 5.2 5.2 0 0 1-2-9.5z" fill="#ffe9a8"/></svg>`;
const SUN_SVG = `<svg viewBox="0 0 24 24" width="18" height="18"><circle cx="12" cy="12" r="4.5" fill="#ffc83d"/><g stroke="#ffc83d" stroke-width="2" stroke-linecap="round">
  <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/></g></svg>`;
const POINT_ICON = { house: HOUSE_SVG, tower: TOWER_SVG, sleep: MOON_SVG };

// relay network: a tower is "linked" if it is within range of the house or of another linked tower (either side's range)
function linkedTowers() {
  const pts = features.filter((f) => f.geom === "point" && (f.kind === "house" || f.kind === "tower"));
  const range = (f) => f.props.range_m || 0;
  const linked = new Set(pts.filter((f) => f.kind === "house").map((f) => f.id)), links = [];
  for (let grew = true; grew;) {
    grew = false;
    for (const t of pts) {
      if (linked.has(t.id)) continue;
      const via = pts.find((o) => linked.has(o.id) && map.distance(o.coords[0], t.coords[0]) <= Math.max(range(o), range(t)));
      if (via) { linked.add(t.id); links.push([via, t]); grew = true; }
    }
  }
  return { linked, links, towers: pts.filter((f) => f.kind === "tower") };
}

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
// tell the sim which cow is open: she reports every second while it is (expires 30 s after the last call)
const setLive = (id) => fetch("api/sim", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ live: id }) }).catch(() => {});
let simClock = null, lastPath = 0;
const send = (method, u, body) => fetch(u, {
  method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body),
}).then(async (r) => { if (!r.ok) throw new Error((await r.json()).error || r.status); return r.json(); });

let map, heatLayer, featLayer, editLayer, pathLayer, cowLayer;
const markers = {};
let cows = [], selected = null, selectedTs = null;

// ---------------- boot ----------------
(async function boot() {
  const farm = await get("api/farm");
  $("#farm-name").textContent = farm.name;
  const r = farm.tiles.radius_m, [lat, lon] = farm.center; // only request tiles that were downloaded
  const dLat = r / 111320, dLon = r / (111320 * Math.cos(lat * Math.PI / 180));
  map = L.map("map", { minZoom: farm.tiles.min_zoom, maxZoom: 20, zoomControl: false, renderer: L.svg({ padding: 1 }) }).setView(farm.center, 16);
  L.control.zoom({ position: "bottomleft" }).addTo(map); // top-left edge belongs to the toolbar
  // same imagery online, underneath: fills the window beyond the downloaded square (offline: local tiles only)
  if (farm.tiles.source) L.tileLayer(farm.tiles.source, { maxNativeZoom: 19, maxZoom: 20 }).addTo(map);
  L.tileLayer("tiles/{z}/{x}/{y}.jpg", { // downloaded by server/fetch_tiles.py
    minZoom: farm.tiles.min_zoom, maxNativeZoom: farm.tiles.max_zoom, maxZoom: 20,
    attribution: farm.tiles.attribution, bounds: [[lat - dLat, lon - dLon], [lat + dLat, lon + dLon]],
  }).addTo(map);
  // stacking, bottom -> top: shapes, heatmap, path, cows, edit handles. Cows sit above anything they could be confused with.
  for (const [name, z] of [["path", 610], ["pathTop", 620], ["cows", 640], ["edit", 660]]) map.createPane(name).style.zIndex = z;
  featLayer = L.layerGroup().addTo(map);
  heatLayer = L.heatLayer([], { radius: 14, blur: 16, max: 3, maxZoom: 16, minOpacity: 0.1 }).addTo(map);
  pathLayer = L.layerGroup().addTo(map);
  cowLayer = L.layerGroup().addTo(map);
  editLayer = L.layerGroup().addTo(map);
  // bands are in metres: after a zoom only their stroke width changes (no rebuild, so nothing blinks or jumps)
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
  setInterval(() => { if (selected) refresh(); }, 1000); // live while a cow is open
  setInterval(() => { if (selected) setLive(selected); }, 10000);
  setInterval(loadHeat, 60000);
})();

// ---------------- clock: time of day + whether it's sleep time ----------------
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

// ---------------- cows ----------------
const isStale = (c) => !c.ts || Date.now() / 1000 - c.ts > STALE_S;
const cowClass = (c) => ["cow", `s-${c.status || "ok"}`, c.missing && "missing", c.collar_id === selected && "sel",
  selected && c.collar_id !== selected && "dim"]
  .filter(Boolean).join(" ");
const age = (born) => { // "4 y 3 m" from YYYY-MM-DD
  if (!born) return null;
  const b = new Date(born), n = new Date();
  let m = (n.getFullYear() - b.getFullYear()) * 12 + n.getMonth() - b.getMonth() - (n.getDate() < b.getDate() ? 1 : 0);
  return m < 0 || isNaN(m) ? null : m < 24 ? `${m} months` : `${Math.floor(m / 12)} y ${m % 12} m`;
};
// a missing cow keeps her last position on the map, red, with a permanent MISSING label
const cowIcon = (c) => L.divIcon({ className: cowClass(c), iconSize: [20, 20],
  html: c.missing ? '<span class="miss-label">MISSING</span>' : "" });

async function refresh() {
  cows = await get("api/cows");
  const out = cows.filter((c) => c.outside).length;
  const miss = cows.filter((c) => c.missing).length, night = cows.filter((c) => c.out_at_night).length;
  const odd = cows.filter((c) => c.unusual).length;
  const nAct = cows.filter((c) => c.status === "act").length, nWatch = cows.filter((c) => c.status === "watch").length;
  $("#summary").textContent = nAct || nWatch
    ? [nAct && `${nAct} need action`, nWatch && `${nWatch} to watch`, cows.length - nAct - nWatch && `${cows.length - nAct - nWatch} OK`].filter(Boolean).join(" · ")
    : `All ${cows.length} cows OK`;
  renderList();
  loadAlerts();
  if (selected) renderStatus();
  for (const c of cows) {
    if (c.last_lat == null) continue;
    let m = markers[c.collar_id];
    if (!m) {
      m = markers[c.collar_id] = L.marker([c.last_lat, c.last_lon], { pane: "cows", riseOnHover: true,
        icon: cowIcon(c) })
        .on("click", () => select(c.collar_id)).addTo(cowLayer);
      m._cls = cowClass(c);
    }
    m.setLatLng([c.last_lat, c.last_lon]);
    const tip = `<b>${esc(label(c))}</b> · ${(c.alerts || []).map((a) => esc(a.title)).join(", ") || "OK"}<br>`
      + `${c.missing ? "last seen here " : ""}${ago(c.ts)}`;
    if (m.getTooltip()) m.setTooltipContent(tip); else m.bindTooltip(tip, { direction: "top", offset: [0, -10] });
  }
  refreshMarkerClasses();
  const cur = cows.find((c) => c.collar_id === selected);
  // only redraw her path on a new reading
  renderHealth();
  if (cur && cur.ts !== selectedTs && Date.now() - lastPath > 5000) { selectedTs = cur.ts; lastPath = Date.now(); loadPath(true); }
}

function refreshMarkerClasses() { // only touch the DOM when a marker's look actually changes
  for (const c of cows) {
    const m = markers[c.collar_id], cls = cowClass(c);
    if (m && m._cls !== cls) { m.setIcon(cowIcon(c)); m._cls = cls; }
  }
}

const ageColor = (a) => `hsl(${42 - 30 * a}, 100%, ${72 - 22 * a}%)`; // 0 = oldest (pale yellow) .. 1 = now (red)
const RANK = { act: 0, watch: 1, ok: 2 };
function renderList() { // update rows in place: no rebuild, so clicks never land on a vanishing element
  const ul = $("#cows");
  // animals that need something first: act, then watch, then the rest by name
  const sorted = cows.slice().sort((a, b) => RANK[a.status || "ok"] - RANK[b.status || "ok"] || label(a).localeCompare(label(b)));
  sorted.forEach((c, i) => {
    let li = ul.querySelector(`li[data-id="${CSS.escape(c.collar_id)}"]`);
    if (!li) { li = document.createElement("li"); li.dataset.id = c.collar_id; }
    if (ul.children[i] !== li) ul.insertBefore(li, ul.children[i] || null); // moves only when the order changed
    const st = c.status || "ok", top = (c.alerts || [])[0];
    li.className = [isStale(c) && "stale", c.fix === 0 && "nofix", c.outside && "outside", c.missing && "missing",
      c.collar_id === selected && "sel", `s-${st}`].filter(Boolean).join(" ");
    const html = `<div class="name">${esc(label(c))}</div><div class="word">${st === "act" ? "Act now" : st === "watch" ? "Watch" : "OK"}</div>
      ${top ? `<div class="todo ${st}">${esc(top.title)}${c.alerts.length > 1 ? ` (+${c.alerts.length - 1} more)` : ""}</div>` : ""}
      <div class="meta">${ago(c.ts)} · ${c.temp_c ?? "–"} °C · ${km(c.dist_24h_m)} today · ${c.batt_mv ? (c.batt_mv / 1000).toFixed(2) + " V" : "–"}</div>`;
    if (li._html !== html) { li.innerHTML = html; li._html = html; }
  });
}

// ---------------- alerts inbox: every alert gets a verdict (the labels for retuning) ----------------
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

function renderStatus() { // the first thing in her panel: is she OK, and what to do
  const c = cows.find((x) => x.collar_id === selected);
  if (!c) return;
  const st = c.status || "ok", el = $("#d-status");
  el.className = st;
  const html = `<b>${st === "ok" ? "She's fine. Nothing to do." : st === "act" ? "Go and see her now" : "Keep an eye on her today"}</b>`
    + (c.alerts || []).map((a) => `<p><b>${esc(a.title)}</b>: ${esc(a.reason)}. ${esc(a.action)}${a.verdict ? ` <i>(marked ${a.verdict})</i>` : ""}</p>`).join("");
  if (el._html !== html) { el.innerHTML = html; el._html = html; }
}

let tlDaily = [], tlLog = [];
// small-multiple line chart: one row per measure on a shared time axis, hover = crosshair + values
// rows: [{label, unit, dp, pts: [[ts, v], ...]}]; marks: [{ts, kind: "alert"|"log", color, title}]
function chart(el, { rows, t0, t1, marks = [], tick }) {
  const W = el.clientWidth || 320, RH = 58, PAD = 8, EV = marks.length ? 20 : 0, H = rows.length * RH + EV + 18;
  const x = (t) => PAD + (t - t0) / (t1 - t0) * (W - PAD - 40); // right 40 px: the scale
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
  if (el._s === s) return; // same picture: keep it (and the hover) instead of redrawing every second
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

function renderTimeline() { // her last 30 days: one row per measure, alerts and log entries underneath
  const now = Math.floor(Date.now() / 60000) * 60, t0 = now - 30 * 86400; // whole minutes: redraw only when it changes
  const dayT = (d) => new Date(d.day + "T12:00").getTime() / 1000;
  const row = (label, key, unit, dp) => ({ label, unit, dp,
    // today is unfinished (its hours are still adding up), so the lines end at yesterday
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

async function renderTemp() { // collar temperature, last 24 h
  const id = selected, now = Date.now() / 1000;
  const pts = (await get(`api/cows/${encodeURIComponent(id)}/track?hours=24`)).filter((r) => r.temp_c != null);
  if (id !== selected) return;
  // average into 10-min buckets so 1 s live readings don't turn into noise
  const b = {};
  for (const r of pts) (b[Math.floor(r.ts / 600)] = b[Math.floor(r.ts / 600)] || []).push(r.temp_c);
  const series = Object.entries(b).map(([k, v]) => [k * 600 + 300, v.reduce((a, c) => a + c, 0) / v.length]);
  const tick = [];
  for (let h = 24; h >= 0; h -= 6) tick.push([now - h * 3600, h ? new Date((now - h * 3600) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "now"]);
  chart($("#temp-chart"), { t0: now - 86400, t1: now, tick, rows: [{ label: "Collar temperature", unit: "°C", dp: 1, pts: series }] });
}

// ---------------- health card (bottom-right of the map): herd overview, or the selected cow vs her usual ----------------
const DAILY_OF = { rest: (d) => d.rest_h, graze: (d) => d.graze_h, walk: (d) => d.walk_h, sleep_area: (d) => d.sleep_h,
  dist_km: (d) => d.dist_m / 1000, temp: (d) => d.temp_avg, milk: (d) => d.milk_kg };
let daily = []; // selected cow's last 14 days, oldest first (sparklines + table)
const fmtM = (v, unit) => v == null ? "–" : `${unit === "°C" && v > 0 ? "+" : ""}${v.toFixed(1)} ${unit}`;
function spark(vals) { // tiny trend of the last 14 days; null = no data that day
  const pts = vals.map((v, i) => [i, v]).filter((p) => p[1] != null);
  if (pts.length < 2) return "";
  const lo = Math.min(...pts.map((p) => p[1])), hi = Math.max(...pts.map((p) => p[1])), n = Math.max(vals.length - 1, 1);
  const xy = pts.map(([i, v]) => [(i / n * 60).toFixed(1), (14 - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * 12).toFixed(1)]);
  return `<svg class="spark" viewBox="0 0 60 16"><polyline points="${xy.map((p) => p.join(",")).join(" ")}"/>
    <circle cx="${xy.at(-1)[0]}" cy="${xy.at(-1)[1]}" r="1.8"/></svg>`;
}
const rowClass = (m) => m.flag ? "bad" : m.z != null && Math.abs(m.z) > 2 ? "watch" : "";
const status = (c) => c.unusual ? ["bad", "Unusual"] : c.health && c.health.reasons ? ["ok", "Normal"] : ["learn", "Learning"];

function renderHealth() {
  const el = document.querySelector(".health");
  if (!el) return;
  const c = selected && cows.find((x) => x.collar_id === selected);
  const min = '<button class="h-min" title="Collapse / expand">–</button>';
  el.hidden = !!c; // her numbers live in her panel
  let html;
  if (c) {
    const [cls, txt] = status(c);
    html = `<p class="muted">Health check: <b>${txt}</b></p>
      <table><tr><th></th><th>Last 24 h</th><th>Usual</th><th>14 days</th></tr>
      ${Object.entries(c.health.metrics).map(([k, m]) => `<tr class="${rowClass(m)}"
        title="${m.z == null ? "not enough data yet" : `${m.z > 0 ? "+" : ""}${m.z} spreads from her usual`}">
        <td>${esc(m.label)}</td><td>${fmtM(m.today, m.unit)}</td>
        <td>${fmtM(m.usual, m.unit)}${m.base === "herd" ? "*" : ""}</td><td>${DAILY_OF[k] ? spark(daily.map(DAILY_OF[k])) : ""}</td></tr>`).join("")}
      </table>
      ${c.unusual ? `<p class="h-why">${esc(c.unusual_reason)}</p>` : ""}
      <p class="muted">Usual = her last 3 weeks (* = herd's, until she has 7 days). Red = unusual, amber = drifting.</p>`;
  } else {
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
  const target = c ? $("#d-metrics") : el;
  if (target._html !== html) { target.innerHTML = html; target._html = html; }
}

// ---------------- health log (manual: milk, vet visits, treatments, heat...) ----------------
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
  const h = (v) => v == null ? "–" : `${v} h`;
  // days across (oldest left, today right), one measure per row: a flat strip under the map
  const R = [["Distance", (d) => km(d.dist_m)], ["Down", (d) => dur(d.down_min * 60)], ["Bouts", (d) => d.down_bouts],
    ["Resting", (d) => h(d.rest_h)], ["Grazing", (d) => h(d.graze_h)], ["Walking", (d) => h(d.walk_h)],
    ["Sleep area", (d) => h(d.sleep_h)], ["Temp °C", (d) => d.temp_avg ?? "–"],
    ["Milk", (d) => d.milk_kg == null ? "–" : `${d.milk_kg} kg`]];
  const today = new Date().toISOString().slice(0, 10);
  // measures across, one row per day (newest first): a wide, flat table
  $("#daily").innerHTML = `<thead><tr><th>Day by day</th>${R.map(([l]) => `<th>${l}</th>`).join("")}</tr></thead>
    <tbody>${rows.slice().reverse().map((d) => `<tr${d.day === today ? ' class="today"' : ""}><th>${d.day === today ? "Today" :
      new Date(d.day + "T12:00").toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}</th>${R.map(([, f]) => `<td>${f(d) ?? "–"}</td>`).join("")}</tr>`).join("")}</tbody>`;
  document.body.style.setProperty("--daily-h", $("#daily-bar").offsetHeight + "px"); // lift zoom/attribution above it
}

async function select(id) {
  if (selected === id) return;
  selected = id;
  setLive(id); refresh();
  selectedTs = (cows.find((c) => c.collar_id === id) || {}).ts;
  const cow = cows.find((c) => c.collar_id === id) || { collar_id: id };
  $("#detail").hidden = false; $("#daily-bar").hidden = false;
  $("#d-title").textContent = label(cow);
  for (const k of ["name", "breed", "birth_date", "notes"]) $("#profile").elements[k].value = cow[k] || "";
  $("#d-age").textContent = age(cow.birth_date) ? `${age(cow.birth_date)} old` : "";
  daily = []; tlDaily = []; tlLog = [];
  renderStatus();
  document.body.classList.add("detail-open");
  $("#t-heat-sel").checked = true; // per-cow heatmap: where has SHE been
  renderList();
  refreshMarkerClasses();
  renderHealth();
  loadPath();
  renderTemp();
  loadHeat();
  loadLog();
  loadDaily();
}

// ---------------- path: one smooth, continuous line + numbered stops + time scrubber ----------------
const STAY_COLOR = (s) => (!s.down ? "#e9e9e9" : s.down.p_rest >= 0.5 ? "#2f6bff" : "#ffa31a");
const stayWhat = (s) => !s.down ? "Standing / grazing in place"
  : `Cow down · resting ${pct(s.down.p_rest)} · eating ${pct(s.down.p_eating)}`;
const bearing = (a, b) => Math.atan2((b[1] - a[1]) * Math.cos(a[0] * Math.PI / 180), b[0] - a[0]) * 180 / Math.PI;
const ARROW = (deg, color) => `<svg width="14" height="14" viewBox="-7 -7 14 14" style="transform:rotate(${deg}deg)">
  <path d="M0 -6 5 5 0 2 -5 5z" fill="${color}" stroke="#000" stroke-width=".8"/></svg>`;
let P = null; // { path, segs, t0, t1, stopNo: Map(segIndex -> n) }
const ll = (p) => [p[0], p[1]]; // path vertices are [lat, lon, ts, gap]; Leaflet wants [lat, lon]
let pathRenderer, ghost, hoverTip, highlight;

// centripetal Catmull-Rom through the vertices -> soft, animal-like curves that still pass through every fix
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

function positionAt(t) { // interpolate along the path (by time)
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
  // keep the scrubber where the user left it (unless it was at "now", then follow now)
  const prev = keepScrub && P ? Number($("#scrub").value) : null;
  const wasAtEnd = !P || prev >= P.t1 - 30;
  if (!id) return;
  const hours = Number($("#path-hours").value);
  const tl = await get(`api/cows/${encodeURIComponent(id)}/timeline?hours=${hours}`);
  if (id !== selected) return;
  pathLayer.clearLayers();
  pathRenderer = pathRenderer || L.canvas({ pane: "path", tolerance: 8, padding: 1 });
  const now = Date.now() / 1000;
  P = { path: tl.path, segs: tl.segments, t0: now - hours * 3600, t1: now, stopNo: new Map() };
  $("#scrub").min = P.t0; $("#scrub").max = P.t1; $("#scrub").value = P.t1;
  if (P.path.length) drawPath();
  renderItinerary(hours);
  if (prev !== null && !wasAtEnd) scrubTo(prev); else scrubTo(P.t1, false);
}

function drawPath() {
  const { path, segs, t0, t1 } = P;
  const age = (ts) => Math.max(0, Math.min(1, (ts - t0) / (t1 - t0)));
  // split into continuous runs at data gaps; draw each run as a smooth spline, coloured by time
  let run = [path[0]];
  const runs = [];
  for (let i = 1; i < path.length; i++) {
    if (path[i][3]) { runs.push(run); run = []; // gap: dashed straight "no data" connector
      L.polyline([ll(path[i - 1]), ll(path[i])], { renderer: pathRenderer, color: "#bbb", weight: 2, dashArray: "4 6", interactive: false }).addTo(pathLayer);
    }
    if (!run.length || run[run.length - 1][0] !== path[i][0] || run[run.length - 1][1] !== path[i][1]) run.push(path[i]);
    else run[run.length - 1] = path[i]; // same spot (a stay): keep the later time
  }
  runs.push(run);
  // the dark edge first, as one continuous line per run (no overlap seams), then the coloured legs on top
  const legs = [];
  for (const r of runs) {
    if (r.length < 2) continue;
    const all = [];
    for (let i = 0; i < r.length - 1; i++) { // one curved piece per leg so the colour follows time
      const piece = spline(r.slice(Math.max(0, i - 1), i + 3).map(ll), 8);
      const off = i === 0 ? 0 : 8; // spline(pts) starts at pts[0]; skip the lead-in leg
      const leg = piece.slice(off, off + 9);
      all.push(...(i ? leg.slice(1) : leg));
      legs.push([leg, age(r[i + 1][2])]);
    }
    L.polyline(all, { renderer: pathRenderer, color: "#000", weight: 14, opacity: 0.35, interactive: false }).addTo(pathLayer);
  }
  for (const [leg, a] of legs)
    L.polyline(leg, { renderer: pathRenderer, color: ageColor(a), weight: 9 + 2 * a, opacity: 1, interactive: false }).addTo(pathLayer);
  // direction arrows every ~60 m of walking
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
  // hour labels along the path
  for (let h = Math.ceil(t0 / 3600) * 3600; h < t1; h += 3600) {
    if (h < path[0][2] || h > path[path.length - 1][2]) continue;
    const pos = positionAt(h);
    if (segs.some((s) => s.type === "stay" && map.distance([s.lat, s.lon], ll(pos)) < 25)) continue; // the stop says it
    L.marker([pos[0], pos[1]], { pane: "pathTop", interactive: false,
      icon: L.divIcon({ className: "tick", html: `<span>${hm(h)}</span>`, iconSize: [0, 0] }) }).addTo(pathLayer);
  }
  // start flag + numbered stops
  L.marker([path[0][0], path[0][1]], { pane: "pathTop", interactive: false,
    icon: L.divIcon({ className: "start-flag", html: `<span>start ${hm(path[0][2])}</span>`, iconSize: [10, 10] }) }).addTo(pathLayer);
  let n = 0;
  segs.forEach((s, k) => {
    if (s.type !== "stay") return;
    P.stopNo.set(k, ++n);
    const size = Math.round(18 + Math.min(16, Math.sqrt(s.duration_s / 60) * 2)); // bigger = longer stop
    s.marker = L.marker([s.lat, s.lon], { pane: "pathTop",
      icon: L.divIcon({ className: "stop", iconSize: [size, size],
        html: `<span style="background:${STAY_COLOR(s)};opacity:${(0.6 + 0.4 * age(s.end)).toFixed(2)}">${n}</span>` }) })
      .bindTooltip(`<b>#${n}</b> ${hm(s.start)}–${hm(s.end)} (${dur(s.duration_s)})<br>${stayWhat(s)}` +
        (s.down ? `<br><small>confidence ${pct(s.down.confidence)} · down from GNSS, rest/eat from ${s.down.source || "bout length"}</small>` : ""), { direction: "top" })
      .on("click", () => scrubTo(s.start))
      .addTo(pathLayer);
  });
  // hover anywhere on the line: what time was she here?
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

function renderItinerary(hours) {
  const { segs } = P;
  const stays = segs.filter((s) => s.type === "stay"), moves = segs.filter((s) => s.type === "move");
  const down = stays.filter((s) => s.down), rest = down.filter((s) => s.down.p_rest >= 0.5);
  $("#path-sum").innerHTML = segs.length ? `
    <span><b>${km(moves.reduce((a, s) => a + s.dist_m, 0))}</b> walked</span>
    <span><b>${stays.length}</b> stops</span>
    <span><b>${dur(down.reduce((a, s) => a + s.duration_s, 0))}</b> down</span>
    <span><b>${rest.length}</b> rest · <b>${down.length - rest.length}</b> eating</span>` : "No positions in the last " + hours + " h.";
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

// time scrubber: where was she at time t? (+ highlights what she was doing in the itinerary)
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

// ---------------- heatmap (where cows / the selected cow actually spend time) ----------------
async function loadHeat() {
  if (!$("#t-heat").checked) return heatLayer.setLatLngs([]);
  // one cow: same time window as her path, so heat and path always describe the same hours
  const own = $("#t-heat-sel").checked && selected;
  $("#t-heat-hours").disabled = !!own;
  $("#t-heat-hours").title = own ? "Following the cow's path window (set it in her panel)" : "Heatmap period";
  const hours = own ? $("#path-hours").value : $("#t-heat-hours").value;
  let u = `api/heatmap?hours=${hours}&cell=10`;
  if (own) u += `&collar_id=${encodeURIComponent(selected)}`;
  const cells = await get(u);
  // one cow over a few hours is far sparser than the herd; wider spots so they show around the stop markers
  heatLayer.setOptions(own ? { max: 0.9, radius: 24, blur: 20 } : { max: 3, radius: 14, blur: 16 });
  heatLayer.setLatLngs(cells);
}

// ---------------- boundaries: perimeters, rivers, house (editable) ----------------
let features = [], editing = false, drawing = null;

async function loadFeatures() {
  features = await get("api/features");
  drawFeatures();
}

const metresToPx = (m) => { // at the current zoom and map latitude
  const mpp = 40075016.686 * Math.cos(map.getCenter().lat * Math.PI / 180) / 2 ** (map.getZoom() + 8);
  return Math.max(2, m / mpp);
};

function shapeFor(f) { // shapes only take the mouse in edit mode, so they never steal clicks from cows
  const style = { ...(KIND_STYLE[f.kind] || KIND_STYLE.default), interactive: editing };
  const g = L.layerGroup();
  const tip = (l) => (editing ? l.bindTooltip(`${esc(f.name || f.kind)} (${esc(f.kind)})`, { sticky: true }) : l);
  if (f.geom === "point") {
    if (f.props.range_m && $("#t-signal").checked) {
      L.circle(f.coords[0], { ...style, radius: f.props.range_m, interactive: false }).addTo(g);
    }
    if (f.kind === "sleep") { // the sleeping area itself (not a signal thing, always shown)
      L.circle(f.coords[0], { ...style, radius: f.props.radius_m || 40, interactive: false }).addTo(g);
    }
    L.marker(f.coords[0], { interactive: editing,
      icon: L.divIcon({ className: "house", html: POINT_ICON[f.kind] || HOUSE_SVG, iconSize: [26, 26] }) })
      .bindTooltip(f.kind === "tower" ? `${esc(f.name || "Signal tower")} · relays to the house · range ~${f.props.range_m || "?"} m<br><small>future idea, not built yet</small>`
        : f.kind === "sleep" ? `${esc(f.name || "Sleeping point")} · cows sleep here ${esc(f.props.from || "21:00")}–${esc(f.props.to || "06:00")}`
        : `${esc(f.name || f.kind)}${f.props.range_m ? ` · range ~${f.props.range_m} m` : ""}`)
      .addTo(g);
  } else if (f.geom === "line") {
    if (f.props.width_m) { // river boundaries: a wide band in real metres under the centre line
      Object.assign(L.polyline(f.coords, { color: style.color, opacity: 0.25, weight: metresToPx(f.props.width_m),
        lineCap: "round", lineJoin: "round", interactive: false }), { _m: f.props.width_m }).addTo(g);
    }
    tip(L.polyline(f.coords, style)).addTo(g);
  } else {
    if (f.props.margin_m) { // GNSS error margin: a band of margin_m on both sides of the fence line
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
  drawLinks();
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
  // midpoints: click or drag to insert a node between neighbours
  const segs = f.geom === "polygon" ? n : n - 1;
  for (let i = 0; i < segs; i++) {
    const a = f.coords[i], b = f.coords[(i + 1) % n];
    handle([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], "mid", 9)
      .on("click", (e) => { f.coords.splice(i + 1, 0, [e.latlng.lat, e.latlng.lng]); saveFeature(f); })
      .on("dragend", (e) => { const ll = e.target.getLatLng(); f.coords.splice(i + 1, 0, [ll.lat, ll.lng]); saveFeature(f); })
      .addTo(editLayer);
  }
  // lines: "+" handles past both ends to extend the line (rivers keep going)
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

function drawLinks() { // dashed line tower -> what it relays to; red dashed + warning when a tower reaches nothing
  if (!$("#t-signal").checked) return;
  const { linked, links, towers } = linkedTowers();
  for (const [a, b] of links) {
    L.polyline([a.coords[0], b.coords[0]], { color: "#e2ccff", weight: 3, dashArray: "3 7", interactive: false }).addTo(featLayer);
  }
  const houses = features.filter((f) => f.kind === "house" && f.geom === "point");
  for (const t of towers.filter((t) => !linked.has(t.id))) {
    const near = houses.concat(towers.filter((o) => o !== t))
      .sort((x, y) => map.distance(x.coords[0], t.coords[0]) - map.distance(y.coords[0], t.coords[0]))[0];
    if (near) {
      L.polyline([near.coords[0], t.coords[0]], { color: "#ff3b3b", weight: 2, dashArray: "2 6", interactive: false })
        .bindTooltip(`not linked: ${Math.round(map.distance(near.coords[0], t.coords[0]))} m, out of range`, { permanent: true, className: "warn-tip" })
        .addTo(featLayer);
    }
  }
}

function liveRedraw() { // while dragging: redraw shapes only, keep the handles
  featLayer.clearLayers();
  drawLinks();
  for (const g of features) shapeFor(g).addTo(featLayer);
}

async function saveFeature(f) {
  try {
    if (f.id) await send("PUT", `api/features/${f.id}`, f);
    else f.id = (await send("POST", "api/features", f)).id;
  } catch (err) { alert(`Could not save: ${err.message}`); }
  await loadFeatures();
  refresh(); // perimeters changed -> "outside" flags may change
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

// drawing a new shape: click to add nodes, Finish (or double-click) to save, Esc to cancel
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

// ---------------- toolbar / events ----------------
function bindToolbar() {
  $("#t-cows").onchange = (e) => (e.target.checked ? cowLayer.addTo(map) : cowLayer.remove());
  $("#tb-toggle").onclick = () => { // the toolbar sits folded behind one button until needed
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
    if (last && map.distance(last, e.latlng) < 1) return; // double-click sends two clicks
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
      const verdict = a && a.verdict === b.dataset.v ? null : b.dataset.v; // click again to undo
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
  $("#path-hours").onchange = () => { loadPath(); loadHeat(); };
  $("#close").onclick = () => {
    $("#detail").hidden = true; $("#daily-bar").hidden = true; selected = null; setLive(null);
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
    // a past date is logged at noon that day; today = now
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
