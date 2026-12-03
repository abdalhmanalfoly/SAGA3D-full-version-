// Sensor page controller: wires camera -> detector -> link, with exactly one loop and one socket.
import { CameraController, classifyCameraError } from "./camera.js";
import { LandmarkDetector } from "./landmark_detector.js";
import { SensorStore, UI_STATE_TEXT, deriveUiState } from "./sensor_state.js";
import { SensorLink } from "./websocket_client.js";
import { nowEpochMs } from "./protocol.js";
import { AssistantPoller, defaultPairToken, renderAssistantUnavailable } from "./assistant_panel.js";

const $ = (id) => document.getElementById(id);
const store = new SensorStore();
const camera = new CameraController();
let cfg = null, link = null, detector = null, assistant = null;
let lastCapture = null, lastAssistantPayload = null;

function assistantSource() { return $("assistant-source")?.value ?? "physical"; }
function datasetPair() { return $("dataset-pair")?.value?.trim() || "14"; }
function syncAssistantSourceUI() {
  const ds = assistantSource() === "research_dataset";
  $("dataset-pair-wrap").hidden = !ds;
  $("dataset-load-btn").hidden = !ds;
  $("physical-workflow").hidden = ds;
}

let physicalWorkflowTimer = null;
let physicalWorkflowInFlight = false;
let lastPhysicalWorkflow = null;

function wfSetText(id, value) { const el = $(id); if (el) el.textContent = value ?? "—"; }
function wfStateLabel(state) {
  return ({
    DETECTING: "DETECTING — looking for cameras and calibration profiles",
    NEEDS_INTRINSICS: "NEEDS_INTRINSICS — capture checkerboard frames and calibrate intrinsics",
    NEEDS_STEREO_CALIBRATION: "NEEDS_STEREO_CALIBRATION — calibrate stereo extrinsics between two cameras",
    VALIDATING: "VALIDATING — calibration exists; verify live stereo quality",
    READY: "READY — physical stereo calibration is valid (live green-light still required)",
    ERROR: "ERROR — calibration workflow needs attention",
  })[state] || `${state || "UNAVAILABLE"} — workflow status unavailable`;
}

function renderPhysicalWorkflow(payload) {
  lastPhysicalWorkflow = payload;
  const st = payload?.state || "DETECTING";
  const el = $("workflow-state");
  el.dataset.state = st;
  el.textContent = wfStateLabel(st);
  wfSetText("wf-state", st);
  const sensors = payload?.sensors || [];
  const me = sensors.find((s) => s.sensor_id === store.get().sensorId) || sensors[0] || null;
  wfSetText("wf-camera-id", me ? `${me.camera_label || me.camera_profile_key || "camera"} (${me.camera_profile_key || "no profile key"})` : "No camera detected yet");
  const res = me?.reported_resolution;
  wfSetText("wf-resolution", res ? `${res.width}x${res.height}` : "—");
  wfSetText("wf-intrinsic", me?.intrinsic_status || "—");
  wfSetText("wf-extrinsic", me?.extrinsic_status || "—");
  wfSetText("wf-compat", payload?.can_triangulate ? `compatible: ${(payload.compatible_cameras || []).join(", ") || "yes"}` : "not ready");
  const q = me?.artifact ? `RMS intrinsic ${me.artifact.intrinsic_rms_px ?? "—"} px, extrinsic ${me.artifact.extrinsic_rms_px ?? "—"} px` : (me?.intrinsic_result ? `intrinsic RMS ${me.intrinsic_result.rms_px ?? "—"} px` : "—");
  wfSetText("wf-quality", q);
  const missing = [];
  for (const s of sensors) {
    if (!s.ready) missing.push(`${s.sensor_id || s.camera_profile_key || "camera"}: ${s.next_action || s.detail || "calibration required"}`);
  }
  if (!sensors.length) missing.push("No connected sensors detected.");
  wfSetText("wf-missing", missing.join(" | "));
  wfSetText("wf-next", payload?.next_action || "—");
  wfSetText("wf-detail", payload?.note || me?.detail || "—");

  const canAct = store.get().running && !!store.get().sensorId && assistantSource() === "physical";
  $("wf-capture-intrinsic-btn").disabled = !(canAct && store.get().camera === "active");
  $("wf-calibrate-intrinsic-btn").disabled = !canAct;
  $("wf-capture-stereo-btn").disabled = !(canAct && store.get().camera === "active");
  $("wf-calibrate-stereo-btn").disabled = !canAct;
  $("wf-stereo-role").disabled = !canAct;
}

async function pollPhysicalWorkflow() {
  if (assistantSource() !== "physical") return;
  const sid = $("session-input").value.trim();
  if (!sid || physicalWorkflowInFlight) return;
  physicalWorkflowInFlight = true;
  try {
    const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/physical-calibration`, { headers: { accept: "application/json" }, cache: "no-store" });
    if (!res.ok) throw new Error(`workflow HTTP ${res.status}`);
    const payload = await res.json();
    renderPhysicalWorkflow(payload);
  } catch (e) {
    wfSetText("wf-next", `Workflow unavailable: ${e?.message ?? e}`);
  } finally {
    physicalWorkflowInFlight = false;
  }
}

function startPhysicalWorkflowPolling() {
  stopPhysicalWorkflowPolling();
  pollPhysicalWorkflow();
  physicalWorkflowTimer = setInterval(pollPhysicalWorkflow, 2000);
}
function stopPhysicalWorkflowPolling() {
  if (physicalWorkflowTimer) clearInterval(physicalWorkflowTimer);
  physicalWorkflowTimer = null;
}

async function captureVideoBlob() {
  const video = $("video");
  if (!video.videoWidth || !video.videoHeight) throw new Error("camera not ready");
  const c = document.createElement("canvas");
  c.width = video.videoWidth; c.height = video.videoHeight;
  c.getContext("2d").drawImage(video, 0, 0);
  const blob = await new Promise((resolve) => c.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("failed to capture frame");
  return blob;
}

async function blobToBase64(blob) {
  const buf = await blob.arrayBuffer();
  let binary = "";
  const bytes = new Uint8Array(buf);
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

function myProfileKey() { return link?.capabilities?.camera?.profile_key || null; }

async function uploadIntrinsicFrame() {
  const sid = $("session-input").value.trim();
  const profileKey = myProfileKey();
  if (!sid || !profileKey) { setError("Connect the sensor first."); return; }
  try {
    const blob = await captureVideoBlob();
    const image_base64 = await blobToBase64(blob);
    const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/physical-calibration/upload-intrinsic-frame`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ profile_key: profileKey, filename: `intrinsic_${Date.now()}.png`, image_base64 }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || body.message || `HTTP ${res.status}`);
    logLine(body.checkerboard_detected ? `intrinsic frame captured (${body.image_width}x${body.image_height})` : `intrinsic frame saved but checkerboard not detected`);
    wfSetText("wf-detail", body.detail || "");
    await pollPhysicalWorkflow();
  } catch (e) { setError(`intrinsic capture: ${e?.message ?? e}`); }
}

async function calibrateIntrinsics() {
  const sid = $("session-input").value.trim();
  const profileKey = myProfileKey();
  if (!sid || !profileKey) { setError("Connect the sensor first."); return; }
  try {
    const square_m = Number($("wf-square-m").value || "0.025");
    const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/physical-calibration/calibrate-intrinsics`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ profile_key: profileKey, square_m }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.message || body.detail || `HTTP ${res.status}`);
    logLine(`intrinsics calibrated: RMS ${body.rms_px?.toFixed?.(3) ?? body.rms_px}px, samples ${body.samples_used}`);
    await pollPhysicalWorkflow();
    assistant?.refresh();
  } catch (e) { setError(`intrinsic calibration: ${e?.message ?? e}`); }
}

async function uploadStereoFrame() {
  const sid = $("session-input").value.trim();
  const profileKey = myProfileKey();
  if (!sid || !profileKey) { setError("Connect the sensor first."); return; }
  try {
    const blob = await captureVideoBlob();
    const image_base64 = await blobToBase64(blob);
    const pair_token = $("wf-pair-token").value.trim() || $("pair-token").value.trim();
    const role = $("wf-stereo-role").value;
    const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/physical-calibration/upload-stereo-frame`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ pair_token, role, profile_key: profileKey, filename: `stereo_${role}_${Date.now()}.png`, image_base64 }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || body.message || `HTTP ${res.status}`);
    logLine(`stereo ${role} frame uploaded for pair ${pair_token}`);
    wfSetText("wf-detail", `Uploaded ${role} frame for pair ${pair_token}. Upload the other camera's frame with the same pair token, then calibrate stereo.`);
    await pollPhysicalWorkflow();
  } catch (e) { setError(`stereo capture: ${e?.message ?? e}`); }
}

async function calibrateStereo() {
  const sid = $("session-input").value.trim();
  if (!sid) { setError("Connect the sensor first."); return; }
  try {
    const pair_token = $("wf-pair-token").value.trim() || $("pair-token").value.trim();
    const square_m = Number($("wf-square-m").value || "0.025");
    const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/physical-calibration/calibrate-stereo`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ pair_token, square_m }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.message || body.detail || `HTTP ${res.status}`);
    logLine(`stereo calibrated for pair ${pair_token}`);
    await pollPhysicalWorkflow();
    assistant?.refresh();
  } catch (e) { setError(`stereo calibration: ${e?.message ?? e}`); }
}
let runId = 0, loopToken = 0, rvfcHandle = null, rafHandle = null;
const counters = { skipped: 0, sent: [], lastFlagDrops: 0 };

function newClientId() {
  const saved = sessionStorage.getItem("saga_client_id");           // per tab: two tabs = two sensors
  if (saved) return saved;
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  const id = "c" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  sessionStorage.setItem("saga_client_id", id);
  return id;
}

function cameraProfileKey(facing) {
  const slot = `saga_camera_profile_${facing}`;
  const saved = localStorage.getItem(slot);
  if (saved && /^[A-Za-z0-9_-]{4,64}$/.test(saved)) return saved;
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  const key = `cam_${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
  localStorage.setItem(slot, key);
  return key;
}

function cameraLabel(facing) {
  const ua = navigator.userAgent || "";
  const m = ua.match(/Android [^;)]*;?\s*([^;)]+)/i);
  const model = m ? m[1].replace(/\s+/g, " ").trim().slice(0, 40) : "browser";
  return `${model} ${facing}`.slice(0, 64);
}
function wsUrl() {
  if (cfg.public_ws_url) return cfg.public_ws_url;
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${cfg.ws_path}`;
}
function logLine(text) {
  const li = document.createElement("li");
  li.textContent = `${new Date().toLocaleTimeString()}  ${text}`;
  const ul = $("log"); ul.prepend(li);
  while (ul.children.length > 30) ul.lastChild.remove();
}
function setError(msg) { store.update({ error: msg }); if (msg) logLine(`ERROR ${msg}`); }

function render(s) {
  const ui = deriveUiState(s);
  const el = $("ui-state"); el.textContent = UI_STATE_TEXT[ui]; el.dataset.state = ui;
  $("b-permission").textContent = s.permission; $("b-camera").textContent = s.camera;
  $("b-model").textContent = s.inference; $("b-connection").textContent = s.connection;
  $("sensor-id").textContent = s.sensorId ?? "—";
  $("last-error").textContent = s.error ?? "—";
  $("start-btn").disabled = s.running; $("stop-btn").disabled = !s.running;
  $("session-input").disabled = s.running; $("facing-select").disabled = s.running;
  $("snap-btn").disabled = !(s.running && s.camera === "active");
  const canControl = s.running && !!s.sensorId;
  $("mark-capture-btn").disabled = !(canControl && lastCapture);
  $("reload-calibration-btn").disabled = !canControl;
  $("invalidate-camera-btn").disabled = !canControl;
  link?.sendStatus(s, s.error);
  if (lastPhysicalWorkflow) renderPhysicalWorkflow(lastPhysicalWorkflow);
}
store.subscribe(render);

function onLinkEvent(ev) {
  switch (ev.type) {
    case "socket":
      if (ev.state === "connecting") store.update({ connection: "connecting" });
      else if (ev.state === "reconnecting") { store.update({ connection: "reconnecting" }); logLine(`reconnecting in ${ev.delay_ms ?? "?"} ms`); }
      else if (ev.state === "closed") store.update({ connection: "closed" });
      break;
    case "registered":
      store.update({ connection: "registered", sensorId: ev.sensor_id, reconnectCount: link.reconnectCount, error: null });
      logLine(`registered as ${ev.sensor_id}${ev.resumed ? " (resumed)" : ""}`);
      link.sendStatus(store.get(), store.get().error, true);
      assistant?.refresh();
      pollPhysicalWorkflow();
      break;
    case "ack": $("rtt").textContent = `${ev.rtt_ms} ms`; break;
    case "error": setError(`${ev.code}: ${ev.message}`); break;
    case "fatal": store.update({ connection: "rejected" }); logLine(`host closed the session (${ev.code})`); stop(`host: ${ev.code}`); break;
    case "session_stop": logLine(`host stopped the session (${ev.reason})`); break;
  }
}

async function start() {
  if (store.get().running) return;
  const sessionId = $("session-input").value.trim();
  if (!/^[A-Za-z0-9_-]{4,64}$/.test(sessionId)) { setError("Enter the session code from the operator page."); return; }
  const run = ++runId;
  lastCapture = null;
  if (assistantSource() !== "research_dataset") lastAssistantPayload = null;
  $("pair-token").value = $("pair-token").value.trim() || defaultPairToken();
  $("pair-state").textContent = "Use the same pair token on both sensor pages; two marks commit one pair atomically.";
  if (assistantSource() !== "research_dataset") renderAssistantUnavailable("Waiting for registration and a valid operator calibration.", {});
  store.reset();
  store.update({ running: true, connection: "connecting", permission: "prompt" });
  const facing = $("facing-select").value;

  const profileKey = cameraProfileKey(facing);
  const label = cameraLabel(facing);
  link = new SensorLink({
    url: wsUrl(), sessionId, clientId: newClientId(),
    config: { ...cfg, client_version: "saga-sensor-client/0.1.0" },
    capabilities: {
      landmarks: [...cfg.vision.required_landmarks, ...cfg.vision.optional_landmarks],
      max_update_hz: cfg.vision.max_update_hz, inference: "on_device",
      camera: { facing, width: cfg.camera.ideal_width, height: cfg.camera.ideal_height, profile_key: profileKey, label },
      user_agent: navigator.userAgent.slice(0, 256),
    },
    getHealth: () => ({
      camera: store.get().camera, inference: store.get().inference, observed_hz: observedHz(),
      frames_skipped: counters.skipped, send_drops: link?.frameSendDrops ?? 0,
    }),
    onEvent: onLinkEvent,
  });
  link.start();
  assistant?.refresh();
  pollPhysicalWorkflow();

  try {
    store.update({ camera: "starting" });
    camera.onEnded = () => { if (run === runId) { store.update({ camera: "unavailable", error: "Camera stream ended." }); loopToken++; } };
    const info = await camera.start($("video"), { facing, width: cfg.camera.ideal_width, height: cfg.camera.ideal_height, frameRate: cfg.camera.ideal_frame_rate });
    if (run !== runId) return camera.stop();
    link.capabilities.camera = { facing: info.facing, width: info.width, height: info.height, profile_key: profileKey, label };
    store.update({ permission: "granted", camera: "active" });
    $("video").classList.toggle("mirror", facing === "user"); $("overlay").classList.toggle("mirror", facing === "user");
  } catch (e) {
    if (run !== runId) return;
    const c = classifyCameraError(e);
    store.update({ permission: c.permission, camera: c.camera, error: c.message });
    logLine(`camera: ${c.code}`);
    return;                                                // stay connected so the operator sees why; user can Stop
  }

  store.update({ inference: "loading" });
  try {
    detector = new LandmarkDetector(cfg);
    await detector.load();
    if (run !== runId) { detector.close(); detector = null; return; }
    logLine(`model ready (${detector.delegate})`);
    store.update({ inference: "ready" });
  } catch (e) {
    if (run !== runId) return;
    store.update({ inference: "error", error: `Model failed to load: ${e?.message ?? e}. Did you run scripts/fetch_assets.sh?` });
    return;
  }
  beginLoop(run);
}

function observedHz() {
  const now = performance.now();
  while (counters.sent.length && now - counters.sent[0] > 2000) counters.sent.shift();   // bounded
  return counters.sent.length ? Math.round((counters.sent.length / Math.max(1, Math.min(2000, now - counters.sent[0]) / 1000)) * 10) / 10 : 0;
}

function beginLoop(run) {
  const token = ++loopToken;
  const video = $("video");
  const wanted = [...cfg.vision.required_landmarks, ...cfg.vision.optional_landmarks];
  const hz = () => Math.min(link.hostTargetHz, cfg.vision.max_update_hz);
  let lastProcessed = -Infinity, frameCounter = 0, lastSeenDrops = 0;
  counters.skipped = 0; counters.sent.length = 0;
  store.update({ inference: "detecting" });

  const schedule = () => {
    if (typeof video.requestVideoFrameCallback === "function") rvfcHandle = video.requestVideoFrameCallback(tick);
    else rafHandle = requestAnimationFrame((t) => tick(t, null));
  };
  const tick = (now, meta) => {
    if (token !== loopToken || run !== runId) return;      // stale loop: do not reschedule
    schedule();                                            // schedule first so an exception cannot kill the loop
    if (video.readyState < 2 || !detector?.landmarker) return;
    const interval = 1000 / hz();
    if (now - lastProcessed < interval * 0.8) { counters.skipped++; return; }   // rate cap: skip, never queue
    lastProcessed = now;
    try {
      const d = detector.detect(video, wanted);
      const flags = [];
      if (d.inferenceMs > interval * 0.8) flags.push("overloaded");
      if (d.outOfFrame) flags.push("out_of_frame");
      if (link.frameSendDrops > lastSeenDrops) { flags.push("frames_dropped"); lastSeenDrops = link.frameSendDrops; }
      const capturedAtMs = Math.round(performance.timeOrigin + (meta?.captureTime ?? now));
      const r = link.sendObservation({
        frameId: meta?.presentedFrames ?? frameCounter, capturedAtMs, imageWidth: d.imageWidth, imageHeight: d.imageHeight,
        status: d.status, hand: d.hand, landmarks: d.landmarks,
        quality: { inference_ms: Math.round(d.inferenceMs * 10) / 10, handedness_score: d.handednessScore, flags },
      });
      frameCounter++;
      if (r === "sent") counters.sent.push(performance.now());
      draw(d);
      $("rate-sent").textContent = `${observedHz()} /s`;
      $("drops").textContent = String(link.frameSendDrops);
    } catch (e) { setError(`detection error: ${e?.message ?? e}`); }
  };
  schedule();
}

function draw(d) {
  const c = $("overlay"), ctx = c.getContext("2d");
  if (c.width !== d.imageWidth) { c.width = d.imageWidth; c.height = d.imageHeight; }
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.fillStyle = d.status === "tracked" ? "#22c55e" : "#ef4444";
  for (const l of d.landmarks) { ctx.beginPath(); ctx.arc(l.x_px, l.y_px, 6, 0, 7); ctx.fill(); }
}

/** Calibration aid: save the CURRENT, un-mirrored frame at the exact stream resolution as a local download.
 *  Calibrate with images taken this way (a phone's photo mode can use a different resolution/crop/orientation).
 *  Explicit user action; the file never leaves the device. */
function saveCalibrationFrame() {
  const v = $("video");
  if (!v.videoWidth) return;
  const capturedAtMs = nowEpochMs();
  const c = document.createElement("canvas");
  c.width = v.videoWidth; c.height = v.videoHeight;
  c.getContext("2d").drawImage(v, 0, 0);                    // raw frame: CSS mirroring does not apply here
  c.toBlob((blob) => {
    if (!blob) { setError("Could not encode the frame."); return; }
    const a = document.createElement("a");
    const label = (store.get().sensorId ?? "camera").replace(/[^A-Za-z0-9_-]/g, "");
    const filename = `${label}_${c.width}x${c.height}_${capturedAtMs}.png`;
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    lastCapture = { filename, width: c.width, height: c.height, capturedAtMs };
    $("pair-state").textContent = `Saved ${filename}. Mark it with the shared pair token; the PNG stays on this device.`;
    render(store.get());
    logLine(`saved calibration frame ${c.width}x${c.height} (local file only)`);
  }, "image/png");
}

async function markCaptureFrame() {
  if (!assistant || !lastCapture) { setError("Save a calibration frame first."); return; }
  const token = $("pair-token").value.trim();
  if (!/^[A-Za-z0-9_-]{4,64}$/.test(token)) { setError("Pair token must be 4–64 letters, digits, '_' or '-'."); return; }
  try {
    const r = await assistant.markCapture({
      pairToken: token, sensorId: store.get().sensorId, filename: lastCapture.filename,
      imageWidth: lastCapture.width, imageHeight: lastCapture.height, capturedAtMs: lastCapture.capturedAtMs,
    });
    $("pair-state").textContent = r.status === "complete"
      ? `Pair ${r.pair_token} complete: ${r.sensors.map((s) => s.sensor_id).join(" + ")}. Move the local PNGs into per-camera folders for calibrate.py.`
      : `Mark accepted for ${store.get().sensorId}. Waiting for the second camera to mark token ${r.pair_token}.`;
    logLine(`capture pair ${r.status}: ${r.pair_token}`);
  } catch (e) {
    setError(`capture pair: ${e?.message ?? e}`);
  }
}

async function reloadCalibration() {
  if (!assistant) return;
  try { await assistant.reloadCalibration(); logLine("calibration reloaded from disk"); }
  catch (e) { setError(`calibration reload: ${e?.message ?? e}`); }
}

async function invalidateThisCamera() {
  if (!assistant) return;
  const sensorId = store.get().sensorId;
  if (!sensorId) return;
  const resolved = lastAssistantPayload?.calibration_validity?.resolved?.find((r) => r.sensor_id === sensorId);
  const cameraId = resolved?.camera_id ?? sensorId;
  if (!confirm(`Invalidate calibration for ${cameraId}?\n\nUse this only after the physical camera has moved. Image content is not used to infer movement.`)) return;
  const reason = (prompt("Reason for invalidation:", "camera moved or replaced") || "").trim();
  if (!reason) return;
  try {
    await assistant.invalidateSensor(sensorId, reason);
    lastCapture = null;
    $("pair-state").textContent = `Calibration for ${cameraId} is invalid. Recalibrate the whole rig before trusting 3D geometry.`;
    render(store.get());
    logLine(`invalidated calibration for ${cameraId}: ${reason}`);
  } catch (e) {
    setError(`calibration invalidation: ${e?.message ?? e}`);
  }
}

/** Idempotent full teardown: loop, camera tracks, model, socket. */
function stop(reason = null) {
  runId++; loopToken++;
  const video = $("video");
  if (rvfcHandle !== null && video.cancelVideoFrameCallback) video.cancelVideoFrameCallback(rvfcHandle);
  if (rafHandle !== null) cancelAnimationFrame(rafHandle);
  rvfcHandle = rafHandle = null;
  lastCapture = null;
  if (assistantSource() === "research_dataset") {
    assistant?.refresh();
  } else {
    lastAssistantPayload = null;
    renderAssistantUnavailable("Assistant stopped — no active sensor session.", {});
  }
  $("pair-state").textContent = "Use the same pair token on both sensor pages; two marks commit one pair atomically.";
  link?.stop(true, "user_stop"); link = null;
  camera.stop();
  detector?.close(); detector = null;
  const c = $("overlay"); c.getContext("2d").clearRect(0, 0, c.width, c.height);
  $("rate-sent").textContent = "—"; $("drops").textContent = "0"; $("rtt").textContent = "—";
  const keep = reason ? { error: reason } : {};
  store.update({ running: false, camera: "stopped", inference: "idle", connection: "closed", ...keep });
  logLine(`stopped${reason ? ` (${reason})` : ""}`);
}

async function init() {
  const res = await fetch("/api/client-config");
  cfg = await res.json();
  const q = new URLSearchParams(location.search).get("session");
  if (q) $("session-input").value = q;
  $("facing-select").value = cfg.camera.facing_mode;
  if (!window.isSecureContext) {
    $("secure-warning").hidden = false;                    // camera will not work; explain instead of failing silently
  }
  $("pair-token").value = defaultPairToken();
  $("wf-pair-token").value = $("pair-token").value;
  syncAssistantSourceUI();
  assistant = new AssistantPoller({
    getSessionId: () => $("session-input").value.trim(),
    getLocalSensorId: () => store.get().sensorId,
    getSource: assistantSource,
    getDatasetPair: datasetPair,
    onPayload: (payload) => { lastAssistantPayload = payload; },
    onLog: logLine,
    onError: (message) => setError(message),
  });
  assistant.start();
  startPhysicalWorkflowPolling();
  $("assistant-source").addEventListener("change", () => { syncAssistantSourceUI(); assistant?.refresh(); pollPhysicalWorkflow(); });
  $("dataset-load-btn").addEventListener("click", () => assistant?.refresh());
  $("dataset-pair").addEventListener("change", () => assistant?.refresh());
  $("wf-capture-intrinsic-btn").addEventListener("click", uploadIntrinsicFrame);
  $("wf-calibrate-intrinsic-btn").addEventListener("click", calibrateIntrinsics);
  $("wf-capture-stereo-btn").addEventListener("click", uploadStereoFrame);
  $("wf-calibrate-stereo-btn").addEventListener("click", calibrateStereo);
  $("start-btn").addEventListener("click", start);
  $("stop-btn").addEventListener("click", () => stop());
  $("snap-btn").addEventListener("click", saveCalibrationFrame);
  $("mark-capture-btn").addEventListener("click", markCaptureFrame);
  $("reload-calibration-btn").addEventListener("click", reloadCalibration);
  $("invalidate-camera-btn").addEventListener("click", invalidateThisCamera);
  addEventListener("pagehide", () => { if (store.get().running) stop("page closed"); });   // release camera when leaving
  render(store.get());
}
init().catch((e) => { $("last-error").textContent = `Failed to load config from host: ${e.message}`; });
