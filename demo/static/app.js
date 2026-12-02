"use strict";

// ---- Map -------------------------------------------------------------------

const map = L.map("map", { zoomControl: true }).setView([37.2, -119.5], 6);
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

function drawArea(geometry) {
  if (area) area.remove();
  area = L.geoJSON(geometry, {
    style: { color: "#0f766e", weight: 2, fillColor: "#0f766e", fillOpacity: 0.12 },
    interactive: false,
  }).addTo(map);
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
$("refund").addEventListener("input", recalc);
