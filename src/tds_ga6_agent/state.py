"""Persistent state store for GA6 polling and completion tracking."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except (OSError, json.JSONDecodeError):
                pass
        return {
            "completed": False,
            "best_score": 0.0,
            "last_q2_hash": None,
            "last_checked_at": None,
            "summary": None,
        }

    def _save_unlocked(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def is_completed(self) -> bool:
        with self._lock:
            return bool(self._data.get("completed", False))

    def record_poll(self, q2_hash: str) -> None:
        with self._lock:
            self._data["last_q2_hash"] = q2_hash
            self._data["last_checked_at"] = datetime.now(timezone.utc).isoformat()
            self._save_unlocked()

    def mark_completed(self, score: float, summary: str) -> None:
        with self._lock:
            self._data["completed"] = True
            self._data["best_score"] = max(float(self._data.get("best_score", 0.0)), float(score))
            self._data["summary"] = summary
            self._data["completed_at"] = datetime.now(timezone.utc).isoformat()
            self._save_unlocked()
