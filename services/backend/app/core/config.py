from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    port: int
    session_token: str
    data_dir: Path
    @classmethod
    def from_environment(cls) -> "RuntimeConfig":
        token = os.environ.get("TRIVIM_SESSION_TOKEN", "")
        port = int(os.environ.get("TRIVIM_PORT", "0"))
        if not token or len(token) < 32:
            raise RuntimeError("A secure per-launch session token is required.")
        if not 1 <= port <= 65535:
            raise RuntimeError("A valid loopback port is required.")
        root = Path(os.environ.get("TRIVIM_DATA_DIR", Path.home() / "AppData" / "Local" / "Trivim"))
        return cls(port=port, session_token=token, data_dir=root)
