# Changelog

## 0.3.4 — 2026-11-29

### Fixed

- Hermes 0.23 (verified on v0.23.5, `a428f5344f77`) moved
  `_resolve_delegation_credentials` out of `tools.delegate_tool` into
  `tools.delegate_tool_config`, bound per task by the new route module
  `tools.delegate_tool_routes`. The plugin went INACTIVE ("cannot introspect host
  functions"). The baseline-preflight seam now patches the resolver where the
  spawn path calls it: `tools.delegate_tool` on older hosts, else
  `tools.delegate_tool_routes` when `tools.delegate_tool` exposes the route-based
  spawn path (`_routes_for`). Neither layout → refuse to patch, as before.
- Hermes 0.23 routes every task through a delegation backend
  (`agent/delegation_provider.py`) that refuses a task carrying parameters the
  backend did not declare. The capture seam now strips the plugin-owned task
  fields (`model`, `provider`, `reasoning_effort`, `fast`) from a copy of
  `tasks` before calling the host, so `reasoning_effort`/`fast` tasks are not
  refused and the reserved `model`/`provider` names are never silently ignored.
  Task order is unchanged, so routing still correlates by index.
- Host-backed baseline-preflight test follows the config reader's move to
  `tools.delegate_tool_config._load_config` and stubs the child transcript
  reservation added in 0.23.

### Notes

- Hermes 0.23 also added a sanctioned per-task routing seam
  (`PluginContext.register_delegation_provider`, `delegation.backend`). It does
  not replace this plugin as-is: `model`/`provider` are reserved task-parameter
  names that backends cannot declare, so the documented `tasks[i].model/provider`
  call shape cannot be served through it, and its refusal policy is per task
  (no `on_error: fallback`). See the 2026-11-29 compatibility note in README.

## 0.3.3 — 2026-09-30

### Added

- Optional per-task `fast` boolean: ON/OFF affects only the selected child;
  omission preserves existing delegation behavior and call shapes.
- Reuse Hermes' route-aware Fast resolver; preserve model/provider/reasoning
  settings and reject unsupported routes by default. Explicit OFF removes
  inherited Fast flags without changing shared parent/sibling dictionaries.
- Unit coverage for mixed batches, boolean validation, unsupported/missing-host
  handling, fallback, and rejected-batch cleanup. Offline host-backed tests cover
  actual SDK request parameters, Codex transport assembly, and proxy rejection.

### Fixed

- Explicit per-task `model`/`provider` routing no longer breaks on hosts that
  removed the legacy `parse_model_flags` tuple wrapper (hermes-agent `71fe5fcc`):
  the resolver now prefers the structured `parse_model_flags_detailed` result
  (`model_input` / `explicit_provider`) and falls back to the legacy tuple only
  when that callable is absent — capability detection, never host version
  strings, and an invocation failure of a present parser propagates instead of
  silently switching parsers. A host exposing neither parser fails with an
  explicit "neither … nor …" error instead of a misleading import message.
  Verified against the installed host `99721dca80` (resolver, integration smoke,
  Tier-1 SDK-boundary, Fast, and baseline-preflight tests).
- A rejected Fast batch now detaches its closed children from the parent as well
  as closing them, and an apply failure of any exception class is normalized onto
  the host's `ValueError` path — a drifted host can no longer strand a half-built,
  still-attached batch.
- Fast failures name the affected child's resolved model/provider, and an invalid
  `fast` value reports the offending value instead of the model/provider repair hint.
- Docs/skill: the `auto`/`cold` clause is described as defensive (current hosts
  build children without a bounded Fast mode), and a test now pins the documented
  `fast=<bool> applied` application line. Coverage added for provider-only tasks,
  an explicit-route SDK-boundary run, mixed valid/invalid batches, fallback with an
  invalid type, non-mapping `request_overrides`, and non-Fast tier preservation on OFF.

## 0.3.2 — 2026-09-18

### Changed

- Bundled recovery skill is now the single source of truth and leads with
  the zero-lookup path: copy the values after your own runtime `Model:` /
  `Provider:` lines verbatim into `tasks[i].model` / `tasks[i].provider`.
  Profile-specific stale literals were removed; SKILL.md and its reference
  no longer duplicate each other. (The out-of-tree workspace copy of this
  skill was deleted outside the repo; the packaged skill supersedes it.)
- Fail-closed resolver errors and the `tasks[i].model` schema description
  now embed the same-chat recovery inline, so the common repair no longer
  requires loading the bundled skill. The skill pointer remains for deeper
  recovery (inheritance table, error policy, diagnostics).
- Error example placeholders now reference the runtime metadata values
  instead of a generic "model ID after /model".

### Tests

- `tests/test_skill_bundle.py`: added coverage that the fail-closed error
  and the schema description stay self-sufficient with and without a live
  bundled-skill registration. The hardcoded version pin was replaced with a
  pyproject/metadata sync check, so releases no longer require editing it.

## 0.3.1 — 2026-09-09

### Fixed

- Ported upstream `fac3877` (PR #1): `_invalidate_tool_defs_cache()` no
  longer does `from model_tools import _clear_tool_defs_cache`. Starting a
  `model_tools` import during plugin registration/discovery can cycle on
  the module import lock across threads (main thread importing
  `model_tools`, which itself discovers plugins, while a loader thread
  re-enters registration) and hang the turn with no output on any
  provider. The `RLock` from 0.2.3 cannot break that cross-thread cycle —
  only never starting the import can. The clearer is now reused from an
  already-loaded `model_tools` only (`sys.modules.get` + callable guard,
  tolerant of mid-import partial modules); when unloaded, the bumped
  `registry._generation` already forces a recompute.
- Fork follow-up: removed `model_tools` from `_preimport_host()`, which
  `apply_patches()` calls before locking and would otherwise re-open the
  same import-lock cycle one frame up the stack
  (`register() → apply_patches() → _preimport_host() → import model_tools`).
- Regression tests: `test_invalidation_never_imports_model_tools`
  (MetaPathFinder tripwire + generation/schema assertions) and a partial-
  module tolerance test in `tests/test_schema_cache_invalidation.py`;
  fork-specific `tests/test_model_tools_import_lock.py` pinning that
  neither `_preimport_host()` nor `apply_patches()` starts a
  `model_tools` import. `tests/test_reentrancy.py` keeps the same-thread
  `RLock` coverage but triggers re-entry via
  `tools.process_registry_notifications` instead of `model_tools`.

## 0.3.0 — 2026-09-08

### Added

- Bundled recovery skill (`hermes_delegate_routing/skills/delegate-routing/`):
  `register()` now calls `ctx.register_skill("delegate-routing", ...)` so the
  skill is loadable as `skill_view("delegate_routing:delegate-routing")`.
  Plugin skills are read-only and namespaced — explicit loads only, not part
  of the system prompt's `<available_skills>` index (though the host currently
  surfaces plugin-skill metadata via `skills_list`) — so this is a recovery
  target, not the discovery channel. Registration is best-effort and never
  breaks startup (`ctx=None` or missing `register_skill` is a safe no-op, and
  `ctx.on_unload(restore_patches)` unwinds the monkeypatches on unload).
- Fail-closed routing errors now point at the bundled skill and include a
  minimal `tasks[]` JSON example, so a bad literal is recoverable in one step.
- Seam A schema descriptions are now self-contained mini-manuals: routing
  lives inside `tasks[i]` only (no top-level argument — it is dropped),
  model-only tasks stay on the inherited provider (set both to cross
  providers), literals must match exactly, and unresolvable values fail the
  whole call instead of silently running another model.

### Packaging

- `pyproject.toml` `package-data` now ships the bundled skill
  (`skills/delegate-routing/SKILL.md` + `references/*.md`); verified present
  in both wheel and sdist. No `MANIFEST.in` needed (setuptools
  `package-data` covers both artifacts).

## 0.2.4 — 2026-09-07

### Fixed

- Seam D (async display) follows the formatter move: newer hosts render
  delegation completions from `tools.process_registry_notifications`
  instead of `tools.process_registry`. The patch now tries each known
  location (newest first) and wraps every live one, so heterogeneous
  fan-out again reports `Model: per-task` with the task-to-model mapping
  instead of the stale batch model. Display still degrades loudly and
  independently when no known formatter exists.

## 0.2.3 — 2026-09-07

### Fixed

- Fixed a re-entrant deadlock in `apply_patches()`: importing a host module
  mid-patch could re-enter the plugin loader (some hosts discover plugins at
  `model_tools` import time), which calls `register()` → `apply_patches()`
  on the same thread and deadlocked on the patch lock. Host modules are now
  pre-imported before locking (a nested pass completes first and sets the
  sentinel), and the lock is an `RLock` as a backstop. Regression test in
  `tests/test_reentrancy.py` (fails pre-fix via join timeout, passes post-fix).

## 0.2.2 — 2026-09-07

### Fixed

- Project metadata now points Homepage/Repository/Issues/Changelog at the maintained
  `teich0psia/hermes-delegate-routing` fork instead of the upstream `b3nw` fork.
- Explicit per-task `reasoning_effort` now fails closed if a future Hermes child
  object no longer exposes `reasoning_config`. The plugin logs a warning and raises
  `ValueError` rather than silently attaching a dead attribute and pretending the
  override took effect.

## 0.2.1 — 2026-09-07

### Fixed

- Async delegation completion notices now report the actual per-task child model
  from `results[].model` instead of the stale batch/default `delegation.model`.
  Homogeneous batches show the real model directly; heterogeneous fan-out shows
  `Model: per-task` plus a compact task-to-model mapping.
- The display correction is plugin-only and reuses Hermes' native async formatter;
  if that formatter is unavailable on a future host, routing remains active and
  only the display fix degrades with a warning.
- Added an end-to-end main-profile chat verification where the parent model emitted
  a `delegate_task` call for `deepseek-v4-flash`/`deepseek`/`low`, the child actually
  called DeepSeek, and the async completion re-entered the parent chat showing
  `Model: deepseek-v4-flash`.

## 0.2.0 — 2026-09-07

### Added

- Per-task `reasoning_effort` on `delegate_task(tasks=[...])`, parsed by Hermes'
  own `parse_reasoning_effort()` and applied to the constructed child agent.
- Precedence is now explicit per field: `tasks[i].*` → `delegation.*` → parent
  inheritance. Omitting `reasoning_effort` leaves Hermes' native delegation
  reasoning resolution untouched.
- Request-boundary regression coverage proving distinct per-task reasoning
  efforts reach Hermes' normal provider transport path.

### Changed

- Verified compatibility with the installed Hermes Agent 0.21.0 checkout
  (`63279301bcbdc185c1b07b98a9312eb0c862f26d`).
- Per-task model/provider resolution now preserves newer host
  `request_overrides` and `max_output_tokens` metadata when available, while
  retaining the previous pass-through behavior on older hosts.
- Fixed per-field precedence for partial task overrides: model-only tasks now
  inherit/pin `delegation.provider` before the parent provider, and provider-only
  tasks inherit `delegation.model` before the parent model instead of falling
  through to `/model` auto-detection.
- Host-backed E2E fixtures tolerate the current delegate goal validation and
  optional reasoning response fields without depending on the operator's
  configured delegation provider.

## 0.1.2 — 2026-07-24

### Fixed

- **Seam A now invalidates the host's tool-definitions cache.** Advertising
  `tasks[].model`/`.provider` mutates `entry.dynamic_schema_overrides` directly,
  which does not bump `registry._generation`. `model_tools.get_tool_definitions`
  (the agent loop's `quiet_mode=True` fast path) memoizes on that generation, so
  a long-running gateway that cached the stock `delegate_task` schema *before*
  the plugin patched kept serving the field-less schema for the life of the
  process — the LLM never saw the new fields and per-task routing silently
  no-op'd. `_patch_schema` now bumps `registry._generation` and clears
  `_tool_defs_cache` after wrapping the entry (both best-effort/guarded).
  Regression test in `tests/test_schema_cache_invalidation.py`.

## 0.1.1 — 2026-07-24

Initial public release.

- Per-task `model` / `provider` routing for `delegate_task` via `tasks[i].model`
  and `tasks[i].provider` (top-level args are dropped by the host and are not
  supported — matches upstream's recommended call shape).
- Three-seam, load-time monkeypatch of `tools.delegate_tool`
  (schema advertise → capture per-task creds → apply per child), because
  `delegate_task` bypasses the tool registry (so `register_tool(override=True)`
  can't intercept it). Signature-guarded and idempotent; degrades to a no-op on
  an unsupported host.
- Vendored model/provider resolver reusing the host `/model` switch pipeline;
  reads `parse_model_flags` positionally to tolerate return-arity drift.
- `on_error: fail | fallback` config toggle (default `fail`).
- Tier-1 end-to-end test (`tests/test_e2e_routing.py`) asserting per-task creds
  reach the child's OpenAI client boundary, wired as an opt-in CI `e2e` job.
- CI lint/type-check gates (`ruff`, `mypy`) alongside the host-free unit matrix.
- Verified against upstream hermes-agent **0.19.0** (tag `v2026.7.20`) and
  **0.18.0**. On 0.19.0 the two new `_build_child_agent` params
  (`override_max_tokens`, `override_request_overrides`) pass through the apply
  seam's keyword forwarding unchanged.

Packaging: dropped the unused `plugin.yaml` — the host reads it only for
directory plugins, never for pip/entry-point plugins like this one.
