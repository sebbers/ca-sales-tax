"use strict";

// ---- Map -------------------------------------------------------------------

const map = L.map("map", { zoomControl: true }).setView([37.2, -119.5], 6);
// A phone-sized map is too small to show the whole state at zoom 6.
if (window.matchMedia("(max-width: 760px)").matches) map.fitBounds([[32.5, -124.4], [42.0, -114.1]]);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);

let marker = null;
let area = null;

function placeMarker(lat, lng) {
  if (marker) marker.setLatLng([lat, lng]);
  else marker = L.marker([lat, lng], { keyboard: false }).addTo(map);
}

// The looked-up jurisdiction is drawn in its own pane, above the heatmap.
map.createPane("highlight").style.zIndex = 450;

function areaStyle() {
  // Over the heatmap a fill would hide the rate colors, so only the outline is drawn.
  return heatOn()
    ? { color: "#111827", weight: 3, fill: false }
    : { color: "#0f766e", weight: 2, fillColor: "#0f766e", fillOpacity: 0.12 };
}

function drawArea(geometry) {
  if (area) area.remove();
  area = L.geoJSON(geometry, { style: areaStyle, interactive: false, pane: "highlight" }).addTo(map);
  return area;
}

function clearArea() {
  if (area) { area.remove(); area = null; }
}

map.on("click", (e) => lookupPoint(e.latlng.lat, e.latlng.lng));

// ---- API -------------------------------------------------------------------

let seq = 0; // ignore responses to requests that a newer one has replaced

async function api(path, params) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") qs.set(k, v);
  const resp = await fetch(`${path}?${qs}`, { headers: { Accept: "application/json" } });
  let body = null;
  try { body = await resp.json(); } catch { /* not JSON */ }
  if (!resp.ok) {
    const detail = (body && (body.detail || body)) || {};
    const err = new Error(detail.message || `Request failed (HTTP ${resp.status})`);
    err.code = detail.error || "http_" + resp.status;
    err.detail = detail;
    throw err;
  }
  return body;
}

// ---- Rendering helpers (textContent only: nothing from the network becomes HTML) ----

const $ = (id) => document.getElementById(id);
const resultEl = $("result");
const calcEl = $("calc");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function pct(rate) {
  // Shift the decimal point two places as text, so "0.1025" -> "10.25%" with no float noise.
  const [whole, frac = ""] = String(rate).split(".");
  const f = frac.padEnd(2, "0");
  const intPart = (whole + f.slice(0, 2)).replace(/^0+(?=\d)/, "");
  const decPart = f.slice(2).replace(/0+$/, "");
  return intPart + (decPart ? "." + decPart : "") + "%";
}

function titleCase(s) {
  return String(s || "").toLowerCase().replace(/\b([a-z])/g, (m) => m.toUpperCase());
}

const FLAG_TEXT = {
  postal_city_differs: ["note", "Mailing city isn't the tax jurisdiction.", " A lookup by city name would use the wrong rate here."],
  zip_mismatch: ["warn", "ZIP code mismatch.", " The matched address has a different ZIP code from the one entered."],
  low_confidence: ["warn", "Low-confidence match.", " The geocoder wasn't sure, or found several matches."],
  jurisdiction_disagreement: ["bad", "Sources disagree.", " The Census geocoder and the state's rate service place this address in different jurisdictions."],
  approximate: ["warn", "Approximate.", " The rate service was down, so this comes from the published city/county table, which leaves out partial-area districts."],
};

const ERROR_TEXT = {
  address_not_found: "Address not found",
  invalid_address: "Can't look this up",
  not_in_california: "Outside California",
  service_unavailable: "Service unavailable",
  rate_limited: "Slow down",
  no_rate: "No rate here",
};

function showLoading(text) {
  resultEl.hidden = false;
  resultEl.replaceChildren(el("p", { class: "spinner" }, text));
}

function showError(err) {
  resultEl.hidden = false;
  calcEl.hidden = true;
  const FRIENDLY = {
    address_not_found: "Neither geocoder could place this address with confidence, so no rate is given. Check the street, city and ZIP code.",
  };
  const message = FRIENDLY[err.code] || err.message.charAt(0).toUpperCase() + err.message.slice(1);
  const items = [el("span", { class: "badge bad" }, ERROR_TEXT[err.code] || "Error"), el("p", {}, message)];
  const guess = err.detail && err.detail.cdtfa_guess;
  if (guess && guess.matched_address) {
    items.push(
      el("ul", { class: "checks" },
        el("li", { class: "bad" },
          el("b", {}, "Not trusted: "),
          `the state's own geocoder matched this to “${guess.matched_address}”. Its ZIP code doesn't match the one you entered.`)),
    );
  }
  resultEl.replaceChildren(...items);
}

let currentRate = null;

function showResult(r, { boundary = null, boundaryError = null, fromClick = false } = {}) {
  resultEl.hidden = false;
  const items = [];

  let badge;
  if (r.verified) badge = el("span", { class: "badge good" }, "Verified");
  else if (r.candidates.length > 1) badge = el("span", { class: "badge warn" }, "On a boundary");
  else badge = el("span", { class: "badge warn" }, "Check flags");
  items.push(badge);

  if (r.candidates.length === 1) {
    const c = r.candidates[0];
    items.push(el("div", { class: "rate" }, pct(c.rate)));
    items.push(el("div", { class: "where" }, c.city ? titleCase(c.city) : `Unincorporated ${titleCase(c.county)} County`));
    items.push(el("div", { class: "sub" }, `${titleCase(c.county)} County`, c.tax_area_code ? ` · tax area ${c.tax_area_code}` : ""));
  } else {
    items.push(el("div", { class: "rate" }, `up to ${pct(r.max_rate)}`));
    items.push(el("div", { class: "where" }, `${r.candidates.length} jurisdictions meet here`));
    items.push(el("ul", { class: "candidates" },
      ...r.candidates.map((c) => el("li", {}, `${pct(c.rate)} · ${titleCase(c.jurisdiction)}`, c.tax_area_code ? ` (${c.tax_area_code})` : ""))));
  }

  const checks = [];
  if (r.matched_address) checks.push(el("li", { class: "ok" }, el("b", {}, "Matched: "), r.matched_address));
  else if (fromClick && r.latitude != null) {
    checks.push(el("li", { class: "note" }, el("b", {}, "Map point: "), `${r.latitude.toFixed(5)}, ${r.longitude.toFixed(5)}`));
  }
  if (r.source === "api_point" && !fromClick) {
    checks.push(el("li", { class: "ok" }, el("b", {}, "Independent geocode: "), "the Census geocoder placed the address, and the state's rate service agreed on the jurisdiction."));
  }
  if (r.source === "api_address") {
    checks.push(el("li", { class: "note" }, el("b", {}, "State geocoder used: "), "the Census geocoder had no match, so the state's own match was accepted because its ZIP code matched."));
  }
  for (const f of r.flags) {
    const [kind, head, tail] = FLAG_TEXT[f] || ["warn", f, ""];
    checks.push(el("li", { class: kind }, el("b", {}, head), tail));
  }

  if (boundary) {
    const tacs = r.candidates.map((c) => (c.tax_area_code || "").slice(0, 5)).filter(Boolean);
    const name = boundary.city || `Unincorporated ${boundary.county}`;
    if (tacs.includes(boundary.cdtfa_id)) {
      checks.push(el("li", { class: "ok" }, el("b", {}, "Boundary: "), `${name} (${boundary.cdtfa_id}), the shaded area. It matches the tax area code.`));
    } else if (tacs.length) {
      checks.push(el("li", { class: "warn" }, el("b", {}, "Boundary: "), `the map layer shows ${name} (${boundary.cdtfa_id}), but the rate is for tax area ${tacs.join(" / ")}. Points near a boundary can do this.`));
    }
  } else if (boundaryError) {
    checks.push(el("li", { class: "note" }, el("b", {}, "Boundary: "), boundaryError));
  }

  if (checks.length) items.push(el("ul", { class: "checks" }, ...checks));
  resultEl.replaceChildren(...items);

  currentRate = r.candidates.length === 1 ? r.candidates[0].rate : null;
  calcEl.hidden = currentRate === null;
  if (currentRate !== null) recalc();
}

// ---- Lookups ---------------------------------------------------------------

async function withBoundary(r, mySeq, opts) {
  showResult(r, opts);
  if (r.latitude == null || r.longitude == null) return;
  placeMarker(r.latitude, r.longitude);
  try {
    const b = await api("/api/boundary", { lat: r.latitude, lng: r.longitude });
    if (mySeq !== seq) return;
    const layer = drawArea(b.geometry);
    if (!opts.fromClick) map.fitBounds(layer.getBounds(), { padding: [30, 30], maxZoom: 15 });
    showResult(r, { ...opts, boundary: b });
  } catch (err) {
    if (mySeq !== seq) return;
    clearArea();
    if (!opts.fromClick) map.setView([r.latitude, r.longitude], 15);
    showResult(r, { ...opts, boundaryError: err.message });
  }
}

async function lookupAddress(street, city, zip) {
  const mySeq = ++seq;
  const button = $("submit");
  button.disabled = true;
  showLoading("Geocoding and checking…");
  try {
    const r = await api("/api/lookup", { street, city, zip });
    if (mySeq !== seq) return;
    await withBoundary(r, mySeq, { fromClick: false });
  } catch (err) {
    if (mySeq !== seq) return;
    clearArea();
    showError(err);
  } finally {
    if (mySeq === seq) button.disabled = false;
  }
}

async function lookupPoint(lat, lng) {
  const mySeq = ++seq;
  $("submit").disabled = false;
  placeMarker(lat, lng);
  showLoading("Finding the rate at this point…");
  try {
    const r = await api("/api/point", { lat: lat.toFixed(6), lng: lng.toFixed(6) });
    if (mySeq !== seq) return;
    await withBoundary(r, mySeq, { fromClick: true });
  } catch (err) {
    if (mySeq !== seq) return;
    clearArea();
    showError(err);
  }
}

$("lookup-form").addEventListener("submit", (e) => {
  e.preventDefault();
  lookupAddress($("street").value.trim(), $("city").value.trim(), $("zip").value.trim());
});

for (const chip of document.querySelectorAll(".chip")) {
  chip.addEventListener("click", () => {
    $("street").value = chip.dataset.street;
    $("city").value = chip.dataset.city;
    $("zip").value = chip.dataset.zip;
    lookupAddress(chip.dataset.street, chip.dataset.city, chip.dataset.zip);
  });
}

// ---- Calculator --------------------------------------------------------------

let calcTimer = null;
let calcSeq = 0;

function recalc() {
  clearTimeout(calcTimer);
  calcTimer = setTimeout(async () => {
    if (currentRate === null) return;
    const mine = ++calcSeq;
    const out = $("calc-out");
    const amount = $("amount").value.trim();
    const refund = $("refund").value.trim();
    if (!amount) { out.replaceChildren(); return; }
    try {
      const c = await api("/api/calc", { rate: currentRate, amount, refund });
      if (mine !== calcSeq) return;
      const rows = [["Tax", c.tax], ["Total", c.total]];
      if (c.refund_tax !== undefined) rows.push([`Tax to refund on ${refund}`, c.refund_tax]);
      out.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
    } catch (err) {
      if (mine !== calcSeq) return;
      out.replaceChildren(el("dt", {}, "Error"), el("dd", {}, err.message));
    }
  }, 200);
}

$("amount").addEventListener("input", recalc);

// ---- Heatmap ---------------------------------------------------------------
// A precomputed file (scripts/build_heatmap.py) of every jurisdiction polygon with its total
// rate from CDTFA's published table. Loaded the first time the heatmap is switched on.

// Viridis, light to dark: sequential and readable with the common kinds of color blindness.
const HEAT_COLORS = ["#fde725", "#b5de2b", "#6ece58", "#35b779", "#1f9e89", "#26828e", "#31688e", "#3e4989", "#482878", "#440154"];
const NO_DATA = "#9ca3af";
const heatRenderer = L.canvas({ padding: 0.5 });
let heat = null;        // the L.geoJSON layer, once loaded
let heatMeta = null;
let heatLoading = null;

const heatToggle = L.control({ position: "topright" });
heatToggle.onAdd = () => {
  const box = L.DomUtil.create("div", "map-card heat-toggle");
  box.innerHTML = '<label class="switch"><input type="checkbox" id="heat-on"> <span>Shade by tax rate</span></label>';
  L.DomEvent.disableClickPropagation(box);
  return box;
};
heatToggle.addTo(map);

const heatCheckbox = $("heat-on");
function heatOn() { return heatCheckbox.checked; }

function binIndex(rate) {
  const r = Number(rate);
  const edges = heatMeta.bins.map(Number);
  for (let i = edges.length - 2; i >= 0; i--) if (r >= edges[i] - 1e-9) return Math.min(i, HEAT_COLORS.length - 1);
  return 0;
}

function heatOpacity() {
  // Strong at state scale; lighter up close so streets stay readable.
  const z = map.getZoom();
  return z <= 9 ? 0.78 : z >= 13 ? 0.4 : 0.78 - (z - 9) * 0.095;
}

function heatStyle(feature) {
  const rate = feature.properties.rate;
  return {
    fillColor: rate === null ? NO_DATA : HEAT_COLORS[binIndex(rate)],
    fillOpacity: heatOpacity(),
    color: "#ffffff",
    weight: 0.6,
    opacity: 0.7,
  };
}

function heatTooltip(layer) {
  const p = layer.feature.properties;
  return el("div", { class: "heat-tip" },
    el("b", {}, p.name),
    el("span", {}, p.kind === "city" ? `${p.county} County` : "County rate"),
    el("span", { class: "heat-tip-rate" }, p.rate === null ? "No data" : pct(p.rate)));
}

const legend = L.control({ position: "bottomright" });
legend.onAdd = () => {
  const box = L.DomUtil.create("div", "map-card legend");
  L.DomEvent.disableClickPropagation(box);
  L.DomEvent.disableScrollPropagation(box);
  return box;
};

function fmtPct(x) { return (Number(x) * 100).toFixed(2); }

function fmtDate(iso) {
  const d = new Date(iso + "T12:00:00");
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

function renderLegend() {
  const box = legend.getContainer();
  const edges = heatMeta.bins;
  const rows = [];
  for (let i = 0; i < edges.length - 1; i++) {
    const lo = fmtPct(edges[i]);
    const last = i === edges.length - 2;
    const hi = last ? fmtPct(heatMeta.max_rate) : fmtPct(Number(edges[i + 1]) - 0.0001);
    const label = lo === hi ? `${lo}%` : `${lo} – ${hi}%`;
    rows.push(el("li", {}, el("i", { class: "swatch", style: `background:${HEAT_COLORS[i]}` }), label));
  }
  if (heatMeta.unjoined) rows.push(el("li", {}, el("i", { class: "swatch", style: `background:${NO_DATA}` }), "No data"));
  const details = el("details", {},
    el("summary", {}, "Total sales tax rate"),
    el("ul", { class: "legend-rows" }, ...rows),
    el("p", { class: "legend-note" }, `Rates as of ${fmtDate(heatMeta.rates_as_of)}. City and county rates from CDTFA; special districts covering only part of a city aren't shown.`));
  details.open = !window.matchMedia("(max-width: 760px)").matches;
  box.replaceChildren(details);
}

async function loadHeat() {
  const resp = await fetch("/static/heatmap.geojson");
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const data = await resp.json();
  heatMeta = data.metadata;
  heat = L.geoJSON(data, {
    renderer: heatRenderer,
    style: heatStyle,
    onEachFeature: (feature, layer) => {
      layer.bindTooltip(heatTooltip, { sticky: true, direction: "top", offset: [0, -8], className: "heat-tooltip" });
      // A tap has no hover, so show the tooltip where the map was tapped too.
      layer.on("click", (e) => layer.openTooltip(e.latlng));
    },
  });
}

async function setHeat(on) {
  heatCheckbox.checked = on;
  if (on) {
    if (!heat) {
      heatLoading = heatLoading || loadHeat();
      try { await heatLoading; } catch (err) {
        heatLoading = null;
        heatCheckbox.checked = false;
        heatCheckbox.parentElement.title = `Couldn't load the heatmap (${err.message})`;
        return;
      }
      if (!heatCheckbox.checked) return; // switched off while loading
    }
    heat.addTo(map);
    legend.addTo(map);
    renderLegend();
  } else {
    if (heat) heat.remove();
    legend.remove();
  }
  if (area) area.setStyle(areaStyle);
}

heatCheckbox.addEventListener("change", () => setHeat(heatCheckbox.checked));
map.on("zoomend", () => { if (heat && heatOn()) heat.setStyle(heatStyle); });

setHeat(true);
$("refund").addEventListener("input", recalc);
