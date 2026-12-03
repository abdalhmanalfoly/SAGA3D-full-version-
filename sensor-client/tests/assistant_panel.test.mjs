import assert from "node:assert/strict";
import test from "node:test";

import {
  ASSISTANT_STATE_TEXT,
  AssistantPoller,
  classifyAssistantState,
  defaultPairToken,
  metricState,
} from "../src/assistant_panel.js";

const readyPayload = {
  session_state: "active",
  calibration_validity: { state: "STEREO_CALIBRATION_VALID" },
  assessment: { green_light: { ready: true }, reasons: [] },
};

const fakeDoc = () => ({ getElementById: () => null });

function response({ ok = true, status = 200, body = {}, text = null } = {}) {
  return {
    ok,
    status,
    json: async () => {
      if (body instanceof Error) throw body;
      return body;
    },
    text: async () => (text === null ? JSON.stringify(body) : text),
  };
}

test("green requires valid calibration AND every green-light condition", () => {
  assert.equal(classifyAssistantState(readyPayload), "ready");
  assert.equal(ASSISTANT_STATE_TEXT.ready.startsWith("READY"), true);
  assert.equal(classifyAssistantState({
    ...readyPayload,
    assessment: { green_light: { ready: false, missing: ["epipolar_consistency_ok"] }, reasons: ["epipolar"] },
  }), "degraded");
  assert.equal(classifyAssistantState({
    ...readyPayload, calibration_validity: { state: "RECALIBRATION_REQUIRED" },
  }), "invalid");
  assert.equal(classifyAssistantState({
    ...readyPayload, calibration_validity: { state: "NOT_CALIBRATED" },
  }), "unavailable");
  assert.equal(classifyAssistantState({ ...readyPayload, session_state: "stopped" }), "unavailable");
  assert.equal(classifyAssistantState(null), "unavailable");
});

test("per-metric state never turns missing data into OK or green", () => {
  assert.equal(metricState(undefined), "unavailable");
  assert.equal(metricState("NO_DATA"), "unavailable");
  assert.equal(metricState("OK"), "ok");
  assert.equal(metricState("LOW"), "warn");
  assert.equal(metricState("DEGRADED"), "warn");
  assert.equal(metricState(false), "warn");
});

test("pair token is safe and unique enough for the host contract", () => {
  const a = defaultPairToken();
  const b = defaultPairToken();
  assert.match(a, /^[A-Za-z0-9_-]{4,64}$/);
  assert.notEqual(a, b);
});

test("default fetch keeps the global receiver (no Illegal invocation)", async () => {
  const original = globalThis.fetch;
  let receiver = null;
  const requested = [];
  globalThis.fetch = function (url, opts) {
    receiver = this;
    requested.push({ url, opts });
    if (this !== globalThis) throw new TypeError("Illegal invocation");
    return Promise.resolve(response({ body: { session_state: "stopped" } }));
  };
  try {
    const poller = new AssistantPoller({
      getSessionId: () => "sess_1234",
      doc: fakeDoc(),
    });
    await poller.refresh();
    assert.equal(receiver, globalThis);
    assert.equal(requested[0].url, "/api/sessions/sess_1234/stereo-assistant");

    await poller.reloadCalibration();
    const action = requested.find((r) => r.url.endsWith("/calibration/reload"));
    assert.equal(action.opts.method, "POST");
    assert.equal(receiver, globalThis);
  } finally {
    globalThis.fetch = original;
  }
});

test("assistant snapshot uses the current session id and parses the payload", async () => {
  const calls = [];
  let received = null;
  const payload = {
    ...readyPayload,
    sensors: [{ sensor_id: "sensor_02", connected: true, state: "online" }],
  };
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234",
    getLocalSensorId: () => "sensor_02",
    fetchImpl: async (url, opts) => {
      calls.push({ url, opts });
      return response({ body: payload });
    },
    onPayload: (snapshot) => { received = snapshot; },
    doc: fakeDoc(),
  });

  await poller.refresh();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "/api/sessions/sess_1234/stereo-assistant");
  assert.equal(calls[0].opts.headers.accept, "application/json");
  assert.equal(calls[0].opts.cache, "no-store");
  assert.deepEqual(received, payload);
  assert.deepEqual(poller.lastPayload, payload);
});

test("missing session id never issues a request", async () => {
  let calls = 0;
  const poller = new AssistantPoller({
    getSessionId: () => "",
    fetchImpl: async () => { calls++; return response(); },
    doc: fakeDoc(),
  });

  await poller.refresh();

  assert.equal(calls, 0);
  assert.equal(poller.lastPayload, null);
});

test("HTTP failure is reported and does not become an empty snapshot", async () => {
  const errors = [];
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234",
    fetchImpl: async () => response({ ok: false, status: 500, text: "boom" }),
    onError: (message) => errors.push(message),
    doc: fakeDoc(),
  });

  await poller.refresh();

  assert.equal(errors.length, 1);
  assert.match(errors[0], /assistant HTTP 500: boom/);
  assert.equal(poller.lastPayload, null);
});

test("missing session on the host is reported as a 404, not empty data", async () => {
  const errors = [];
  const poller = new AssistantPoller({
    getSessionId: () => "sess_missing",
    fetchImpl: async () => response({ ok: false, status: 404, text: "not found" }),
    onError: (message) => errors.push(message),
    doc: fakeDoc(),
  });

  await poller.refresh();

  assert.equal(errors.length, 1);
  assert.match(errors[0], /stereo assistant unavailable for this session/);
  assert.equal(poller.lastPayload, null);
});

test("invalid JSON is reported distinctly and does not populate a snapshot", async () => {
  const errors = [];
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234",
    fetchImpl: async () => response({ body: new SyntaxError("Unexpected token <") }),
    onError: (message) => errors.push(message),
    doc: fakeDoc(),
  });

  await poller.refresh();

  assert.equal(errors.length, 1);
  assert.match(errors[0], /invalid JSON from stereo-assistant endpoint/);
  assert.equal(poller.lastPayload, null);
});

test("polling continues after a recoverable network error", async () => {
  const errors = [];
  const payload = { ...readyPayload, sensors: [] };
  let attempts = 0;
  let received = null;
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234",
    fetchImpl: async () => {
      attempts++;
      if (attempts === 1) throw new TypeError("Failed to fetch");
      return response({ body: payload });
    },
    onPayload: (snapshot) => { received = snapshot; },
    onError: (message) => errors.push(message),
    doc: fakeDoc(),
  });

  await poller.refresh();
  assert.equal(attempts, 1);
  assert.match(errors[0], /Failed to fetch/);
  assert.equal(poller.inFlight, false);

  await poller.refresh();
  assert.equal(attempts, 2);
  assert.deepEqual(received, payload);
});

test("capture and calibration actions use metadata-only REST calls", async () => {
  const calls = [];
  const fakeDoc = { getElementById: () => null };
  const fetchImpl = async (url, opts = {}) => {
    calls.push({ url, opts, body: opts.body ? JSON.parse(opts.body) : null });
    if (opts.method === "POST") {
      return { ok: true, text: async () => JSON.stringify({ status: "pending", pair_token: "pair_abc" }) };
    }
    return { ok: true, json: async () => ({ session_state: "stopped" }), text: async () => "" };
  };
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234", getLocalSensorId: () => "phone_left",
    fetchImpl, doc: fakeDoc, onLog: () => {},
  });
  await poller.markCapture({
    pairToken: "pair_abc", sensorId: "phone_left", filename: "left_640x480_1.png",
    imageWidth: 640, imageHeight: 480, capturedAtMs: 123456,
  });
  assert.equal(calls[0].url, "/api/sessions/sess_1234/calibration/capture-mark");
  assert.deepEqual(calls[0].body, {
    pair_token: "pair_abc", sensor_id: "phone_left", filename: "left_640x480_1.png",
    image_width: 640, image_height: 480, captured_at_ms: 123456,
  });
  assert.equal("image" in calls[0].body, false);
  assert.equal("video" in calls[0].body, false);

  await poller.reloadCalibration();
  assert.equal(calls.find((c) => c.url.endsWith("/calibration/reload")).opts.method, "POST");
  await poller.invalidateSensor("phone_left", "camera moved");
  const inv = calls.find((c) => c.url.endsWith("/calibration/invalidate"));
  assert.deepEqual(inv.body, { sensor_id: "phone_left", reason: "camera moved" });
});

test("research dataset source polls the dataset endpoint without requiring a session", async () => {
  const calls = [];
  const payload = {
    ...readyPayload,
    calibration_source: "research_dataset",
    physical_device_ready: false,
    assessment: { green_light: { ready: false }, reasons: ["no hardware timestamps"] },
  };
  const poller = new AssistantPoller({
    getSessionId: () => "",
    getSource: () => "research_dataset",
    getDatasetPair: () => "14",
    fetchImpl: async (url) => { calls.push(url); return response({ body: payload }); },
    doc: fakeDoc(),
  });
  await poller.refresh();
  assert.equal(calls.length, 1);
  assert.equal(calls[0], "/api/dataset/stereo-assistant?pair=14");
  assert.equal(poller.lastPayload.physical_device_ready, false);
});
