# Second Review: timestamp/timezone patchset (Gerrit 1246798, issue #709)

Reviewed 2026-09-02 on branch `review/1246798`.

Scope: the union that would actually ship = committed `9c11e5b`
(`feat: fix API timestamp serialization ...`) plus the uncommitted local fix pass
(9 files). Net change vs base `5df013f`: 17 files.

Method: 8 independent subagents (5 expert, 3 contra), each verifying live against a
running PostgreSQL and the real Flask app (not a bare app), plus orchestrator
adjudication of the two cross-agent conflicts. Environment: Python 3.14.7,
Flask 3.1.1, flask-security present, DB session TZ = UTC.

## Bottom line

1. The core #709 fix is correct and finalized: `UtcJSONProvider` + `timeutil`
   helpers + consumer re-anchoring + app-side (`datetime.now`) column defaults.
   Ship it.
2. The alembic DATA migration (`5c9e3f71ad84`) is NOT needed on the supported
   all-UTC deployment (pure no-op) and is UNSAFE as written on the non-UTC
   deployments it targets. Recommendation: drop the data-shift, keep only a
   minimal schema-only migration for the `api_tokens.created_at` server_default
   drop, and enforce the all-UTC invariant.
3. A short list of doc/swagger/DRY/nit cleanups applies regardless of the option
   chosen.

## Is a migration really needed? (direct answer)

No, not for the deployment actually run.

* All-UTC deployment (standard, confirmed live): historical rows are already
  correct under the new "naive == app-local" reading (UTC wall clock read as
  UTC). The data-shift re-anchors nothing. No-op.
* Non-UTC deployment (the only case where it acts): it corrupts. See CRITICAL-1.
* The #709 wire bug is fully fixed by the JSON-provider slice alone, independent
  of the migration. The migration only touches historical data.

The single useful universal action inside the migration is
`ALTER TABLE api_tokens DROP server_default` (removes the last DB-session
timestamp generator on upgraded DBs). That is a schema fix and should be a small
schema-only migration, not the data-shift machine.

## Verdict matrix

| Agent | Dimension | Verdict |
|---|---|---|
| E1 | JSON provider / flask-security | GO (fix genuine) |
| C1 | attack the fix | GO (could not break it) |
| E2 | migration correctness | GO (logic correct, live-verified) |
| C2 | migration data-safety | NO-GO for non-UTC (unpinned-TZ corruption) |
| E3 | wiring + consumer hunt | GO (no missed consumer) |
| E4 | tests / coverage | GO-conditional (100% on new code) |
| E5 | docs / swagger / deploy | GO-conditional (swagger + release-note gaps) |
| C3 | strategy / SOLID | SHIP MINIMAL |

## Recommendation: what to ship

Option A (recommended): ship minimal, enforce UTC.
* Keep: `UtcJSONProvider`, `timeutil`, consumer re-anchoring, `models.py`
  app-side defaults, docs.
* Drop: the data-shift migration and `tests/unit/test_timestamp_migration.py`.
* Keep as a minimal schema-only migration: the `api_tokens.created_at`
  server_default drop (idempotent, conditional on the default actually existing;
  downgrade must not unconditionally re-add `now()`).
* Enforce the invariant: pin `TZ=UTC` in the systemd units and the `%posttrans`
  upgrade step, and make `check-timezones` a hard gate in `%posttrans` (it
  already exits non-zero). Tighten the docs from "same timezone" to "both UTC".
* Net effect: fixes #709, removes the only production-data-mutation risk, and
  erases the DST correctness gap (UTC has no DST).

Option B: rework the migration to be safe (only if non-UTC deployments with
existing data are a real requirement). Hard preconditions from C2: pin `TZ`
consistently; gate `upgrade()` on `check_db_timezone_consistency` (abort on
mismatch); persist the applied delta so downgrade is an exact inverse; per-row
`zoneinfo` conversion for DST; fix the downgrade default-restore asymmetry; stop
the service across the upgrade window.

Option C: ship as-is. Not recommended. Correct only if TZ happens to be aligned
at deploy time, which nothing enforces.

## Findings (deduped, severity-ranked)

Severity note: CRITICAL/HIGH items below apply to non-UTC deployments. On the
supported all-UTC deployment they are no-ops. That conditionality is the whole
argument for Option A.

| # | Sev | Finding | file:line | Status | Fix |
|---|-----|---------|-----------|--------|-----|
| 1 | CRITICAL | Migration shift magnitude comes from the unpinned ambient TZ of whatever process runs `flask db upgrade`; if it differs from the service TZ, every historical row is shifted wrongly and silently. No gate, no recorded delta, so it is unrecoverable. | migration `_app_offset()` :61-63, :86-94; rpm/quads.spec:264-269; systemd/quads-server.service | CONFIRMED live (co-located NY services, UTC deploy shell -> +4h on all historical rows). TZ pinned nowhere (verified). | Option A (drop) or Option B preconditions. |
| 2 | HIGH | Migration shifts unconditionally; no consistency gate. `check-timezones` is a separate manual step, never called by the migration or `%posttrans`. | migration :86-94; rpm/quads.spec:264-269; app.py:97-101 | CONFIRMED | Gate on `check_db_timezone_consistency`, or drop. |
| 3 | HIGH | Corruption is unrecoverable: applied delta is never persisted; `downgrade()` re-derives from the current environment. | migration :97-105 | CONFIRMED | Persist the delta, or drop. |
| 4 | MED | DST cross-season: one deploy-time scalar applied to all rows; runtime re-anchors per request with a different-season offset. Up to 1h off. | migration :62,:92; timeutil.py:41-59,113-119 | CONFIRMED live | Per-row `zoneinfo`, or enforce UTC (no DST). |
| 5 | MED | Downgrade re-adds `func.now()` a fresh install never had, reintroducing DB-session default + autogenerate drift. Upgrade `existing_server_default=func.now()` is also wrong on fresh installs. | migration :75-83,:105 | CONFIRMED live (fresh default is None) | Make drop/restore conditional on the actual default. |
| 6 | MED | No %changelog / release-note that API timestamp VALUES change on non-UTC hosts. | rpm/quads.spec (untouched) | CONFIRMED | Add a %changelog stanza + deploy steps. |
| 7 | MED | swagger stale: `Host.last_build` (x2) and `User.confirmed_at` still bare-date/naive; they now serialize as RFC 1123 GMT. | swagger.yaml:2256,2313,2507 | CONFIRMED | Update examples to RFC 1123 GMT. |
| 8 | MED | swagger missing the move-progress schema (`started_at`/`completed_at`, ISO +00:00): no path, no schema. | swagger.yaml (absent) | CONFIRMED | Add the schema with ISO +00:00 examples. |
| 9 | LOW | flask-security fragility: the fix works only because `setup_json` rebuilds `app.json`; setting `json_provider_class` alone does not. If flask-security is removed/reconfigured, #709 silently regresses. | app.py:73; flask_security core:1909 | CONFIRMED | Assert `app.json_provider_class` is a `UtcJSONProvider` subclass after `security.init_app`. |
| 10 | LOW | migration window: the old app keeps writing between the UPDATE and the restart; those rows are never shifted. | rpm/quads.spec:264-269 | CONFIRMED (non-UTC only) | Stop the service before upgrade, or drop. |
| 11 | LOW | `clouds.last_redefined` residual: never-redefined rows keep DB-session wall clock and feed `cloud_reservation_lock` release math. Excluding it from the migration is the right call; residual is non-UTC only. | migration :36-39; cli.py:688-692 | CONFIRMED | Document; no-op on all-UTC. |
| 12 | LOW | Dropping `created_at` server_default risks NULL for any ORM-bypassing insert (external tooling / bulk load / partial restore). | migration :75-79; models.py:370 | PLAUSIBLE (no in-repo raw INSERT) | Keep a default or document the ORM-only invariant. |
| 13 | LOW | `app.py:40` `UtcJSONProvider.default` fallback branch untested. | app.py:40 | CONFIRMED | One test serializing a non-datetime (date/Decimal) through the provider. |
| 14 | LOW | migration test is mock-only (`_FakeOp`/`_FakeConn`); SQL validity vs Postgres never exercised in-suite. | test_timestamp_migration.py:30-88 | CONFIRMED | If kept, add a real-engine test; if Option A, the file is removed. |
| 15 | LOW | True/False tz tests are coupled to a live UTC DB session nothing pins. | test_timeutil.py:171-177,199-202 | CONFIRMED | Mock the engine, or skipif DB down. |
| 16 | LOW | doc `db upgrade` step omits its cwd requirement (needs `/opt/quads`). The fix-pass "fixed" note is not in the tree. | docs/quads-api.md:35 | CONFIRMED | Note "run from /opt/quads". |
| 17 | LOW/DRY | Duplicated TZ contextmanager across test files; offset math duplicated between database.py and the migration. | test_timeutil.py:28-41 vs test_cli_timestamps.py:26-38; database.py:11-15 vs migration | CONFIRMED | Hoist to conftest / centralize in timeutil. |
| 18 | NIT | unicode arrow in a docstring (claude.md: no unicode in code). | timeutil.py:110 | CONFIRMED | Replace with `->`. |
| 19 | NIT | `app.py` inlines `http_date(ensure_utc(o))`, a byte-for-byte copy of `format_http_date`. | app.py:39 | CONFIRMED | `return format_http_date(o)`. |
| 20 | NIT | `parse_datetime("...gmt")` raises while `parse_http_date("...gmt")` accepts it (case-asymmetry). | timeutil.py:90-92,121 | CONFIRMED | Normalize case in both. |
| 21 | NIT | swagger weekday typo `Mon, 19 May 2026` (a Tuesday). | swagger.yaml:2076,2530 | CONFIRMED | `Tue, 19 May 2026`. |
| 22 | NIT | `check_db_timezone_consistency` INFO branch prints raw `+Nmin` while the ERROR branch uses the nice `UTC+/-H:MM` label. | database.py:39-42 vs 48-55 | CONFIRMED | Use `_utc_offset_label` on both. |
| 23 | NIT | Scope creep: `dayzero.py` `PermissionError`->`OSError` + reflow, unrelated to #709, committed in 9c11e5b. Flagged in tz-review.md, still present. | dayzero.py:19,23-24 | CONFIRMED | Split into its own change. |

## Confirmed correct (do not touch)

* The flask-security fix. Both halves are load-bearing: `json_provider_class`
  install AND `default` as a staticmethod (instance-method 500s under the wrap).
  The regression test is genuine: it runs through the real `create_app` +
  flask-security and fails on the old code. (E1, C1, reproduced independently.)
* Migration provenance classification. `api_tokens.last_used` is DB-session
  (aware object, session-converted); `users.last_login` is UTC wall clock
  (aware-UTC string via setattr, offset ignored on storage). Both contra and
  expert verified this live. The "mixed provenance" and "last_used is a string"
  concerns are refuted. (E2, C2.)
* No missed wire consumer. Every GMT/ISO consumer re-anchors or is user-input
  that must stay naive; the DB-side `json_build_object` path
  (`simple_table_generator`/`hosts_range`) correctly bypasses the provider. (E3.)
* Seasonal test brittleness is fixed (suite runs under Asia/Kolkata, DST-free,
  hard-coded dates, no run-date dependency). (E4.)
* Coverage does not drop (claude.md hard rule): timeutil 100%, migration 100%,
  new server functions covered; no previously-covered line regressed. (E4.)
* `func`/`timezone` imports cleanly removed; `check-timezones` exit codes 0/1/1
  correct; the negative non-whole-hour offset label is fixed. (E3.)
* No emdash in the docs; Black-clean at line-length 119. (E5, E4.)

## Adjudicated disagreements

1. `web/auth_helpers.py:48` provenance (E2 vs E5). Not a real conflict, a version
   mismatch. The patchset changed the line from `datetime.now(timezone.utc)`
   (base, aware-UTC) to `datetime.now()` (naive local). Historical rows the
   migration shifts were written by the base code (aware-UTC -> UTC wall clock),
   so the app-offset-alone shift is correct. Future rows are naive-local, which
   is consistent with the new invariant. The only residual is split web/API-host
   TZ (LOW). Verified by `git diff`.
2. Migration correctness (E2 GO) vs data-safety (C2 NO-GO). Both are right and
   complementary. The arithmetic is correct when the offsets are derived
   correctly (E2, controlled TZ). In real deployment the app offset is derived
   from an unpinned ambient TZ that will often be wrong, with no gate (C2,
   CRITICAL-1). The logic is sound; the operational safety is not.

## Trivial fixes worth doing regardless of option

* `timeutil.py:110`: replace the unicode arrow with `->` (claude.md rule).
* `app.py:39`: call `format_http_date(o)` instead of re-inlining it.
* Add the flask-security guard assert in `create_app` (finding 9).
* Split the `dayzero.py` churn (finding 23) into its own change.

## Not verifiable in this environment

* The "952 full-suite passed" claim: the integration conftests call
  `drop_all()` + `init_db()`, and the test URI resolves to the prod `quads` DB,
  so running them safely needs a dedicated test database. The tz subset
  (34 tests) and full `tests/unit` (121 tests) are green here.

## Implementation: Option A applied (2026-09-02)

Option A was implemented in the working tree. Summary of the change set (net vs
base `5df013f`):

Data migration (dropped the data-shift, kept a minimal schema fix):
* Deleted `migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py`
  (the data-shift + split-provenance migration).
* Added `migrations/versions/5c9e3f71ad84_drop_api_token_created_at_server_default.py`,
  same revision id and down_revision, schema-only: drops the residual
  `api_tokens.created_at` server default on upgrade, restores it on downgrade.
* Rewrote `tests/unit/test_timestamp_migration.py` to assert the new schema ops.

Enforce the all-UTC invariant:
* `systemd/quads-server.service`, `systemd/quads-web.service`: `Environment="TZ=UTC"`.
* `systemd/quads-db.service`: `Environment=TZ=UTC` (session TZ is authoritative in
  `postgresql.conf` and verified by `check-timezones`; see the note below).
* `rpm/quads.spec` `%posttrans`: `TZ=UTC` on `db upgrade`, plus a `check-timezones`
  gate that warns loudly on a non-UTC mismatch; added a `%changelog` entry.
* `docs/quads-api.md`: invariant tightened from "same timezone" to "both UTC",
  removed the stale data-migration re-anchor claim, added the `/opt/quads` cwd note.

Trivial fixes carried in this pass:
* `src/quads/helpers/timeutil.py`: replaced the unicode arrow with `->`; updated
  the module docstring to the UTC invariant.
* `src/quads/server/app.py`: `UtcJSONProvider.default` now calls
  `format_http_date` (removes the inline duplicate); added `_ensure_utc_json_provider`
  which fails fast in `create_app` if flask-security ever stops installing the
  provider (guards issue #709 against silent regression).
* `src/quads/server/database.py`: removed the stale "shipped migration" wording;
  the match/INFO log now uses `_utc_offset_label` like the mismatch/ERROR log.
* `src/quads/server/swagger.yaml`: fixed the `Mon` -> `Tue` weekday typo (19 May 2026).
* `src/quads/plugins/dispatchers/dayzero.py`: broadened the log-handler
  exception from `PermissionError` to `OSError` (kept in this change by request;
  matches the committed `9c11e5b`).

Verification (all green):
* Tests: tz subset 31 passed; full `tests/unit` 118 passed. The lower counts vs
  the pre-change 34/121 are exactly the removed data-shift tests (7 -> 2) plus 2
  new provider-guard tests.
* Coverage (no decrease): `timeutil.py` 100%, `app.py` 83% (guard fully covered;
  the single uncovered provider line is the pre-existing `super().default()`
  fallback), `database.py` check function fully covered, new migration exercised
  by its tests.
* Black (line-length 119) and flake8 clean on all changed files. `dayzero.py`
  equals base (base itself is not black-119-clean; unchanged by this patch).
* Live: `create_app` under `TZ=Asia/Kolkata` serializes `09:25:52` local to
  `Mon, 17 Aug 2026 03:55:52 GMT` through the flask-security-wrapped provider; the
  guard raises on a non-UTC provider. The new migration drops and restores the
  `api_tokens.created_at` default on a scratch PostgreSQL database, idempotent on
  an already-null default.

Deferred / notes:
* `Environment=TZ=UTC` on `quads-db` does not by itself set the DB session
  timezone (postgres reads `postgresql.conf`). The `check-timezones` gate DETECTS
  a non-UTC DB at deploy. For hard DB-side enforcement, set `timezone = 'UTC'` in
  `postgresql.conf` at initdb or force the session TZ from the application
  connection; either can be added if a non-UTC DB host is a real risk.
* swagger `Host.last_build` / `User.confirmed_at` examples (D3) and the missing
  move-progress schema (D4) are left as follow-ups.
* The `dayzero.py` `PermissionError` -> `OSError` change is included in this
  change per maintainer request (originally flagged as splittable scope creep).
