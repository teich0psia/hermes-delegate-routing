"""Integration smoke test — runs only when a real hermes-agent host is importable.

Skipped cleanly in the default unit environment (no host on the path). To run it,
put a hermes-agent checkout / install on PYTHONPATH, e.g.:

    PYTHONPATH=/path/to/hermes-agent:. \\
      /path/to/hermes-agent/.venv/bin/python -m pytest tests/test_integration_smoke.py

NOTE: this mutates the real host module in-process (installs the monkeypatches).
That's fine for a dedicated run; it's why the test self-skips by default.
"""

from __future__ import annotations

import pytest

dt = pytest.importorskip("tools.delegate_tool", reason="no hermes-agent host on path")
registry_mod = pytest.importorskip("tools.registry", reason="no hermes-agent host on path")


def test_apply_patches_against_real_host():
    from hermes_delegate_routing.patches import (
        _credentials_home,
        apply_patches,
        restore_patches,
    )

    home = _credentials_home(dt)
    assert home is not None, "no credential resolver seam on this host"
    orig_delegate = dt.delegate_task
    orig_build = dt._build_child_agent
    orig_credentials = home._resolve_delegation_credentials

    assert apply_patches() is True, "plugin should activate on a supported host"
    assert dt.delegate_task is not orig_delegate, "capture seam (B) not installed"
    assert dt._build_child_agent is not orig_build, "apply seam (C) not installed"
    assert home._resolve_delegation_credentials is not orig_credentials

    # Seam A: the real ToolEntry now advertises the per-task fields.
    entry = registry_mod.registry.get_entry("delegate_task")
    schema = entry.dynamic_schema_overrides()
    props = schema["parameters"]["properties"]["tasks"]["items"]["properties"]
    assert "model" in props and "provider" in props

    # Idempotent.
    wrapped = dt.delegate_task
    assert apply_patches() is True
    assert dt.delegate_task is wrapped, "second apply must not re-wrap"
    restore_patches()
    assert dt.delegate_task is orig_delegate
    assert dt._build_child_agent is orig_build
    assert home._resolve_delegation_credentials is orig_credentials


def test_async_display_against_real_host():
    import importlib

    from hermes_delegate_routing.patches import (
        _ASYNC_FORMATTER_CANDIDATES,
        apply_patches,
    )

    module = None
    for mod_name in _ASYNC_FORMATTER_CANDIDATES:
        try:
            candidate = importlib.import_module(mod_name)
        except Exception:
            continue
        if callable(getattr(candidate, "_format_async_delegation", None)):
            module = candidate
            break
    if module is None:
        pytest.skip("no hermes-agent async formatter on path")

    orig_formatter = module._format_async_delegation
    assert apply_patches() is True
    assert module._format_async_delegation is not orig_formatter

    rendered = module._format_async_delegation(
        {
            "delegation_id": "smoke",
            "is_batch": True,
            "role": "leaf",
            "model": "stale-batch-model",
            "results": [
                {
                    "task_index": 0,
                    "status": "completed",
                    "summary": "OK",
                    "model": "actual-child-model",
                    "duration_seconds": 0.1,
                }
            ],
            "goals": ["smoke"],
            "total_duration_seconds": 0.1,
        }
    )
    assert "Model: actual-child-model" in rendered
    assert "stale-batch-model" not in rendered


def test_resolver_against_real_host_model_parser():
    """Resolver reads model/provider through the REAL host flag parser.

    The host removed the legacy 5-tuple ``parse_model_flags`` (upstream 71fe5fcc)
    and keeps the structured ``parse_model_flags_detailed``; this asserts the
    resolver works against whatever the installed host exposes without mocking the
    parser. ``switch_model`` is mocked so there's no network.
    """
    from types import SimpleNamespace
    from unittest.mock import patch

    from hermes_cli import model_switch

    from hermes_delegate_routing.resolver import (
        _parse_model_input,
        resolve_model_provider_override,
    )

    structured = callable(getattr(model_switch, "parse_model_flags_detailed", None))
    legacy = callable(getattr(model_switch, "parse_model_flags", None))
    assert structured or legacy, "host exposes no /model flag parser"
    # The parser the resolver picks must be the structured one on this host.
    if structured:
        assert _parse_model_input(model_switch, "glm-5 --provider openrouter") == (
            "glm-5",
            "openrouter",
        )

    with patch(
        "hermes_cli.model_switch.switch_model",
        return_value=SimpleNamespace(
            success=True, new_model="glm-5", target_provider="openrouter",
            base_url="https://example", api_key="k", api_mode=None, error_message=None,
        ),
    ):
        creds = resolve_model_provider_override(
            model_input="glm-5 --provider openrouter",
            provider_input=None,
            parent_agent=SimpleNamespace(
                provider="anthropic", model="opus", base_url="", api_key=""
            ),
        )
    assert creds["model"] == "glm-5"
    assert creds["provider"] == "openrouter"
