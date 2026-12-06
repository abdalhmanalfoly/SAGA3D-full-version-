import assert from "node:assert/strict";
import test from "node:test";

import {
  ASSISTANT_STATE_TEXT,
  AssistantPoller,
  classifyAssistantState,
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

test("there is exactly one assistant endpoint: the live session snapshot", async () => {
  const urls = [];
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234",
    fetchImpl: async (url) => { urls.push(url); return response({ body: readyPayload }); },
    doc: fakeDoc(),
  });
  await poller.refresh();
  assert.deepEqual(urls, ["/api/sessions/sess_1234/stereo-assistant"]);
  assert.equal(urls.some((u) => u.startsWith("/api/dataset/")), false);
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

test("calibration actions use only the generic reload/invalidate REST calls", async () => {
  const calls = [];
  const fakeDoc = { getElementById: () => null };
  const fetchImpl = async (url, opts = {}) => {
    calls.push({ url, opts, body: opts.body ? JSON.parse(opts.body) : null });
    if (opts.method === "POST") {
      return { ok: true, text: async () => JSON.stringify({ status: "ok" }) };
    }
    return { ok: true, json: async () => ({ session_state: "stopped" }), text: async () => "" };
  };
  const poller = new AssistantPoller({
    getSessionId: () => "sess_1234", getLocalSensorId: () => "phone_left",
    fetchImpl, doc: fakeDoc, onLog: () => {},
  });
  await poller.reloadCalibration();
  assert.equal(calls.find((c) => c.url.endsWith("/calibration/reload")).opts.method, "POST");
  await poller.invalidateSensor("phone_left", "camera moved");
  const inv = calls.find((c) => c.url.endsWith("/calibration/invalidate"));
  assert.deepEqual(inv.body, { sensor_id: "phone_left", reason: "camera moved" });
  // The retired physical-capture workflow must not be reachable from the client.
  assert.equal(calls.some((c) => c.url.includes("capture") || c.url.includes("physical-calibration")), false);
  assert.equal(typeof poller.markCapture, "undefined");
});

test("a missing session never falls back to an offline dataset or source endpoint", async () => {
  const calls = [];
  const poller = new AssistantPoller({
    getSessionId: () => "",
    fetchImpl: async (url) => { calls.push(url); return response({ body: readyPayload }); },
    doc: fakeDoc(),
  });
  await poller.refresh();
  assert.equal(calls.length, 0);
  assert.equal(poller.lastPayload, null);
});
