"""Atomic, numeric-only calibration capture-pair manifests.

The Sensor page saves checkerboard images LOCALLY (existing snap button). Each camera can then
register a small metadata mark under a shared pair token. When both marks for one token exist, a
single ``pair.json`` is committed atomically. No image bytes, video or landmarks are uploaded, and
nothing is ever overwritten: an existing mark or pair raises a typed error instead.

Layout (inside the existing calibration tree, next to the real artifacts)::

    <calibration_root>/<rig_id>/capture_pairs/<pair_token>/<sensor_id>.json
    <calibration_root>/<rig_id>/capture_pairs/<pair_token>/pair.json

This is deliberately separate from ``<rig_id>/<camera_id>.json``; capture metadata can never
replace a calibration artifact or its ``history/`` entry.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

_SAFE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_FILENAME = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")


class CapturePairError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def _check(value: str, pattern: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise CapturePairError("INVALID_CAPTURE_MARK", f"{label} must match {pattern.pattern}")
    return value


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CapturePairError("NOT_FOUND", f"missing {path.name}") from None
    except (OSError, ValueError):
        raise CapturePairError("CORRUPT_CAPTURE_MARK", f"cannot read {path.name}") from None
    if not isinstance(data, dict):
        raise CapturePairError("CORRUPT_CAPTURE_MARK", f"{path.name} is not an object")
    return data


def _write_exclusive(path: Path, payload: dict) -> bool:
    """Create ``path`` atomically without replacing an existing file. Returns False if it exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)                 # atomic create-if-absent on the same filesystem
        except FileExistsError:
            return False
        return True
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


class CapturePairStore:
    def __init__(self, root: Path | str, rig_id: str):
        _check(rig_id, _SAFE, "rig_id")
        self.root = Path(root) / rig_id / "capture_pairs"

    def pair_dir(self, pair_token: str) -> Path:
        _check(pair_token, _SAFE, "pair_token")
        return self.root / pair_token

    def mark(self, *, pair_token: str, session_id: str, sensor_id: str, filename: str,
             image_width: int, image_height: int, captured_at_ms: int, received_at_ms: int) -> dict:
        """Record one camera's local filename; commit one immutable pair when both marks exist."""
        _check(pair_token, _SAFE, "pair_token")
        _check(session_id, _SAFE, "session_id")
        _check(sensor_id, _SAFE, "sensor_id")
        _check(filename, _FILENAME, "filename")
        if int(image_width) <= 0 or int(image_height) <= 0:
            raise CapturePairError("INVALID_CAPTURE_MARK", "image dimensions must be positive")
        if int(captured_at_ms) <= 0:
            raise CapturePairError("INVALID_CAPTURE_MARK", "captured_at_ms must be positive")

        directory = self.pair_dir(pair_token)
        pair_path = directory / "pair.json"
        if pair_path.exists():
            pair = _read(pair_path)
            if pair.get("session_id") != session_id:
                raise CapturePairError("CAPTURE_PAIR_EXISTS", "pair token already belongs to another session")
            return self._complete(pair, directory, idempotent=True)

        sensor_path = directory / f"{sensor_id}.json"
        payload = {
            "pair_token": pair_token, "session_id": session_id, "sensor_id": sensor_id,
            "filename": filename, "image_width": int(image_width), "image_height": int(image_height),
            "captured_at_ms": int(captured_at_ms), "received_at_ms": int(received_at_ms),
            "format": "numeric-only-local-file-reference", "images_uploaded": False,
        }
        if sensor_path.exists():
            existing = _read(sensor_path)
            same = all(existing.get(k) == payload[k] for k in
                       ("session_id", "sensor_id", "filename", "image_width", "image_height", "captured_at_ms"))
            if not same:
                raise CapturePairError("CAPTURE_MARK_EXISTS", f"sensor '{sensor_id}' already marked this pair differently")
        elif not _write_exclusive(sensor_path, payload):
            raise CapturePairError("CAPTURE_MARK_EXISTS", f"sensor '{sensor_id}' already marked this pair")

        marks = []
        for p in sorted(directory.glob("*.json")):
            if p.name != "pair.json":
                marks.append(_read(p))
        if len(marks) > 2:
            raise CapturePairError("CAPTURE_PAIR_FULL", "a capture pair must contain exactly two sensors")
        if len(marks) == 2:
            if marks[0].get("session_id") != marks[1].get("session_id"):
                raise CapturePairError("CAPTURE_PAIR_SESSION_MISMATCH", "capture marks come from different sessions")
            if marks[0].get("sensor_id") == marks[1].get("sensor_id"):
                raise CapturePairError("CAPTURE_PAIR_DUPLICATE_SENSOR", "a capture pair needs two distinct sensors")
            pair = {
                "pair_token": pair_token, "session_id": marks[0]["session_id"],
                "status": "complete", "format": "numeric-only-local-file-references",
                "images_uploaded": False,
                "sensors": sorted(marks, key=lambda m: m["sensor_id"]),
            }
            if _write_exclusive(pair_path, pair):
                return self._complete(pair, directory, idempotent=False)
            existing = _read(pair_path)          # a concurrent request committed it first
            if existing.get("session_id") != session_id:
                raise CapturePairError("CAPTURE_PAIR_EXISTS", "pair token already belongs to another session")
            return self._complete(existing, directory, idempotent=True)
        return {
            "status": "pending", "pair_token": pair_token, "session_id": session_id,
            "received_sensor_ids": sorted(m["sensor_id"] for m in marks),
            "pending_sensor_ids": sorted(m["sensor_id"] for m in marks),
            "pair_path": None, "images_uploaded": False,
            "note": "waiting for the second camera's local-frame mark; nothing has been uploaded",
        }

    @staticmethod
    def _complete(pair: dict, directory: Path, *, idempotent: bool) -> dict:
        return {
            "status": "complete", "pair_token": pair["pair_token"], "session_id": pair["session_id"],
            "sensors": [{"sensor_id": m["sensor_id"], "filename": m["filename"],
                         "image_width": m["image_width"], "image_height": m["image_height"],
                         "captured_at_ms": m["captured_at_ms"]} for m in pair["sensors"]],
            "pair_path": str(directory / "pair.json"), "images_uploaded": False,
            "idempotent": idempotent,
            "note": "metadata only; move the local PNGs into per-camera folders for calibrate.py",
        }
