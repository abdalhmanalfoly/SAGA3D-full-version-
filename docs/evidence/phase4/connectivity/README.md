# Connectivity evidence (A-2.1, A-2.2)

**Empty until the real run is performed.**

Capture:

- [ ] A-2.1 Cold-start log: `host_started`, `world_adapter_started`, calibration READY, sensors streaming.
- [ ] A-2.2 Godot status panel showing `WORLD_READY`; host log line `world_session_attached` with
      the transform fingerprint; `GET /api/sessions/demo1/world-status` fingerprint equality.
- [ ] A-2.2 Second Godot instance → `ERROR(WORLD_CLIENT_EXISTS, fatal)` while the first stays connected.

Save screenshots as `world-ready-*.png` and logs as `cold-start.log`, `second-client.log`.
