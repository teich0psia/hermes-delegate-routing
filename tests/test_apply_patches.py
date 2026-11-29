"""Tests for apply_patches orchestration.

Injects fake delegate/registry/process-registry modules into sys.modules so
apply_patches() can run without a real host. Covers all four seams, idempotency,
schema wiring via the ToolEntry, and signature-mismatch degradation.
"""

from __future__ import annotations

import sys
import types

import pytest


def _host_schema():
    return {
        "description": "Spawn subagents.",
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"goal": {"type": "string"}},
                    },
                },
            },
        },
    }


def _make_fake_host(*, bc_full=True):
    """Build fake tools.delegate_tool + registry/process_registry modules."""

    def delegate_task(goal=None, context=None, tasks=None, max_iterations=None,
                      role=None, background=None, parent_agent=None):
        return "orig"

    if bc_full:
        def _build_child_agent(task_index, goal, context, toolsets, model,
                               max_iterations, task_count, parent_agent,
                               override_provider=None, override_base_url=None,
                               override_api_key=None, override_api_mode=None,
                               override_acp_command=None, override_acp_args=None,
                               role="leaf"):
            return ("child", task_index, model, override_provider)
    else:  # missing override_provider -> signature mismatch
        def _build_child_agent(task_index, goal, context, toolsets, model,
                               max_iterations, task_count, parent_agent,
                               role="leaf"):
            return ("child", task_index)

    def _build_dynamic_schema_overrides():
        return _host_schema()

    def tool_error(msg):
        import json
        return json.dumps({"error": msg})

    dt = types.ModuleType("tools.delegate_tool")
    dt.delegate_task = delegate_task
    dt._build_child_agent = _build_child_agent
    dt._resolve_delegation_credentials = lambda cfg, parent_agent: {}
    dt._build_dynamic_schema_overrides = _build_dynamic_schema_overrides
    dt.tool_error = tool_error

    class _Entry:
        def __init__(self, builder):
            self.dynamic_schema_overrides = builder

    class _Registry:
        def __init__(self, entry):
            self._entry = entry

        def get_entry(self, name):
            return self._entry if name == "delegate_task" else None

    entry = _Entry(_build_dynamic_schema_overrides)
    reg_mod = types.ModuleType("tools.registry")
    reg_mod.registry = _Registry(entry)

    process_mod = types.ModuleType("tools.process_registry")

    def _format_async_delegation(evt):
        return f"Role: leaf   Model: {evt.get('model', '?')}"

    vars(process_mod)["_format_async_delegation"] = _format_async_delegation

    tools_pkg = types.ModuleType("tools")
    tools_pkg.__path__ = []

    return tools_pkg, dt, reg_mod, process_mod, entry


@pytest.fixture
def fake_host(monkeypatch):
    def _install(*, bc_full=True):
        tools_pkg, dt, reg_mod, process_mod, entry = _make_fake_host(bc_full=bc_full)
        monkeypatch.setitem(sys.modules, "tools", tools_pkg)
        monkeypatch.setitem(sys.modules, "tools.delegate_tool", dt)
        monkeypatch.setitem(sys.modules, "tools.registry", reg_mod)
        monkeypatch.setitem(sys.modules, "tools.process_registry", process_mod)
        return dt, entry, process_mod

    return _install


def test_applies_all_four_seams(fake_host):
    from hermes_delegate_routing.patches import apply_patches

    dt, entry, process_mod = fake_host()
    orig_delegate = dt.delegate_task
    orig_build = dt._build_child_agent
    orig_formatter = process_mod._format_async_delegation

    assert apply_patches() is True
    assert dt._HDR_PATCHED is True
    assert dt.delegate_task is not orig_delegate       # Seam B wrapped
    assert dt._build_child_agent is not orig_build      # Seam C wrapped
    assert process_mod._format_async_delegation is not orig_formatter  # Seam D wrapped

    # Seam A: the ToolEntry builder now advertises model/provider.
    schema = entry.dynamic_schema_overrides()
    props = schema["parameters"]["properties"]["tasks"]["items"]["properties"]
    assert "model" in props and "provider" in props


def test_idempotent(fake_host):
    from hermes_delegate_routing.patches import apply_patches

    dt, _, _ = fake_host()
    assert apply_patches() is True
    wrapped_once = dt.delegate_task
    assert apply_patches() is True          # second call no-ops
    assert dt.delegate_task is wrapped_once  # not re-wrapped


def test_missing_async_formatter_degrades_display_only(fake_host, monkeypatch):
    from hermes_delegate_routing.patches import apply_patches

    dt, _, _ = fake_host()
    orig_delegate = dt.delegate_task
    monkeypatch.setitem(sys.modules, "tools.process_registry", None)

    assert apply_patches() is True
    assert dt.delegate_task is not orig_delegate
    assert dt._HDR_PATCHED is True


def test_signature_mismatch_degrades(fake_host):
    from hermes_delegate_routing.patches import apply_patches

    dt, _, _ = fake_host(bc_full=False)
    orig_delegate = dt.delegate_task

    assert apply_patches() is False          # refused
    assert dt.delegate_task is orig_delegate  # untouched
    assert getattr(dt, "_HDR_PATCHED", False) is False


def test_host_missing_is_noop(monkeypatch):
    from hermes_delegate_routing.patches import apply_patches

    # Make tools.delegate_tool import fail.
    monkeypatch.setitem(sys.modules, "tools", types.ModuleType("tools"))
    monkeypatch.setitem(sys.modules, "tools.delegate_tool", None)  # -> ImportError
    assert apply_patches() is False


def test_end_to_end_routing_through_patched_host(fake_host):
    """After patching, calling the patched delegate_task should route a per-task
    override through the patched _build_child_agent (simulating the host loop)."""
    from unittest.mock import patch as mock_patch

    from hermes_delegate_routing.patches import apply_patches

    dt, _, _ = fake_host()

    # Replace the host's build loop: make orig delegate_task call the (patched)
    # module-global _build_child_agent, as the real host does.
    calls = []

    def looping_delegate(goal=None, context=None, tasks=None, max_iterations=None,
                         role=None, background=None, parent_agent=None):
        for i, t in enumerate(tasks or []):
            r = dt._build_child_agent(i, t["goal"], None, None, "BATCH", 10,
                                      len(tasks), parent_agent,
                                      override_provider="BATCHP", role="leaf")
            calls.append(r)
        return "ok"

    dt.delegate_task = looping_delegate  # pre-patch original = our looping host
    dt.__dict__.pop("_HDR_PATCHED", None)

    with mock_patch(
        "hermes_cli.model_switch.switch_model",
    ) as mock_switch, mock_patch(
        "hermes_cli.runtime_provider.resolve_runtime_provider",
        return_value={"command": None, "args": []},
    ):
        from types import SimpleNamespace
        mock_switch.return_value = SimpleNamespace(
            success=True, new_model="ROUTED", target_provider="ROUTEDP",
            base_url=None, api_key=None, api_mode=None, error_message=None,
        )
        assert apply_patches() is True
        dt.delegate_task(tasks=[{"goal": "a", "model": "m1", "provider": "p1"},
                                {"goal": "b"}], parent_agent=None)

    # task 0 routed, task 1 batch
    assert calls[0] == ("child", 0, "ROUTED", "ROUTEDP")
    assert calls[1] == ("child", 1, "BATCH", "BATCHP")


def _notifications_module():
    """Fake tools.process_registry_notifications (new host location)."""
    mod = types.ModuleType("tools.process_registry_notifications")

    def _format_async_delegation(evt):
        return f"Role: {evt.get('role', 'leaf')}   Model: {evt.get('model', '?')}\nRESULT"

    vars(mod)["_format_async_delegation"] = _format_async_delegation
    return mod


def test_async_formatter_patches_new_location_only(fake_host, monkeypatch):
    """New host: legacy formatter gone, notifications location wrapped."""
    from hermes_delegate_routing.patches import apply_patches

    fake_host()
    monkeypatch.setitem(sys.modules, "tools.process_registry", None)
    new_mod = _notifications_module()
    monkeypatch.setitem(
        sys.modules, "tools.process_registry_notifications", new_mod
    )
    orig = new_mod._format_async_delegation

    assert apply_patches() is True
    assert new_mod._format_async_delegation is not orig

    evt = {
        "role": "leaf",
        "model": "batch-default",
        "results": [{"task_index": 0, "model": "gpt-5.6-sol"}],
    }
    assert "Model: gpt-5.6-sol" in new_mod._format_async_delegation(evt)


def test_async_formatter_patches_both_locations(fake_host, monkeypatch):
    """Transitional host: every live formatter location is wrapped once."""
    from hermes_delegate_routing.patches import apply_patches

    _, _, process_mod = fake_host()
    new_mod = _notifications_module()
    monkeypatch.setitem(
        sys.modules, "tools.process_registry_notifications", new_mod
    )
    orig_old = process_mod._format_async_delegation
    orig_new = new_mod._format_async_delegation

    assert apply_patches() is True
    assert process_mod._format_async_delegation is not orig_old
    assert new_mod._format_async_delegation is not orig_new

    assert apply_patches() is True  # second pass: marked, not re-wrapped
    assert process_mod._format_async_delegation is not orig_old
    assert new_mod._format_async_delegation is not orig_new


def _routes_layout_host(fake_host, monkeypatch):
    """Hermes 0.23 layout: the credential resolver lives in tools.delegate_tool_routes."""
    dt, entry, process_mod = fake_host()
    del dt._resolve_delegation_credentials
    dt._routes_for = lambda *a, **k: ([], None)
    routes = types.ModuleType("tools.delegate_tool_routes")
    routes._resolve_delegation_credentials = lambda cfg, parent_agent: {"model": "baseline"}
    monkeypatch.setitem(sys.modules, "tools.delegate_tool_routes", routes)
    return dt, routes


def test_routes_layout_patches_route_module_resolver(fake_host, monkeypatch):
    from hermes_delegate_routing import patches
    from hermes_delegate_routing.patches import apply_patches, restore_patches

    # Earlier fake-host tests leave a snapshot behind; start from a clean one.
    monkeypatch.setattr(patches, "_RESTORE_STATE", {})
    dt, routes = _routes_layout_host(fake_host, monkeypatch)
    orig_resolve = routes._resolve_delegation_credentials

    assert apply_patches() is True
    assert routes._resolve_delegation_credentials is not orig_resolve
    assert routes._resolve_delegation_credentials._hdr_delegate_routing_credentials
    assert not hasattr(dt, "_resolve_delegation_credentials")  # never planted on dt

    restore_patches()
    assert routes._resolve_delegation_credentials is orig_resolve


def test_no_resolver_in_either_layout_refuses(fake_host):
    from hermes_delegate_routing.patches import apply_patches

    dt, _, _ = fake_host()
    del dt._resolve_delegation_credentials  # and no _routes_for: unknown host
    orig_delegate = dt.delegate_task

    assert apply_patches() is False
    assert dt.delegate_task is orig_delegate


def test_plugin_fields_are_stripped_before_the_host_sees_tasks(fake_host, monkeypatch):
    """Hermes 0.23 backends refuse undeclared task params (reasoning_effort/fast)."""
    from hermes_delegate_routing.patches import apply_patches

    dt, _ = _routes_layout_host(fake_host, monkeypatch)
    seen = {}

    def host_delegate(goal=None, context=None, tasks=None, max_iterations=None,
                      role=None, background=None, parent_agent=None):
        seen["tasks"] = tasks
        return "ok"

    dt.delegate_task = host_delegate
    assert apply_patches() is True
    tasks = [
        {"goal": "a", "reasoning_effort": "low", "fast": False, "context": "c"},
        {"goal": "b"},
    ]
    assert dt.delegate_task(tasks=tasks, parent_agent=None) == "ok"
    assert seen["tasks"] == [{"goal": "a", "context": "c"}, {"goal": "b"}]
    assert tasks[0]["reasoning_effort"] == "low"  # caller's dicts untouched


def test_strip_plugin_fields_returns_same_object_when_clean():
    from hermes_delegate_routing.patches import _strip_plugin_fields

    tasks = [{"goal": "a"}, "not-a-dict"]
    assert _strip_plugin_fields(tasks) is tasks
    assert _strip_plugin_fields(None) is None
