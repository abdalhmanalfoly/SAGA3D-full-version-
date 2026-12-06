# Performance evidence (A-6.1, A-6.2)

**Empty until a working real interactive demo exists.**

Capture:

- [ ] A-6.1 Qualitative end-to-end feel: motion-to-marker smoothness, any visible stutter.
- [ ] A-6.2 (Only if P4-D2 was implemented on a working demo) instrumented p50/p95
      motion-to-marker latency, compared with the **150 ms** design budget.

Rules:

- Do **not** record synthetic loopback timing as physical latency.
- Existing timestamps (`timestamp_ms`, `sample_timestamp_ms`) must be preserved.

Save as `latency-notes.md` and, if measured, `latency-samples.csv`.
