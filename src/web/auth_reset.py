"""Reset first-run dashboard authentication without changing instance settings."""

from __future__ import annotations

import json
import os
from pathlib import Path

from src.config.paths import DATA_DIR


_AUTH_KEYS = ("setup_done", "password")


def reset_web_password_setup(
    data_dir: Path | None = None,
    shared_auth_file: Path | None = None,
) -> list[Path]:
    """Remove dashboard setup credentials from the main and parallel-account configs."""
    root = data_dir or DATA_DIR
    paths = {root / "web_config.json"}
    # parallel accounts live beside the main data dir (see src.desktop.parallel.pick_slot)
    paths.update(root.parent.glob("TwitchDropsMiner[0-9]*/web_config.json"))

    auth_file_env = os.environ.get("TDM_WEB_AUTH_FILE")
    auth_file = shared_auth_file or (Path(auth_file_env) if auth_file_env else None)
    if auth_file is not None:
        paths.add(auth_file)

    changed = []
    for path in sorted(paths):
        if not path.is_file():
            continue
        config = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError(f"Expected a JSON object in {path}")
        if not any(key in config for key in _AUTH_KEYS):
            continue
        for key in _AUTH_KEYS:
            config.pop(key, None)
        path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        changed.append(path)
    return changed
