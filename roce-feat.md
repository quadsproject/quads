# RoCE feature (Gerrit 1243988) - design research and integration guidance v2

**Scope of this document:** research and planning only. Nothing here was posted
to Gerrit. It answers: where should RoCE-for-Juniper live in QUADS 3.0, what
archive shape keeps the code surface small and plugin-shaped, and how should it
be implemented so the 3.0 release in testing is not disturbed.

**How this was produced:** four parallel research teams, two rounds. Round 2
verified every v1 claim against freshly pulled development (HEAD `7b26bcb`) and
incorporates the directive to add a primary `--roce` parser argument for
`--mod-switch-conf` with the operations as secondary arguments.

---

## TL;DR

1. **The feature belongs on `--mod-switch-conf`, not in a standalone tool.**
   `quads --mod-switch-conf --roce --roce-action install|uninstall|configure|remove ...`
   keeps Chris's exact four operations, uses the existing ad-hoc switch-config
   surface, and deletes the standalone program.
2. **Placement is dayzero-like, runtime is not.** The repo-structure template
   (`plugins/builtin/<area>/`, operator-run, enabled-by-config) is what to
   mirror via `plugins/builtin/roce/`. The dayzero runtime (cloud-level,
   fired once from `tools/notify.py` on release) is the wrong trigger for
   per-host, allocation-time RoCE work. The validator category
   (`--validate-env`) is the precedent for plugin-built, operator-invoked,
   deterministic actions.
3. **`Interface.vendor` is the NIC vendor (lshw), not the switch vendor.**
   Verified: written only by `lshw2meta.py:65-66`, read only for display/filter.
   Vendor CLI-dialect selection follows the active switch plugin (plugin name),
   never the NIC vendor.
4. **The badfish scope item is already resolved.** Commit `7b26bcb` (the iDRAC
   "already committed" fix that rode along in PS3) is now merged into
   development; the effective PS3 delta is exactly the four RoCE files. Phase 0
   is now a verification step, not a split.
5. **Strictly additive only.** No schema migration, no new plugin category, no
   dispatcher-model change, no dayzero runtime wiring, no standalone-tool shim.
   Everything below is additive to the CLI/plugin layer.

---

## Review copy (plain text - paste this into the Gerrit review)

The change adds per-host RoCE management for Juniper switches (install/uninstall
of per-switch base CoS/QoS config; configure/remove of per-interface bindings),
currently as a standalone program under tools/roce.py plus a vendor library
under tools/external/juniper_roce.py. The functionality and its idempotency
semantics are sound; the placement needs to change before this can merge into
QUADS 3.0.

Direction we want (evidence in the research report, file:line refs included):

- Fold the four operations into --mod-switch-conf instead of shipping a
  standalone tool. Primary selector: --roce. Operation as a secondary
  argument: --roce-action install|uninstall|configure|remove, plus data args
  --sw, --sw-list, --interfaces. --host and --dry-run are reused unchanged.
  Usage:

      --roce-action install   --sw <ip> | --sw-list <file>
      --roce-action uninstall --sw <ip> | --sw-list <file>
      --roce-action configure --host <h> --interfaces em1,em3 [--dry-run]
      --roce-action remove    --host <h> --interfaces em1,em3 [--dry-run]

- Move the vendor library to plugins/builtin/roce/ (mirrors the dayzero repo
  structure but stays a library package; no plugin-discovery change is needed)
  and drive it through the switch plugin: one non-abstract SwitchPlugin.roce()
  default method (external site plugins must keep loading - an abstract method
  would make them fail to instantiate and vanish silently), a
  SwitchDispatcher.roce() passthrough, and a JuniperSwitchPlugin.roce()
  implementation. A second switch vendor is a second plugin, not a second
  dispatch site.
- Dayzero is the structural template, not the trigger: real dayzero runs once
  per released cloud from tools/notify.py, is cloud-level only, is non-fatal by
  design and is not re-runnable, while RoCE install is switch-level and
  configure/remove are per-host at allocation time. The validator category
  (operator-invoked via --validate-env) is the deterministic-operator
  precedent.
- Do not dispatch the switch CLI dialect on Interface.vendor: that field is
  the NIC vendor (lshw). The active switch plugin is the switch-vendor signal.

Things to fix in the implementation:

- Exit codes: return 0/1 from the new branch and raise CliException on
  validation errors (exit 2). Never return a bool; bool is an int subclass, so
  False exits 0 and True exits 1. The legacy branch already discards the
  dispatcher return value and exits 0 on failure; do not copy that.
- Add a one-line gate in cli/main.py so --roce without --mod-switch-conf
  errors instead of being silently swallowed by the default command view.
- Validate switch_ip and switch_port before any SSH or template interpolation;
  a None currently becomes ssh user@None or a bogus Junos command.
- Tests: port the valuable cases to tests/plugins/test_switch_roce.py
  (idempotent skip, base-config required, per-switch session reuse, interface
  validation, dry-run with no SSH, continue-on-error, multi-switch partial
  failure). Replace the failure tests that pin expect() call counts with
  command-identity injection, add CLI error-matrix/exit-code coverage, and
  add a regression test that the existing --change/--nicN path is unchanged.
- The commit message claims a verify action that does not exist; correct it.

Scope guard for this change, which is what keeps 3.0 safe: purely additive.
No schema/migration, no new plugin category, no discovery or app wiring, no
dayzero runtime changes, no structural conf/plugins.yml change; the standalone
tool is deleted, not kept as a shim.

Full research report: roce-feat.md (this file; implementation guide in
section 7 with the guard-rail diff list and acceptance checks). Plain-text
review companion: roce-code-review.md.

---

## 1. The feature today (PS3, now 4 files)

`src/quads/tools/roce.py` (369), `src/quads/tools/external/juniper_roce.py`
(194), `docs/quads-roce-setup.md` (200), `tests/tools/test_roce.py` (521);
+1284 lines, all additions, on top of dev tip `7b26bcb`.

| Action | Target | What it does |
|---|---|---|
| `--install-roce` | `--sw` / `--sw-list` | One-time Junos CoS/QoS base: classifiers, forwarding classes, schedulers 50/30/15/5, ECN drop profile, PFC, RoCE-Ingress-Map filter, ae0 bindings. Skips if present. |
| `--uninstall-roce` | `--sw` / `--sw-list` | Removes base config. |
| `--configure` | `--host` + `--interfaces em1,em3` | Per-interface bindings on `interface.switch_port`, grouped per `interface.switch_ip`, one SSH session per switch. |
| `--remove` | `--host` + `--interfaces` | Removes per-interface bindings (leaves base). |

Keep semantics: idempotent base ops with a live `has_base_config()` check;
configure fails closed when base is missing; per-interface failures continue;
dry-run performs no SSH; 0/1/2 exit contract.

Weaknesses that the target design must fix (all verified):

- `tools/roce.py:15` builds `QuadsApi(Config)` at import time - `--help` crashes
  in a dev checkout. (Moot once the module is deleted; the plugin does
  `QuadsApi(Config)` in `initialize()` at action time, and `cli/main.py` parses
  args before config/API construction.)
- No validation that `switch_ip` / `switch_port` exist before SSH or template
  interpolation; `None` becomes `ssh user@None` or `set interfaces None ...`,
  and a bad `--sw` entry can log a warning and look successful.
- `juniper_roce.py` duplicates `connect/execute/close` and the
  `edit/rollback/commit/exit` orchestration in `tools/external/juniper.py`
  (~40 LOC).
- `RoCEConfigurator` is a god class; docs' "update roce.py to select
  implementation by vendor" would create a third hand-rolled dispatch site.
- Tests are 100% mocked units; failure tests pin `expect()` call counts
  (`test_roce.py:111-121,139-148,166-175,194-202`); no argparse/exit-code,
  multi-switch partial-failure, or `None` field coverage.
- Commit message claims a `verify` action; code has four actions only.
- `action_mod_switch_conf` ignores the dispatcher return value, and
  `exit(False)` -> 0 / `exit(True)` -> 1 because bool is an int subclass: both
  directions of a bool return break the exit contract.

---

## 2. Verified architecture facts (fresh dev)

- Plugin model: `plugins/interfaces/<cat>.py` -> `plugins/builtin/<cat>/` ->
  `plugins/dispatchers/<cat>.py`; callers use `get_<cat>_dispatcher()`.
- `SinglePluginDispatcher` (first enabled wins, `base.py:61-62`) for
  Cloud/Hardware/Provisioner/Release/Switch/Ticketing/Validator;
  `MultiPluginDispatcher` (broadcast) for Chat/Dayzero/Email.
- `--mod-switch-conf` (`cli.py:340-351`) -> `SwitchDispatcher.modify` ->
  `JuniperSwitchPlugin` (only enabled switch plugin). The plugin already
  resolves host+interfaces, groups per `switch_ip`, and imports the vendor SSH
  lib from `tools/external`.
- `plugins/builtin/roce/` needs **no discovery change**: `builtin_paths` is an
  explicit category list that does not include `roce`, so the package is an
  importable library only (`setup.cfg` packages `src` tree), consumed like
  `tools/external/juniper.Juniper` is today.
- `SwitchPlugin` is all-abstract today; the new `roce()` method must be
  non-abstract with a `False` default. An abstract method would make external
  site `SwitchPlugin` subclasses (autoloaded from `/opt/quads/plugins/`)
  fail to instantiate inside a bare `except Exception` in `manager.load_plugin`
  and silently disappear after upgrade. Verified mechanics.
- Parser: `--mod-switch-conf` is a `store_const` in the top-level
  `action_group` (`parser.py:441-446`); `--change` (58-65), `--nic1..--nic20`
  (936-939), `--host` (130-134), `--dry-run` (66-71) all exist; no
  `--sw/--sw-list/--interfaces` yet. `add_mutually_exclusive_group()` on an
  existing group raises `ValueError` (nested groups unsupported); all existing
  groups are siblings.
- `cli/main.py` parses args (57-59) before config/API (62-63); `run()` returns
  the action result verbatim (63-83); `exit(0 if exit_code is None else
  exit_code)` (84); `CliException` maps to exit 2.
- Dayzero: `tools/notify.py:242-243`, once per assignment under the initial
  notification guard; `DayzeroPlugin.execute(cloud)` only; MultiPlugin
  broadcast; non-fatal; no host/interface context; not re-runnable.
- External contrib: `/opt/quads/plugins/` (+ category subdirs) auto-discovered;
  `%config(noreplace)`; documented "lab-admin plugins go in
  /opt/quads/plugins/dayzero/".
- `Interface` (`models.py:556-566`): `switch_ip`/`switch_port` are nullable
  Strings; `vendor` is NIC vendor.
- 3.0 migration table (`docs/quads-plugins.md:661-663`) names the direction:
  scripts -> plugins (move_and_rebuild -> release, validate_env -> validator,
  hardcoded switch logic -> juniper plugin, "extensible for other vendors").

---

## 3. Design decision

### 3.1 CLI surface (final, per directive)

```bash
quads --mod-switch-conf --roce --roce-action install --sw 10.1.36.200
quads --mod-switch-conf --roce --roce-action install --sw-list switches.txt
quads --mod-switch-conf --roce --roce-action uninstall --sw 10.1.36.200
quads --mod-switch-conf --roce --roce-action uninstall --sw-list switches.txt
quads --mod-switch-conf --roce --roce-action configure --host host01 --interfaces em1,em3 [--dry-run]
quads --mod-switch-conf --roce --roce-action remove    --host host01 --interfaces em1,em3 [--dry-run]
```

Primary = `--roce` (store_true). Secondary = `--roce-action` with
`choices=("install", "uninstall", "configure", "remove")`, plus data args
`--sw`, `--sw-list` (own mutually exclusive group), `--interfaces`. `--host`
and `--dry-run` are reused unchanged.

A single `choices=` value argument is the house idiom for sub-mode selection
(`--export {markdown,html,json}` at `parser.py:902`, `--qinq {0,1}`,
`--boot-mode`); `store_const` flags are reserved for top-level directives in
the `action_group`. argparse also rejects an invalid value itself with the
standard "invalid choice" error (exit 2), and future operations (e.g.
`verify`) extend `choices` by one string. The four-flag form
(`--roce-install` etc.) was considered and dropped: 4x parser/help/docs/test
surface for the same `roce_action` value, no exclusivity benefit (the group
already enforced that), and it would be the first store_const sub-mode in the
CLI. The action branch reads `roce_action` either way; this is a parser-only
decision.

Parser sketch (additive, appended after the `--nicN` loop):

```python
parser.add_argument("--roce", dest="roce", action="store_true", default=False,
                    help="RoCE operation selector (requires --mod-switch-conf)")
parser.add_argument("--roce-action", dest="roce_action",
                    choices=("install", "uninstall", "configure", "remove"),
                    default=None, help="RoCE operation to run")
roce_switch = parser.add_mutually_exclusive_group()
roce_switch.add_argument("--sw", dest="sw", type=str, default=None, ...)
roce_switch.add_argument("--sw-list", dest="sw_list", type=str, default=None, ...)
parser.add_argument("--interfaces", dest="interfaces", type=str, default=None, ...)
```

`--roce-action` must not be `required=True` (that would break every other
command); required-ness is validated in the action when `--roce` is set.

### 3.2 Interface (OCP-safe, non-abstract)

```python
# plugins/interfaces/switch.py - existing methods unchanged
async def roce(
    self,
    operation: str,              # install|uninstall|configure|remove
    switches: Optional[List[str]] = None,
    host: Optional[str] = None,
    interfaces: Optional[List[str]] = None,
    dry_run: bool = False,
) -> bool:
    """Default = unsupported. Override in vendor plugins."""
    self.logger.error(f"{self.name} plugin does not support RoCE operations")
    return False
```

### 3.3 Dispatcher passthrough

```python
# plugins/dispatchers/switch.py
async def roce(self, operation, switches=None, host=None, interfaces=None, dry_run=False) -> bool:
    if not self._default_plugin:
        logger.error("No switch plugin enabled")
        return False
    try:
        return await self._default_plugin.roce(operation, switches, host, interfaces, dry_run)
    except Exception as e:
        logger.error(f"RoCE {operation} failed: {e}")
        return False
```

### 3.4 Plugin and vendor-library placement

- `plugins/builtin/roce/__init__.py` + `plugins/builtin/roce/juniper.py`:
  `git mv` of `tools/external/juniper_roce.py` (command tables verbatim; API
  unchanged). This is a library, not a plugin category: `builtin_paths` never
  includes `roce`, and no discovery change is required.
- `plugins/builtin/switches/juniper.py` (+~130): `roce()` + `_roce_base()`
  (switch-level install/uninstall) + `_roce_interfaces()` (host-level
  configure/remove). Port configurator logic verbatim: resolve via
  `self.quads.get_host`, validate interface names, group by
  `interface.switch_ip`, `has_base_config()` gate before configure, one session
  per switch, continue-on-error, dry-run without SSH, `_roce_lib(switch_ip)`
  returns `JuniperRoCE` (the plugin *is* the vendor; a second switch vendor is a
  second plugin with its own `roce()` - no dead `ROCE_IMPLS` dict).
- Validation: reject/skip interfaces with `None`/empty `switch_ip` or
  `switch_port` before grouping or SSH; validate `--sw` entries; log and mark
  failed while preserving continue-on-error.
- Optional capability gate (no schema): `ROCE_NIC_VENDORS = {"Mellanox",
  "Marvell", ...}` checked against `interface.vendor`; log when the gate skips
  an interface (R6).
- Delete: `tools/roce.py` (-369), `tools/external/juniper_roce.py` (moved),
  `tests/tools/test_roce.py` (-521).

### 3.5 `action_mod_switch_conf` branch and isolation

Branch first: `if self.cli_args.get("roce"): return self._roce_mod_switch_conf()`.
Legacy `--change/--nicN` block stays byte-identical below the guard.

Error matrix (validation errors -> `CliException` -> exit 2; op failures ->
return 0/1; success -> 0):

| Input | Result |
|---|---|
| `--roce` (or `--roce-action`) without `--mod-switch-conf` or with another action | `main.py` gate: `parser.error("--roce requires --mod-switch-conf")`, exit 2 (without this gate the default cloud view silently swallows the args) |
| `--roce` without `--roce-action` | `CliException`: "Missing option. --roce-action is required with --roce", exit 2 |
| `--roce-action` with an invalid value | argparse "invalid choice" error, exit 2 |
| `--roce-action` without `--roce` | `main.py` gate, exit 2 |
| install/uninstall without exactly one of `--sw`/`--sw-list` | `CliException`, exit 2 (also covers unreadable/empty file) |
| install/uninstall with `--host` or `--interfaces` | `CliException`, exit 2 |
| configure/remove without `--host` or `--interfaces` (or empty after strip) | `CliException`, exit 2 |
| configure/remove with `--sw`/`--sw-list` | `CliException`, exit 2 |
| any RoCE op with `--change` or any `--nicN` | `CliException` ("--roce and --change/--nicN options are mutually exclusive"), exit 2 |
| `--roce` with `--cloud` | already rejected by parser `object_args`, exit 2 |

RoCE path: expand `--sw-list` (OSError -> CliException), split `--interfaces`
on comma, `asyncio.run(switch_dispatcher.roce(...))`, raise
`CliException("RoCE <op> failed.")` on False, return 0 on success. Never return
a bool.

### 3.6 Option ranking (unchanged by the directive)

F (dayzero-style placement + `--mod-switch-conf` surface) - 8.40; B (minimal:
same design, vendor lib beside the switch plugin) - 8.05; C (new RocePlugin
category) - 5.95; D (site-only contrib plugin) - 5.50; E (dayzero runtime hook)
- 5.40; A (standalone tool) - 3.90. The `--roce` directive is a CLI-surface
delta only: ranking and architecture are unchanged; option A becomes strictly
worse (its flag vocabulary is what is being subsumed).

---

## 4. Contrib area answer (unchanged from v1, now with the parser note)

- Repo-side operator-space home: `plugins/builtin/roce/` (library package,
  shipped and CI-tested) plus the switch-plugin integration; mirrors the
  `plugins/builtin/dayzero/` repo structure without touching dayzero runtime.
- External contrib boundary: `/opt/quads/plugins/` stays the escape hatch for
  lab/vendor-private code; no new mechanism.
- Deterministic operator invocation: the ad-hoc `--mod-switch-conf --roce ...`
  surface is the operator's tool; wrap in cron/scripts the operator owns if
  automation is wanted. Build an in-tree disabled-by-default dayzero-style hook
  only when an operator asks (YAGNI).
- Do not build a generic "operator" plugin category for a single feature; the
  validator/`--validate-env` pattern is the template when a second deterministic
  operator-run tool appears.

---

## 5. Phased plan (3.0-safe)

| Phase | What | Risk |
|---|---|---|
| 0 | **Verify, not change:** PS3 is already on dev tip; confirm `git log --oneline gerrit/development..refs/gerrit/1243988/3` shows only `b86c38b` and the diff stat is exactly the 4 RoCE files. Re-check after any dev movement; if it drifts, `git rebase gerrit/development`. | none |
| 1 | **Additive RoCE on `--mod-switch-conf`** (this change): parser args, `main.py` gate, action branch + validation, `SwitchPlugin.roce()` non-abstract default, dispatcher passthrough, juniper plugin `roce()`, `plugins/builtin/roce/` moved lib, delete standalone tool + tool tests, port tests, docs + README + deprecation note. | LOW-MED (CLI+dispatcher+plugin only) |
| 2 | Vendor abstraction (post-3.0): `--switch-plugin` knob, per-vendor plugins, optional `switch_ip->vendor` map. | HIGH - only when a real second vendor exists |
| 3 | Optional dayzero/operator hook (post-3.0): disabled-by-default plugin calling the same `SwitchDispatcher.roce` path. | MED - only when an operator asks |

Explicit non-goals for now: `roce_capable` schema migration, generic operator
category, dayzero runtime wiring, standalone-tool shim.

---

## 6. Risk register (v2)

| ID | Risk | Mitigation | Status |
|---|---|---|---|
| R1 | Second switch plugin silently becomes the default for all switch ops (first-enabled-wins) | Phase 2+ only; never enable two without `--switch-plugin`; first-enabled-wins test | deferred |
| R2 | Dispatcher swallows plugin exceptions; CLI ignores the bool | `roce()` returns False + logs; action raises CliException on False | fix in Phase 1 |
| R3 | Parser churn disturbs `--change/--nicN` path | purely additive args + regression test on the existing path | fix in Phase 1 |
| R4 | Schema change blast radius (model, bp x2, swagger, fixtures, migration chain head) | no schema in Phase 1; NIC heuristic or operator flag | deferred |
| R5 | Dayzero auto-run could touch every cloud on notify | never wire into dayzero runtime; future hook `enabled: false` + dry-run default | deferred |
| R6 | Config/vendor heuristics silently no-op on typos | exact documented fragments; log when the gate skips; unit test | fix in Phase 1 |
| R7 | Dispatching switch dialect on `interface.vendor` (NIC vendor) | selection follows active switch plugin / `--switch-plugin` (Phase 2), never NIC vendor | hold |
| R8 | RoCE args collide with `--change/--nicN` path (dual meaning of `--change`) | exclusive validation in the action; regression test | fix in Phase 1 |
| R9 | bool return breaks exit contract (False -> 0, True -> 1) | return int 0/1; raise CliException on failure; CLI test asserts both | fix in Phase 1 |
| R10 | Scope balloon (new action/category/schema "while in there") | additive-only guard-rail diff list below | check at review |
| R11 | `--help`/README/doc drift leaves the old invocation documented | README + doc rewrite + deprecation note in Phase 1; grep cross-refs | fix in Phase 1 |

---

## 7. Implementation guide (for the submitter)

Ordered steps with acceptance checks and guard rails. Work on the existing
change `1243988`, one branch, one commit (amend).

**Step 1 - baseline verify.**
- `git log --oneline gerrit/development..HEAD` shows only the RoCE commit.
- `git diff --stat $(git merge-base gerrit/development HEAD)..HEAD` shows
  exactly: `docs/quads-roce-setup.md`, `src/quads/tools/roce.py`,
  `src/quads/tools/external/juniper_roce.py`, `tests/tools/test_roce.py`.
- If not, rebase first.

**Step 2 - move the vendor library.**
- `git mv src/quads/tools/external/juniper_roce.py src/quads/plugins/builtin/roce/juniper.py`
  (create `src/quads/plugins/builtin/roce/__init__.py`).
- Do NOT touch the Junos command tables; they are the tested core.
- Acceptance: module imports; command lists byte-identical
  (`git diff -w` on the moved file shows zero semantic change).

**Step 3 - interface and dispatcher.**
- `plugins/interfaces/switch.py`: add non-abstract `roce()` default returning
  False (with docstring: operation values, defaults).
- `plugins/dispatchers/switch.py`: add `roce()` passthrough with
  try/except -> log + False; same shape as `modify()`.
- Acceptance: `isinstance(JuniperSwitchPlugin(), SwitchPlugin)` still true
  without override; external-site plugin instantiates (guard: do NOT make it
  abstract).

**Step 4 - parser.**
- Append `--roce` (store_true) and `--roce-action` (choices
  install/uninstall/configure/remove), plus `--sw`, `--sw-list` (own mutually
  exclusive group), `--interfaces`; reuse `--host`, `--dry-run`.
- `main.py`: one-line gate after `parse_args`, before config load:
  `if cli_args.get("roce") and cli_args.get("action") != "mod_switch_conf":
  parser.error("--roce requires --mod-switch-conf")`.
- Acceptance: `python -m quads --help` lists them; parse vectors: bad
  `--roce-action` value -> exit 2; `--sw` + `--sw-list` -> exit 2.

**Step 5 - action branch.**
- `action_mod_switch_conf`: first line branches on `self.cli_args.get("roce")`
  into the new helper; legacy block below untouched.
- Implement the error matrix (section 3.5) with `CliException` for validation
  (exit 2), `return 0` on success, `raise CliException` when the dispatcher
  returns False.
- Never return a bool. Never let `--change/--nicN` reach the RoCE path.

**Step 6 - plugin implementation.**
- `plugins/builtin/switches/juniper.py`: `roce()` dispatch +
  `_roce_base(operation, switches, dry_run)` + `_roce_interfaces(operation,
  host, interfaces, dry_run)`; port configurator logic verbatim
  (`resolve host -> validate names -> group by switch_ip -> has_base_config()
  gate on configure -> per-port apply/remove -> continue-on-error`).
- Add explicit validation: `switch_ip`/`switch_port` present and non-empty,
  `--sw` entries sane; log offending item, mark failed, continue.
- Optional: `ROCE_NIC_VENDORS` gate on `interface.vendor`; log when skipped.
- Acceptance: dry-run performs no SSH (mock `JuniperRoCE` and assert no
  instantiation), `has_base_config()` skip, base-missing gate, per-switch
  session reuse, interface-name validation.

**Step 7 - tests.**
- New `tests/plugins/test_switch_roce.py` (+~220): port the valuable cases
  (idempotent skip, base-required, per-switch session reuse, name validation,
  dry-run, continue-on-error, multi-switch partial failure: switch A fails to
  connect, switch B still applied and result is False).
- Failure injection by command identity (raise on `sendline` argument
  `"commit"`), never by `2 + len(CMDS)` call-count arithmetic.
- CLI wiring in `tests/cli/`: one parametrized case per error-matrix row
  (assert exit 0/1/2), happy path per op asserting dispatcher args, and a
  regression test asserting the old `--change/--nicN` invocation is unchanged.
- Delete `tests/tools/test_roce.py`.

**Step 8 - docs.**
- Rewrite `docs/quads-roce-setup.md` for the `quads` CLI surface; add a
  deprecation note mapping each old standalone command to its replacement
  (e.g. `python -m quads.tools.roce --install-roce --sw X` -> `quads
  --mod-switch-conf --roce --roce-action install --sw X`).
- Update README (`--mod-switch-conf` section) and the `--help`-visible help
  strings so they match.
- Fix the commit message: it claims "verify" - correct to the four real
  operations.

**Guard rails (the diff must stay inside these):**

Allowed:
- `src/quads/cli/parser.py` (additive args)
- `src/quads/cli/main.py` (one-line gate)
- `src/quads/cli/cli.py` (branch only, legacy block untouched)
- `src/quads/plugins/interfaces/switch.py` (non-abstract default method)
- `src/quads/plugins/dispatchers/switch.py` (passthrough)
- `src/quads/plugins/builtin/switches/juniper.py` (implementation)
- `src/quads/plugins/builtin/roce/` (new, moved lib)
- `tests/plugins/test_switch_roce.py`, `tests/cli/` additions
- `docs/quads-roce-setup.md`, `README.md`
- Deletions: `src/quads/tools/roce.py`, `src/quads/tools/external/juniper_roce.py`
  (moved), `tests/tools/test_roce.py`

Forbidden (scope creep / 3.0 risk):
- `server/models.py`, `migrations/` (no schema)
- `plugins/discovery.py`, `server/app.py` (no new category/wiring)
- `plugins/builtin/dayzero/`, `tools/notify.py` (no dayzero runtime)
- `conf/plugins.yml` structural change (config additions only if asked)
- Keeping `tools/roce.py` as a shim
- Touching the legacy `--change/--nicN` behavior

**Final verification checklist:**
1. `pytest -q tests/plugins/test_switch_roce.py tests/plugins/test_switch_juniper.py tests/cli/test_quads.py tests/api/test_schedules.py` green.
2. `black --check` on changed files; `flake8` clean.
3. `python -m quads --mod-switch-conf --roce --roce-action configure --host h --interfaces em1 --dry-run` performs no SSH.
4. Existing `quads --mod-switch-conf --host h --change --nic1 <vlan>` behaves identically (regression test).
5. `git diff --stat $(git merge-base gerrit/development HEAD)` matches the allowed list exactly.

---

## 8. Sources (v2)

- PS3 ref `refs/gerrit/1243988/3` (commit `b86c38b` on `7b26bcb`); feature files
  as listed above.
- `cli/parser.py:441-446,58-65,66-71,130-134,936-939`; `cli/cli.py:340-351`;
  `cli/main.py:57-84`; `plugins/dispatchers/base.py:61-62`;
  `plugins/dispatchers/switch.py:16-27`; `plugins/interfaces/switch.py`;
  `plugins/builtin/switches/juniper.py`; `plugins/manager.py:44-53`;
  `plugins/discovery.py:12-21,72-105`; `setup.cfg:23,31-33`;
  `server/models.py:556-566`; `tools/lshw2meta.py:63-66`;
  `tools/notify.py:242-243`; `docs/quads-plugins.md:661-663`; `README.md`;
  `conf/plugins.yml`.
- Round-2 verification runs: `git merge-base --is-ancestor 7b26bcb
  gerrit/development` (true); `git diff gerrit/development
  refs/gerrit/1243988/3` (4 files, +1284); argparse nested-group
  `ValueError` reproduced on Python 3.14.
