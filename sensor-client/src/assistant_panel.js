// Live stereo assistant panel. It only polls the host's session endpoint; landmarks continue to
// arrive through the existing WebSocket. No image/video data is fetched or rendered remotely.
const $ = (id, doc = document) => doc.getElementById(id);
const d = (x, digits = 2) => (x === null || x === undefined || Number.isNaN(Number(x)) ? "—" : Number(x).toFixed(digits));
const pct = (x) => (x === null || x === undefined || Number.isNaN(Number(x)) ? "—" : `${(Number(x) * 100).toFixed(1)}%`);
const list = (xs) => (Array.isArray(xs) && xs.length ? xs.join(", ") : "—");

export const ASSISTANT_STATE_TEXT = {
  unavailable: "Unavailable — no valid stereo calibration or active session",
  invalid: "Recalibration required — calibration is invalid",
  degraded: "Not ready — one or more required stereo conditions fail",
  ready: "READY — all required stereo conditions pass",
};

/** Green is reserved for a payload whose calibration is valid AND every green-light condition passes. */
export function classifyAssistantState(payload) {
  if (!payload || payload.session_state !== "active") return "unavailable";
  const cal = payload.calibration_validity || {};
  if (cal.state === "RECALIBRATION_REQUIRED") return "invalid";
  if (cal.state !== "STEREO_CALIBRATION_VALID") return "unavailable";
  return payload.assessment?.green_light?.ready === true ? "ready" : "degraded";
}

export function metricState(quality, available = true) {
  if (!available || quality === undefined || quality === null || quality === "NO_DATA") return "unavailable";
  if (quality === "OK" || quality === true) return "ok";
  if (quality === "LOW" || quality === "DEGRADED" || quality === false) return "warn";
  return "unavailable";
}

function setMetric(id, state, value, detail, doc = document) {
  const card = $(`metric-${id}`, doc);
  if (card) card.dataset.state = state;
  const v = $(`a-${id}`, doc);
  if (v) v.textContent = value;
  const dt = $(`a-${id}-detail`, doc);
  if (dt) dt.textContent = detail;
}

function setText(id, text, doc = document) {
  const el = $(id, doc);
  if (el) el.textContent = text;
}

function clearChildren(el) {
  if (el) while (el.firstChild) el.removeChild(el.firstChild);
}

function calibrateDetail(cal) {
  if (!cal) return "No calibration status returned.";
  const problems = (cal.resolved || []).filter((r) => r.problem).map((r) => `${r.sensor_id}: ${r.problem}`);
  return [cal.summary, problems.length ? problems.join("; ") : null].filter(Boolean).join(" — ");
}

function renderCameras(payload, localSensorId, doc) {
  const host = $("camera-cards", doc);
  if (!host) return;
  clearChildren(host);
  const sensors = Array.isArray(payload.sensors) ? payload.sensors : [];
  if (!sensors.length) {
    const p = doc.createElement("p");
    p.className = "note";
    p.textContent = "No registered sensors in this session.";
    host.append(p);
    return;
  }
  const vis = payload.assessment?.common_visibility || {};
  const landmarkIds = (sid) => {
    if (sid === vis.left_sensor_id) return vis.left_landmark_ids;
    if (sid === vis.right_sensor_id) return vis.right_landmark_ids;
    return null;
  };
  for (const s of sensors) {
    const card = doc.createElement("article");
    const isLocal = localSensorId && s.sensor_id === localSensorId;
    card.className = "camera-card";
    card.dataset.state = s.connected ? (s.state === "online" ? "ok" : "warn") : "unavailable";
    const title = doc.createElement("h3");
    title.textContent = s.sensor_id;
    const local = doc.createElement("p");
    local.className = "note";
    local.textContent = isLocal
      ? "Feed: local live preview above (landmarks computed on this device)."
      : "Feed: numeric status only — remote images/video are never transported.";
    const dl = doc.createElement("dl");
    dl.className = "stats compact";
    const rows = [
      ["Connection", `${s.connected ? "connected" : "disconnected"} (${s.state ?? "unknown"})`],
      ["State reason", s.state_reason ?? "—"],
      ["Frame rate", `${d(s.update_rate_hz, 1)} Hz`],
      ["Image", s.image ? `${s.image.width}×${s.image.height}` : "—"],
      ["Latest observation", s.latest_observation_age_ms == null ? "—" : `${d(s.latest_observation_age_ms, 0)} ms ago`],
      ["Hand / status", `${s.hand ?? "—"} / ${s.latest_observation_status ?? "—"}`],
      ["Accepted / rejected", `${s.observations_accepted ?? 0} / ${s.observations_rejected ?? 0}`],
      ["Sequence gaps", s.sequence_gaps ?? 0],
      ["Reconnects", s.reconnect_count ?? 0],
      ["Landmarks", list(landmarkIds(s.sensor_id))],
      ["Last error", s.last_error ? `${s.last_error.error_code}: ${s.last_error.message}` : "—"],
    ];
    for (const [k, v] of rows) {
      const dt = doc.createElement("dt"); dt.textContent = k;
      const dd = doc.createElement("dd"); dd.textContent = String(v);
      dl.append(dt, dd);
    }
    card.append(title, local, dl);
    host.append(card);
  }
}

function renderReasons(payload, doc) {
  const host = $("assistant-reasons", doc);
  if (!host) return;
  clearChildren(host);
  const reasons = [...(payload.assessment?.reasons || [])];
  if (payload.calibration_source === "research_dataset") {
    reasons.unshift("Research dataset replay: real public images, not physical device calibration/readiness.");
  }
  const note = payload.calibration_validity?.movement_note;
  if (note) reasons.push(note);
  if (payload.note && payload.calibration_source === "research_dataset") reasons.push(payload.note);
  for (const e of payload.recent_errors || []) {
    reasons.push(`Rejected ${e.error_code ?? "message"}${e.sensor_id ? ` from ${e.sensor_id}` : ""}: ${e.message ?? ""}`);
  }
  if (!reasons.length) {
    const li = doc.createElement("li");
    li.textContent = "No current errors or failed conditions.";
    host.append(li);
    return;
  }
  for (const r of reasons) {
    const li = doc.createElement("li");
    li.textContent = r;
    host.append(li);
  }
}

export function renderAssistant(payload, { localSensorId = null, doc = document } = {}) {
  const state = classifyAssistantState(payload);
  const banner = $("assistant-state", doc);
  if (banner) {
    banner.dataset.state = state;
    const source = payload?.calibration_source === "research_dataset" ? " — RESEARCH DATASET (not physical device readiness)" : "";
    banner.textContent = `${ASSISTANT_STATE_TEXT[state]}${source}`;
  }
  if (state === "unavailable" && !payload) return;

  const m = payload.assessment || {};
  const cal = payload.calibration_validity || {};
  const vis = m.common_visibility || {};
  const sync = m.synchronization || {};
  const epi = m.epipolar || {};
  const rec = m.reconstruction || {};
  const vol = m.common_3d_volume || {};
  const geom = payload.geometry;

  setMetric("calibration", cal.state === "STEREO_CALIBRATION_VALID" ? "ok" : (cal.state === "RECALIBRATION_REQUIRED" ? "bad" : "unavailable"),
    cal.state ?? "—", calibrateDetail(cal), doc);
  setMetric("visibility", metricState(vis.visibility_status, !!vis.visibility_status), vis.visibility_status ?? "NO_DATA",
    `common ${vis.common_landmark_count ?? 0} / ${list(vis.common_landmark_ids)}${vis.ambiguous ? `; ambiguous: ${list(vis.ambiguous_sensor_ids)}` : ""}`, doc);
  setMetric("sync", metricState(sync.quality, !!sync.quality), sync.quality ?? "NO_DATA",
    `skew ${d(sync.skew_ms, 1)} / ${d(sync.max_skew_ms, 1)} ms; age ${d(sync.age_ms, 1)} / ${d(sync.max_age_ms, 1)} ms`, doc);
  setMetric("epipolar", metricState(epi.quality, !!epi.quality), epi.quality ?? "NO_DATA",
    `mean ${d(epi.mean_error_px, 2)} px; max ${d(epi.max_error_px, 2)} px (calibrated geometry)`, doc);
  setMetric("reconstruction", metricState(rec.validity_status, !!rec.validity_status), rec.validity_status ?? "NO_DATA",
    `${rec.valid_landmark_count ?? 0} landmarks; reprojection mean ${d(rec.reproj_mean_px, 2)} / max ${d(rec.reproj_max_px, 2)} px`, doc);

  setText("a-baseline", geom ? `${d(geom.baseline_m, 3)} m` : "—", doc);
  setText("a-rotation", geom ? `${d(geom.relative_rotation_deg, 2)}°` : "—", doc);
  setText("a-rig", geom ? `${geom.rig_calibration_id ?? "—"} / ${geom.world_frame_id ?? "—"}` : "—", doc);
  setText("a-geometry-source", geom?.source ?? "unavailable (operator calibration required)", doc);

  setText("a-volume", vol.validity ? `${vol.validity} — common ${pct(vol.common_visible_fraction)}` : "NO DATA", doc);
  setText("a-volume-detail", vol.sample_count
    ? `${vol.common_sample_count ?? 0}/${vol.sample_count} sampled points; bbox ${vol.common_bbox_m ? `${list(vol.common_bbox_m.min_m)} → ${list(vol.common_bbox_m.max_m)} m` : "—"}; target center ${list(vol.target_center_world_m)} m. ${vol.note ?? ""}`
    : "No calibrated volume sample is available. A percentage is never inferred from images alone.", doc);

  const g = payload.guidance || {};
  setText("a-guidance", g.code ?? "AWAITING_DATA", doc);
  setText("a-guidance-direction", g.direction ?? "—", doc);
  setText("a-guidance-sensor", g.sensor_id ?? "rig-level / none", doc);
  setText("a-guidance-magnitude", g.magnitude_m == null ? "—" : `${d(g.magnitude_m, 2)} m`, doc);
  setText("a-guidance-confidence", g.confidence == null ? "—" : pct(g.confidence), doc);
  setText("a-guidance-reason", g.reason ?? "—", doc);
  setText("a-guidance-expected", g.expected_improvement ?? "—", doc);
  setText("a-guidance-stability", [
    g.held ? "held" : "current",
    g.cached ? "cached" : null,
    g.pending ? `pending ${g.pending}` : null,
    g.cooling ? "cooldown" : null,
    g.blocked ? `blocked: ${g.blocked}` : null,
  ].filter(Boolean).join(" · "), doc);
  setText("a-guidance-evidence", g.evidence ? JSON.stringify(g.evidence) : "—", doc);

  renderCameras(payload, localSensorId, doc);
  renderReasons(payload, doc);
  setText("assistant-raw", JSON.stringify(payload, null, 2), doc);
}

export function renderAssistantUnavailable(message, { doc = document } = {}) {
  const banner = $("assistant-state", doc);
  if (banner) {
    banner.dataset.state = "unavailable";
    banner.textContent = message || ASSISTANT_STATE_TEXT.unavailable;
  }
  for (const id of ["calibration", "visibility", "sync", "epipolar", "reconstruction"]) {
    setMetric(id, "unavailable", "—", "Waiting for a live session snapshot.", doc);
  }
  for (const id of ["a-baseline", "a-rotation", "a-rig", "a-geometry-source", "a-volume", "a-volume-detail",
    "a-guidance", "a-guidance-direction", "a-guidance-sensor", "a-guidance-magnitude", "a-guidance-confidence",
    "a-guidance-reason", "a-guidance-expected", "a-guidance-stability", "a-guidance-evidence", "assistant-raw"]) {
    setText(id, "—", doc);
  }
  clearChildren($("camera-cards", doc));
  clearChildren($("assistant-reasons", doc));
}

export function defaultPairToken() {
  return `pair_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

export class AssistantPoller {
  constructor({ getSessionId, getLocalSensorId, getSource, getDatasetPair, onPayload, onLog, onError,
    // Native fetch requires a Window/Worker receiver. Binding here prevents `this.fetchImpl(...)` from
    // invoking it with the poller instance as `this` (Chrome: TypeError: Illegal invocation).
    intervalMs = 1000, fetchImpl = globalThis.fetch.bind(globalThis), doc = document } = {}) {
    this.getSessionId = getSessionId; this.getLocalSensorId = getLocalSensorId;
    this.getSource = getSource; this.getDatasetPair = getDatasetPair;
    this.onPayload = onPayload; this.onLog = onLog; this.onError = onError;
    this.intervalMs = intervalMs; this.fetchImpl = fetchImpl; this.doc = doc;
    this.timer = null; this.inFlight = false; this.generation = 0; this.lastPayload = null;
  }

  start() {
    if (this.timer !== null) return;
    this._tick();
    this.timer = setInterval(() => this._tick(), this.intervalMs);
  }

  refresh() { return this._tick(); }

  stop(message) {
    this.generation++;
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
    this.lastPayload = null;
    renderAssistantUnavailable(message, { doc: this.doc });
  }

  async _tick() {
    const source = this.getSource?.() ?? "physical";
    const sessionId = this.getSessionId?.();
    if (source !== "research_dataset" && !sessionId) {
      renderAssistantUnavailable("Enter a session and start the sensor to load the stereo assistant.", { doc: this.doc });
      return;
    }
    if (this.inFlight) return;
    const gen = ++this.generation;
    this.inFlight = true;
    try {
      let url;
      if (source === "research_dataset") {
        const pair = this.getDatasetPair?.();
        const q = pair ? `?pair=${encodeURIComponent(pair)}` : "";
        url = `/api/dataset/stereo-assistant${q}`;
      } else {
        url = `/api/sessions/${encodeURIComponent(sessionId)}/stereo-assistant`;
      }
      const res = await this.fetchImpl(url, {
        headers: { accept: "application/json" }, cache: "no-store",
      });
      if (gen !== this.generation) return;
      if (!res.ok) {
        const text = await res.text().catch(() => "");
        const unavailable = source === "research_dataset"
          ? `dataset assistant unavailable: ${text.slice(0, 160)}`
          : (res.status === 404 ? "stereo assistant unavailable for this session" : `assistant HTTP ${res.status}: ${text.slice(0, 160)}`);
        throw new Error(unavailable);
      }
      let payload;
      try {
        payload = await res.json();
      } catch {
        throw new Error("invalid JSON from stereo-assistant endpoint");
      }
      if (gen !== this.generation) return;
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
        throw new Error("invalid snapshot from stereo-assistant endpoint");
      }
      this.lastPayload = payload;
      renderAssistant(payload, { localSensorId: this.getLocalSensorId?.(), doc: this.doc });
      this.onPayload?.(payload);
    } catch (e) {
      if (gen !== this.generation) return;
      renderAssistantUnavailable(`Assistant unavailable: ${e?.message ?? e}`, { doc: this.doc });
      this.onError?.(`assistant: ${e?.message ?? e}`);
    } finally {
      this.inFlight = false;
    }
  }

  async _action(path, body, label) {
    const sessionId = this.getSessionId?.();
    if (!sessionId) throw new Error("start a session first");
    const res = await this.fetchImpl(`/api/sessions/${encodeURIComponent(sessionId)}${path}`, {
      method: "POST", headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    let payload = {};
    try { payload = text ? JSON.parse(text) : {}; } catch { payload = { detail: text.slice(0, 300) }; }
    if (!res.ok) throw new Error(payload.detail || `${label} failed with HTTP ${res.status}`);
    this.onLog?.(`${label}: ${payload.status ?? "done"}`);
    await this._tick();
    return payload;
  }

  markCapture({ pairToken, sensorId, filename, imageWidth, imageHeight, capturedAtMs }) {
    return this._action("/calibration/capture-mark", {
      pair_token: pairToken, sensor_id: sensorId, filename,
      image_width: imageWidth, image_height: imageHeight, captured_at_ms: capturedAtMs,
    }, "capture mark");
  }

  reloadCalibration() { return this._action("/calibration/reload", {}, "calibration reload"); }

  invalidateSensor(sensorId, reason) {
    return this._action("/calibration/invalidate", { sensor_id: sensorId, reason }, "calibration invalidation");
  }
}
