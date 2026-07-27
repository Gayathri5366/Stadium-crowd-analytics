// Fetch paths are deliberately relative (no leading "/") so they resolve
// correctly both at the domain root (cloud_stub) and behind an API
// Gateway stage prefix like /Prod/ (real AWS deployment).

const POLL_INTERVAL_MS = 4000;
let thresholds = null;
let allStadiums = [];
let searchQuery = "";
let sortKey = "occupancy";
let sortDir = "desc";

async function fetchJSON(path) {
  const resp = await fetch(path);
  if (!resp.ok) throw new Error(`${path} -> HTTP ${resp.status}`);
  return resp.json();
}

function fmtTime(ts) {
  if (!ts) return "\u2014";
  const ms = typeof ts === "number" && ts < 2e10 ? ts * 1000 : Date.parse(ts) || ts * 1000;
  return new Date(ms).toLocaleTimeString();
}

function metricValue(row, sensorType) {
  const v = row[sensorType];
  if (!v) return null;
  switch (sensorType) {
    case "occupancy": return v.occupancy_pct;
    case "environment": return v.temperature_c;
    case "noise": return v.noise_db;
    case "gate_counter": return v.delta;
    case "wifi_density": return v.device_count;
    default: return null;
  }
}

function classifyStadium(row) {
  if (!thresholds) return "ok";
  const occ = metricValue(row, "occupancy");
  const temp = metricValue(row, "environment");
  const noise = metricValue(row, "noise");
  const humidity = row.environment ? row.environment.humidity_pct : null;
  const wifi = metricValue(row, "wifi_density");
  const capacity = row.capacity;

  if (
    (occ !== null && occ > thresholds.occupancy_alert_pct) ||
    (temp !== null && temp >= thresholds.temp_alert_max_c) ||
    (humidity !== null && humidity >= thresholds.humidity_alert_max_pct) ||
    (noise !== null && noise >= thresholds.noise_alert_max_db) ||
    (wifi !== null && capacity && wifi > capacity * thresholds.wifi_strain_fraction)
  ) return "alert";

  if (
    (occ !== null && occ > thresholds.occupancy_alert_pct - 10) ||
    (temp !== null && temp >= thresholds.temp_alert_max_c - 3)
  ) return "warning";

  return "ok";
}

function applyFilterAndSort(rows) {
  let out = rows;
  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    out = out.filter((r) =>
      (r.stadium_name || "").toLowerCase().includes(q) ||
      (r.city || "").toLowerCase().includes(q));
  }
  out = [...out].sort((a, b) => {
    let av, bv;
    if (["stadium_name", "city"].includes(sortKey)) {
      av = (a[sortKey] || "").toLowerCase(); bv = (b[sortKey] || "").toLowerCase();
    } else if (sortKey === "capacity") {
      av = a.capacity || 0; bv = b.capacity || 0;
    } else {
      av = metricValue(a, sortKey) ?? -Infinity;
      bv = metricValue(b, sortKey) ?? -Infinity;
    }
    if (av < bv) return sortDir === "asc" ? -1 : 1;
    if (av > bv) return sortDir === "asc" ? 1 : -1;
    return 0;
  });
  return out;
}

function renderTable() {
  const rows = applyFilterAndSort(allStadiums);
  document.getElementById("visible-count").textContent = `${rows.length} shown`;
  const tbody = document.getElementById("stadium-table-body");

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="9"><div class="empty-state">No stadiums reporting yet \u2014 start the sensor simulator and fog node.</div></td></tr>`;
    return;
  }

  tbody.innerHTML = rows.map((r) => {
    const state = classifyStadium(r);
    const occ = metricValue(r, "occupancy");
    const temp = metricValue(r, "environment");
    const noise = metricValue(r, "noise");
    const gate = r.gate_counter ? r.gate_counter.cumulative_count : null;
    const wifi = metricValue(r, "wifi_density");
    const flagOcc = thresholds && occ !== null && occ > thresholds.occupancy_alert_pct;
    const flagTemp = thresholds && temp !== null && temp >= thresholds.temp_alert_max_c;
    const flagNoise = thresholds && noise !== null && noise >= thresholds.noise_alert_max_db;

    return `
    <tr data-zone="${r.zone}">
      <td class="name-cell">${r.stadium_name}</td>
      <td class="city-cell">${r.city}</td>
      <td>${r.capacity ? r.capacity.toLocaleString() : "\u2014"}</td>
      <td class="${flagOcc ? "flag" : ""}">${occ !== null ? occ + "%" : "\u2014"}</td>
      <td class="${flagTemp ? "flag" : ""}">${temp !== null ? temp + "\u00b0C" : "\u2014"}</td>
      <td class="${flagNoise ? "flag" : ""}">${noise !== null ? noise + "dB" : "\u2014"}</td>
      <td>${gate !== null ? gate : "\u2014"}</td>
      <td>${wifi !== null ? wifi : "\u2014"}</td>
      <td><span class="status-dot ${state !== "ok" ? state : ""}"></span></td>
    </tr>`;
  }).join("");

  tbody.querySelectorAll("tr[data-zone]").forEach((tr) => {
    tr.addEventListener("click", () => openDetail(tr.dataset.zone));
  });
}

function renderHealthStrip() {
  document.getElementById("stat-count").textContent = allStadiums.length;

  const occValues = allStadiums.map((r) => metricValue(r, "occupancy")).filter((v) => v !== null);
  const avgOcc = occValues.length ? (occValues.reduce((a, b) => a + b, 0) / occValues.length) : null;
  document.getElementById("stat-avg-occupancy").textContent = avgOcc !== null ? `${avgOcc.toFixed(0)}%` : "\u2014";

  let busiest = null, busiestVal = -1;
  for (const r of allStadiums) {
    const v = metricValue(r, "occupancy");
    if (v !== null && v > busiestVal) { busiestVal = v; busiest = r; }
  }
  document.getElementById("stat-busiest").textContent = busiest ? `${busiest.stadium_name} (${busiestVal.toFixed(0)}%)` : "\u2014";
}

function renderAlerts(alerts, targetId = "alert-feed") {
  const el = document.getElementById(targetId);
  document.getElementById("stat-alerts") && (document.getElementById("stat-alerts").textContent = alerts.length);
  if (!alerts.length) {
    el.innerHTML = `<div class="empty-state">No alerts yet.</div>`;
    return;
  }
  el.innerHTML = alerts.map((a) => `
    <div class="alert-item">
      <div class="alert-item-head"><span>${a.stadium_name || a.zone}</span><span>${fmtTime(a.raised_at)}</span></div>
      <div class="alert-type">${a.alert_type}</div>
      <div class="alert-message">${a.message}</div>
    </div>`).join("");
}

function renderRulesFooter() {
  if (!thresholds) return;
  document.getElementById("rules-footer").textContent =
    `Rules: Occupancy > ${thresholds.occupancy_alert_pct}% | Temp >= ${thresholds.temp_alert_max_c}\u00b0C | ` +
    `Humidity >= ${thresholds.humidity_alert_max_pct}% | Noise >= ${thresholds.noise_alert_max_db}dB | ` +
    `Gate surge >= ${thresholds.gate_surge_delta} people/tick | Wi-Fi strain > ${Math.round(thresholds.wifi_strain_fraction * 100)}% of capacity`;
}

// ---- Detail modal ----

const modal = document.getElementById("detail-modal");
document.getElementById("detail-close").addEventListener("click", () => modal.classList.add("hidden"));
modal.addEventListener("click", (e) => { if (e.target === modal) modal.classList.add("hidden"); });

const METRIC_LABELS = {
  occupancy: (v) => `${v.occupancy_pct}%`,
  environment: (v) => `${v.temperature_c}\u00b0C / ${v.humidity_pct}% humidity`,
  noise: (v) => `${v.noise_db}dB`,
  gate_counter: (v) => `${v.cumulative_count} total (last tick: ${v.delta >= 0 ? "+" : ""}${v.delta})`,
  wifi_density: (v) => `${v.device_count} devices`,
};
const METRIC_TITLES = {
  occupancy: "Occupancy", environment: "Environment", noise: "Noise Level",
  gate_counter: "Gate Flow", wifi_density: "Wi-Fi Density",
};

async function openDetail(zone) {
  try {
    const detail = await fetchJSON(`api/stadiums/${encodeURIComponent(zone)}`);
    document.getElementById("detail-name").textContent = detail.stadium_name;
    document.getElementById("detail-meta").textContent =
      `${detail.city} \u00b7 Capacity ${detail.capacity ? detail.capacity.toLocaleString() : "\u2014"}`;

    const metricsEl = document.getElementById("detail-metrics");
    const order = ["occupancy", "environment", "noise", "gate_counter", "wifi_density"];
    metricsEl.innerHTML = order.map((key) => {
      const item = detail.latest[key];
      if (!item) return "";
      return `
      <div class="detail-metric">
        <span class="detail-metric-label">${METRIC_TITLES[key]}</span>
        <span class="detail-metric-value">${METRIC_LABELS[key](item.value)}</span>
      </div>`;
    }).join("");

    renderAlerts(detail.alerts, "detail-alerts");
    modal.classList.remove("hidden");
  } catch (err) {
    console.error("Failed to load stadium detail:", err.message);
  }
}

// ---- Search + sort wiring ----

document.getElementById("search-input").addEventListener("input", (e) => {
  searchQuery = e.target.value;
  renderTable();
});

document.querySelectorAll("#stadium-table th[data-sort]").forEach((th) => {
  th.addEventListener("click", () => {
    const key = th.dataset.sort;
    if (sortKey === key) {
      sortDir = sortDir === "asc" ? "desc" : "asc";
    } else {
      sortKey = key;
      sortDir = "desc";
    }
    renderTable();
  });
});

// ---- Polling ----

async function refresh() {
  try {
    if (!thresholds) {
      thresholds = await fetchJSON("config");
      renderRulesFooter();
    }
    const [stadiumsResp, alertsResp] = await Promise.all([
      fetchJSON("api/stadiums"),
      fetchJSON("api/alerts?limit=30"),
    ]);
    allStadiums = stadiumsResp.stadiums;
    renderHealthStrip();
    renderTable();
    renderAlerts(alertsResp.alerts);
  } catch (err) {
    console.error("Dashboard refresh failed:", err.message);
  }
}

refresh();
setInterval(refresh, POLL_INTERVAL_MS);