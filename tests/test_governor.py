"""Tests for the cost governor: config file, cost/tier helpers, and openclaw.json wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from snowclaw.config import (
    GOVERNOR_DEFAULT_TIER,
    MODEL_COST,
    cheapest_in_tier,
    crossover_ratio,
    governor_default_model,
    governor_tier_catalog,
    migrate_add_governor,
    models_in_tier,
    write_openclaw_config,
)
from snowclaw.governor import (
    GOVERNOR_VERSION,
    GovernorConfig,
    governor_enabled,
    load_governor_config,
    save_governor_config,
)


def _project(tmp_path: Path) -> Path:
    (tmp_path / ".snowclaw").mkdir()
    return tmp_path


# ---------------------------------------------------------------------------
# governor.json persistence
# ---------------------------------------------------------------------------


class TestGovernorConfigPersistence:
    def test_missing_file_defaults_to_enabled(self, tmp_path: Path):
        # No file at all — existing pre-governor projects opt in on upgrade.
        cfg = load_governor_config(tmp_path)
        assert cfg.enabled is True
        assert cfg.policy == "cheapest-capable"
        assert cfg.default_tier == "mid"
        assert governor_enabled(tmp_path) is True

    def test_roundtrip_enabled(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=True))
        cfg = load_governor_config(root)
        assert cfg.enabled is True
        assert cfg.version == GOVERNOR_VERSION

    def test_roundtrip_disabled(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=False))
        assert governor_enabled(root) is False

    def test_save_creates_snowclaw_dir(self, tmp_path: Path):
        save_governor_config(tmp_path, GovernorConfig())
        assert (tmp_path / ".snowclaw" / "governor.json").exists()

    def test_malformed_file_falls_back_to_default(self, tmp_path: Path):
        root = _project(tmp_path)
        (root / ".snowclaw" / "governor.json").write_text("{not json")
        assert load_governor_config(root).enabled is True


# ---------------------------------------------------------------------------
# cost table / tier helpers
# ---------------------------------------------------------------------------


class TestCostHelpers:
    def test_every_cost_entry_has_valid_tier(self):
        for mid, meta in MODEL_COST.items():
            assert meta["tier"] in ("low", "mid", "high"), mid
            assert meta["credits_per_mtok"] > 0, mid

    def test_models_in_tier_sorted_cheapest_first(self):
        low = models_in_tier("low")
        costs = [MODEL_COST[m]["credits_per_mtok"] for m in low]
        assert costs == sorted(costs)

    def test_cheapest_in_tier(self):
        cheapest = cheapest_in_tier("low")
        assert cheapest == min(
            models_in_tier("low"), key=lambda m: MODEL_COST[m]["credits_per_mtok"]
        )

    def test_cheapest_in_empty_tier_is_none(self):
        assert cheapest_in_tier("nonexistent") is None

    def test_crossover_ratio_is_cost_quotient(self):
        # A low-cost model can loop this many times before matching one big call.
        ratio = crossover_ratio("mistral-7b", "claude-opus-4-6")
        expected = MODEL_COST["claude-opus-4-6"]["credits_per_mtok"] / MODEL_COST["mistral-7b"]["credits_per_mtok"]
        assert ratio == pytest.approx(expected)
        assert ratio > 1

    def test_crossover_unknown_cheap_model_is_inf(self):
        assert crossover_ratio("does-not-exist", "claude-opus-4-6") == float("inf")

    def test_governor_default_is_cheapest_in_default_tier(self):
        assert governor_default_model() == cheapest_in_tier(GOVERNOR_DEFAULT_TIER)

    def test_tier_catalog_covers_all_tiers(self):
        cat = governor_tier_catalog()
        assert set(cat.keys()) == {"low", "mid", "high"}
        # Every catalog entry carries provider + cost + family for transparency.
        for entries in cat.values():
            for e in entries:
                assert {"id", "provider", "credits_per_mtok", "family"} <= set(e.keys())


# ---------------------------------------------------------------------------
# write_openclaw_config integration
# ---------------------------------------------------------------------------


class TestWriteConfigWithGovernor:
    def test_enabled_writes_governor_block_and_cheap_default(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=True))

        write_openclaw_config(root, {"default_model": "claude-opus-4-6"})

        cfg = json.loads((root / "openclaw.json").read_text())
        defaults = cfg["agents"]["defaults"]
        # Governor overrides the user's frontier pick with the cheapest-capable default.
        assert defaults["model"].endswith(governor_default_model())
        assert defaults["params"]["governor"]["enabled"] is True
        assert defaults["params"]["governor"]["policy"] == "cheapest-capable"
        assert "tiers" in defaults["params"]["governor"]

    def test_disabled_preserves_legacy_behavior(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=False))

        write_openclaw_config(root, {"default_model": "claude-opus-4-6"})

        cfg = json.loads((root / "openclaw.json").read_text())
        defaults = cfg["agents"]["defaults"]
        assert defaults["model"] == "cortex-claude/claude-opus-4-6"
        assert "params" not in defaults or "governor" not in defaults.get("params", {})


# ---------------------------------------------------------------------------
# migrate_add_governor — backward compat
# ---------------------------------------------------------------------------


def _legacy_config(root: Path, model: str = "cortex-claude/claude-sonnet-4-6") -> Path:
    """A pre-governor openclaw.json: default model, no governor block."""
    path = root / "openclaw.json"
    path.write_text(json.dumps({
        "models": {"providers": {"cortex-claude": {"models": []}}},
        "channels": {"slack": {"enabled": True}},
        "agents": {"defaults": {"model": model}},
    }, indent=2))
    return path


class TestMigrateAddGovernor:
    def test_injects_block_when_enabled(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=True))
        path = _legacy_config(root)

        assert migrate_add_governor(root) is True

        cfg = json.loads(path.read_text())
        gov = cfg["agents"]["defaults"]["params"]["governor"]
        assert gov["enabled"] is True
        # Existing channel config survives the in-place migration.
        assert cfg["channels"]["slack"]["enabled"] is True
        # Default repointed to cheapest-capable.
        assert cfg["agents"]["defaults"]["model"].endswith(governor_default_model())

    def test_is_idempotent(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=True))
        _legacy_config(root)

        assert migrate_add_governor(root) is True
        assert migrate_add_governor(root) is False  # second run is a no-op

    def test_noop_when_disabled(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=False))
        path = _legacy_config(root, model="cortex-claude/claude-sonnet-4-6")

        assert migrate_add_governor(root) is False
        cfg = json.loads(path.read_text())
        assert cfg["agents"]["defaults"]["model"] == "cortex-claude/claude-sonnet-4-6"

    def test_noop_when_no_config(self, tmp_path: Path):
        root = _project(tmp_path)
        save_governor_config(root, GovernorConfig(enabled=True))
        assert migrate_add_governor(root) is False
