# Recovery & stability evidence (A-5.1–A-5.4)

**Empty until the real recovery demos are performed.**

Capture:

- [ ] A-5.1 Close Godot mid-session → relaunch → bounded reconnect, objects re-declared, interaction resumes.
- [ ] A-5.2 Cover one camera mid-grab → brief freeze → `GRAB_CANCELLED`; no stale cube motion.
- [ ] A-5.3 Ctrl-C host → restart → clean re-handshake; no orphaned one-client lock.
- [ ] A-5.4 ≥15-minute continuous session: no reconnect storms, no unexplained stalls, no unbounded memory growth.

Save as `godot-reconnect.log`, `camera-loss.log`, `host-restart.log`, `soak-15min.log`.
