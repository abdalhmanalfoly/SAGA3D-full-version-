# Environment evidence (A-1.1, A-1.2)

**Empty until the real checks are run.**

Capture:

- [ ] A-1.1 `"…Godot_v4.3-stable_win64.exe" --version` → must print `4.3.x` (standard, non-Mono).
- [ ] A-1.2 `.venv\Scripts\python scripts\check_godot.py --smoke` → exit `0`, include the
      `SCENE_SMOKE_PASS` line (or the full `--check-only` equivalent output).

Save the raw console text as `godot-version.txt` and `godot-check.txt`.
