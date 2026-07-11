"""Cost governor config (`.snowclaw/governor.json`).

The governor biases model routing toward the cheapest *capable* model tier to
control Cortex spend. This module owns the on-disk config; the actual routing
decisions are written into ``openclaw.json`` by ``snowclaw.config``.

Selection policy is intentionally **vendor-neutral, cheapest-capable**: models
are ranked purely on the maintained credits-per-Mtok cost table in
``snowclaw.config.MODEL_COST`` with no vendor thumb on the scale.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

# Bump when the governor config shape or emitted openclaw.json block changes so
# migrations can gate on it (mirrors the marker's ``security_version``).
GOVERNOR_VERSION = 1

GOVERNOR_FILE = "governor.json"

# The only policy shipped in v1. Kept as a field (not hardcoded) so a future
# release can add alternatives without breaking existing config files.
DEFAULT_POLICY = "cheapest-capable"


@dataclass
class GovernorConfig:
    """On-disk shape of ``.snowclaw/governor.json``.

    ``enabled`` defaults True so a missing file (existing pre-governor projects)
    opts in on upgrade. ``snowclaw setup --disable-governor`` / ``snowclaw
    governor disable`` write ``enabled: false``.
    """

    enabled: bool = True
    policy: str = DEFAULT_POLICY
    default_tier: str = "mid"
    version: int = GOVERNOR_VERSION


def _governor_path(root: Path) -> Path:
    return root / ".snowclaw" / GOVERNOR_FILE


def load_governor_config(root: Path) -> GovernorConfig:
    """Load the governor config.

    Tolerant of a missing file → returns the enabled default so existing
    deployments pick up the governor on their next build/deploy. Tolerant of
    unknown keys so newer config files degrade gracefully on older CLIs.
    """
    path = _governor_path(root)
    if not path.exists():
        return GovernorConfig()
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return GovernorConfig()
    return GovernorConfig(
        enabled=bool(data.get("enabled", True)),
        policy=str(data.get("policy", DEFAULT_POLICY)),
        default_tier=str(data.get("default_tier", "mid")),
        version=int(data.get("version", GOVERNOR_VERSION)),
    )


def save_governor_config(root: Path, cfg: GovernorConfig) -> None:
    """Persist the governor config to ``.snowclaw/governor.json``."""
    path = _governor_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2) + "\n")


def governor_enabled(root: Path) -> bool:
    """Convenience: is the governor enabled for this project?"""
    return load_governor_config(root).enabled
