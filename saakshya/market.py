"""Market and anchor facts.

Production would plug a licensed feed in behind this interface.
The prototype reads static files only. It does not call nseindia.com.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import yaml


class MarketDataProvider(Protocol):
    def load(self, path: str) -> dict[str, Any]:
        """Return a snapshot dict. Live providers would ignore the path."""


class StaticSnapshotProvider:
    """Approved, time-stamped files. A licensed feed would replace this class."""

    name = "static_snapshot"

    def load(self, path: str) -> dict[str, Any]:
        file_path = Path(path)
        if not file_path.exists():
            return {"present": False, "provider": self.name, "live_feed": False, "path": path}
        data = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
        data["present"] = True
        data["provider"] = self.name
        data["live_feed"] = False
        data["path"] = path
        return data
