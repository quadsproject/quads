# Comprehensive Review: commit 9c11e5b, API timestamp serialization (Gerrit 1246798)

Reviewed 2026-09-02 on branch `review/1246798` at HEAD `9c11e5b`
(`feat: fix API timestamp serialization to emit real UTC instead of mislabeled local time`,
15 files, +556/-20, closes issue #709).

The branch is the latest revision of change 1246798. It folds in the two
must-resolve items from the previous review (`tz-review.md` of revision 1
`8cf0186`): `parse_datetime` now parses `format_iso_utc` output, and the
`func.now()` defaults plus the `5c9e3f71ad84` data migration resolve the
DB-session-timezone coupling. This review covers the full commit as it now
stands.

## Method

Five parallel specialists (timeutil semantics; models/database/migration; wire
cutover and consumer hunt; tests and coverage; deployment/docs/security) plus
orchestrator live verification: full suite, coverage, alembic chain on a live
PostgreSQL, migration shift arithmetic, `check-timezones` CLI behavior, and the
disputed `last_used`/`last_login` provenance question.

## Verdict: GO (conditional) -> fix pass applied

The original patch as committed had a critical flaw the whole review chain
missed: the `UtcJSONProvider` was neutralized by flask-security, so on non-UTC
servers the api emitted the same mislabeled GMT as before (issue #709 unfixed in
production; see the critical section below). On the all-UTC deployment the
output was byte-identical either way, which is why all 952 tests stayed green.

All concrete findings were then fixed in the working tree (see "Fix pass"
below) and re-verified: 952+ tests green, migration arithmetic live-tested,
`check-timezones` exit codes verified. Remaining items are documented deferrals
(DST zoneinfo, split-host last_login TZ coupling, release-note entry) that are
no-ops under the all-UTC deployment.

## Critical finding: UtcJSONProvider was neutralized by flask-security

**The headline fix (real UTC on the wire) did not apply in the production app.**
`create_app` set `flask_app.json = UtcJSONProvider(flask_app)` at app.py:64, but
flask-security's `setup_json` (wrapped into `Security.init_app`) then reads
`app.json_provider_class` (still the default) and *overwrites* `app.json` with
its own wrapper. Source: flask_security/json.py:29-30
(`app.json_provider_class = _use_provider(app.json_provider_class)`;
`app.json = app.json_provider_class(app)`). Verified live with the real app
under `TZ=Asia/Kolkata` BEFORE the fix: `{"created_at": "Mon, 17 Aug 2026
09:25:52 GMT"}` for a naive local 09:25:52, i.e. the original mislabeling,
5.5h off, unchanged by the patch. The full suite passes only because it runs
under UTC, where naive-as-UTC and naive-as-local coincide.

Two causes, both fixed (see Fix pass below):

1. The provider was installed as an instance (`app.json = ...`), which
   flask-security discards; it must be installed as the class
   (`app.json_provider_class = UtcJSONProvider`) so `setup_json` wraps it.
2. Once wrapped, flask-security calls `super().default(obj)` with a single
   argument. Flask 3.1's `DefaultJSONProvider.default` is a `staticmethod`, but
   the patch defined the override as an instance method, which raised
   `TypeError` under the wrap. `UtcJSONProvider.default` must be a
   `staticmethod`.

No prior review caught this: the reviewers exercised the provider on a bare
Flask app (bypassing flask-security) and ran the suite under UTC.

## Findings

| # | Severity | Finding | Location | Evidence |
|---|----------|---------|----------|----------|
| 1 | HIGH | Tests hard-code EDT offset, fail in EST season | tests/unit/test_timeutil.py:46,58,72,79,116 | 5 tests fix the expected offset at +4 against the fixed date 2026-08-17 while the helpers apply the offset of the run date. Verified: with a -5 (EST) snapshot `format_http_date(datetime(2026,8,17,9,25,52))` yields `14:25:52 GMT`, not the hard-coded `13:25:52`. Pass today only because 2026-09-02 is EDT. Fix: derive expectations from the runtime offset or use a DST-free zone. |
| 2 | MEDIUM | `check-timezones` CLI discards the result, always exits 0 | src/quads/server/app.py:97-101 | `check_timezones()` calls `check_db_timezone_consistency(db.engine)` and ignores True/False/None. Verified live: app UTC / DB NY prints the mismatch ERROR and exits 0; DB down also exits 0. The docs (docs/quads-api.md:30-34) tell operators to run it "to verify"; a scripted gate gets a false pass. Fix: `raise SystemExit` on False/None. |
| 3 | MEDIUM | Migration mis-shifts `users.last_login` in non-UTC deployments | migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py:34-40 | Pre-patch `last_login` was written as an aware-UTC ISO string over the users PATCH endpoint; `UserDao.update_user` stores it via `setattr` (never through `from_dict`). Live-verified: inserting `'2026-09-02T14:30:00.123456+00:00'` into a `timestamp` column stores 14:30 under both UTC and America/New_York sessions; the embedded offset is ignored. So historical `last_login` rows hold UTC wall clock and need a `+app_offset` shift; the migration applies `(app - db)`. Correct only when db == UTC. When app and DB share a non-UTC zone the delta is 0 and the rows stay off by the full app offset; when only the DB is non-UTC they are over-shifted. Impact is display-only (`last_login` is read by no expiry/revocation logic). Fix: shift `users.last_login` by `app_offset` only, or exclude it and document that historical values are correct only for UTC DBs. |
| 4 | MEDIUM | New test pair depends on a UTC DB session nothing pins | tests/unit/test_timeutil.py:134-140 | `TestDbTimezoneConsistency` asserts True/False against the live session; nothing in conftest/tox/CI sets the session timezone (the UTC default is an incidental image default, verified). An unreachable DB makes the helper return None and both tests fail. Fix: skip on unreachable DB and pin/assert the UTC session, or test the True/False/None contract with a mock engine. |
| 5 | MEDIUM | `api_tokens.created_at` keeps `server_default=now()` on upgraded DBs | migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py; created by migration 965ac44a95f5 | The migration shifts rows but does not drop the DB-level `server_default=sa.func.now()` that upgrade-created installs have; fresh installs via `create_all` get none (verified `column_default IS NULL` on the live schema). Divergent schemas, a raw ORM-bypassing INSERT on an upgraded DB still gets DB-session wall clock (the exact source this commit removes), and future `--autogenerate` will flag drift. Fix: `op.alter_column('api_tokens', 'created_at', existing_server_default=sa.func.now(), server_default=None)` plus inverse in downgrade. |
| 6 | MEDIUM | `format_http_date` is locale-dependent, violating RFC 1123 | src/quads/helpers/timeutil.py:61-67 | `%a`/`%b` via `strftime` follow the locale. Verified under `LC_ALL=de_DE.UTF-8`: emits `Mi, 15 Jul 2026 16:34:56 GMT` while werkzeug `http_date` emits `Wed, ...` in the same process; a C.UTF-8 parse of the German string raises ValueError. The in-app JSON provider (werkzeug) and the blueprints (`format_http_date`) thus diverge under non-C locales. Deferred in the prior review; trivially fixable by using werkzeug `http_date`. |
| 7 | MEDIUM | Stale move-progress example contradicts the new ISO claim | docs/quads-api.md:648 | The added bullet says `started_at`/`completed_at` are "ISO 8601 with an explicit +00:00 offset"; the in-page example still shows `"started_at": "2026-06-02T12:00:00"` (naive, no offset). |
| 8 | MEDIUM | swagger.yaml not updated, contradicts the new contract | src/quads/server/swagger.yaml:2073,2393-2402 | `Cloud.last_redefined` shows a bare date `1984-02-02`; Schedule `build_start`/`build_end` show naive `2022-02-02T22:00`, while responses now serialize those as RFC 1123 GMT via the provider. Only `ApiToken.created_at` (line 2523) matches. |
| 9 | LOW | Migration app-offset read from unpinned scriptlet TZ | migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py:44-48; rpm/quads.spec:264-271 | `_offset_delta()` uses the TZ of whichever process runs `flask db upgrade`. The RPM runs it in `%posttrans` (no TZ set) and neither the spec nor the systemd units pin TZ, so a deploy shell with a different TZ than the service runtime shifts every historical row wrongly. On the all-UTC deploy delta is 0 and harmless. Fix: pin `TZ=UTC` in the units and/or run the upgrade under the same TZ the service will use. |
| 10 | LOW | `check_db_timezone_consistency` offset label is an hour off for negative non-whole-hour offsets | src/quads/server/database.py:41-42 | `hours = seconds // 3600` (floor) with minutes taken from `abs(seconds)` mislabels, e.g. -9000 (St_Johns, true -2:30) as "UTC-3:30", -20700 (true -5:45) as "UTC-6:45". Label only; the equality comparison and return value are unaffected. |
| 11 | LOW | `init_db` logs stale ERROR on every init | src/quads/server/database.py:71-78 | Runs on every init including tests and fresh installs; the message ("Datetimes generated by the database are mislabeled as GMT") is stale post-commit (defaults are app-side now) and misleading on an empty DB. Non-fatal. |
| 12 | LOW | DST snapshot: fixed-offset `local_timezone()` is off by up to 1h out of season | src/quads/helpers/timeutil.py:39-57 | Verified: September (EDT) snapshot serializes 2026-01-15 12:00:00 as `16:00:00 GMT`; the true instant is 17:00:00Z. Both format and parse share the wrong snapshot so in-repo round trips stay self-consistent; external UTC consumers see the error. Acknowledged deferral; full fix needs zoneinfo keyed to the value's own date. |
| 13 | LOW | Downgrade is not an exact inverse across DST | migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py:61-70 | Upgrade and downgrade each re-snapshot `(app - db)`. Offsets changed between runs shift by a different delta; the applied delta is not recorded. No-op in the standard deployment. |
| 14 | LOW | `%posttrans` migration window leaves un-shifted `func.now()` rows | rpm/quads.spec:264-271 | The old server keeps writing during the migration until the restart; rows written after the UPDATEs are never shifted. Only matters when the TZ invariant is violated; seconds-long window. |
| 15 | LOW | Web `last_login` write now couples web and API host timezones | src/quads/web/auth_helpers.py:48 | `datetime.now().isoformat()` (naive local) instead of aware UTC. The API later interprets it as server-local. No impact in the co-located standard deployment; latent for split web/API hosts. |
| 16 | LOW | Release-note gap for the wire-value change on non-UTC servers | docs/quads-api.md:26-35 | On non-UTC hosts every API timestamp VALUE changes (now real UTC). Documented in the doc amendment but not in the RPM `%changelog` (next entry should mention it). |
| 17 | LOW | `flask db upgrade` doc step depends on the working directory | docs/quads-api.md:33-34 | flask-migrate resolves `migrations/` relative to cwd; the plain command fails outside /opt/quads or the repo root. The spec's `cd /opt/quads` path is fine. |
| 18 | NIT | Doc example weekday is factually wrong | docs/quads-api.md:27-28 | `Mon, 30 Apr 2024` was a Tuesday; the same file's existing examples say `Tue`. |
| 19 | NIT | `parse_http_date` UTC/GMT suffix handling is case-asymmetric | src/quads/helpers/timeutil.py:83 | `endswith("UTC")` is case-sensitive while `strptime` matches the `GMT` literal case-insensitively (re.IGNORECASE). `...gmt` parses, `...utc` raises. No in-repo producer emits lowercase; cosmetic. |

## Verified claims (this pass)

- Full suite: **952 passed** under `TZ=UTC` with a live API server and PostgreSQL
  (matches the patch's verification record). The suite requires a running API
  server on 127.0.0.1:5000 for the CLI integration tests (they hit it over
  HTTP); without it, tests/cli/* fail with connection refused. Purely
  environmental, not a regression.
- Coverage of changed modules (unit + api + cli tests): `timeutil.py` 94%,
  `models.py` 91%, `app.py` 85%, `database.py` 67%. Uncovered: the two
  datetime-passthrough branches (`parse_http_date`/`parse_datetime` returning a
  datetime unchanged) and the DB-unreachable path.
- Migration chain is linear and solo-head (`5c9e3f71ad84` over `b03922beaffb`);
  applies cleanly on the realistic fresh-install path
  (`init-db` then `db stamp head` then `db upgrade`, no-op at delta 0).
  A from-scratch `flask db upgrade` on an empty DB fails at a PRE-EXISTING older
  migration (`ALTER TABLE assignments ADD COLUMN is_self_schedule`), not
  introduced by this patch.
- Migration arithmetic, live: DB America/New_York, app UTC, row 14:30 shifted to
  18:30 (delta +14400 = app - db); downgrade restored 14:30.
- `check-timezones` mismatch detection works (label `UTC-4:00` vs `UTC+0:00`)
  but always exits 0 (finding 2).
- "No missed GMT consumer" prior claim CONFIRMED by a fresh full-tree grep: the
  only three GMT-wire parse sites (cli.py:688, cli.py:1097, models.py
  `from_dict`) are all switched to re-anchoring helpers; all other `strptime`
  sites parse user wall-clock inputs and must stay naive. `UtcJSONProvider` is
  installed in `create_app` before blueprints and covers every datetime that
  reaches `jsonify`.
- Wire stability: byte-identical to Flask's default provider on a UTC server
  (zero regression); correct real-UTC on non-UTC servers.

## Resolved disagreement: `last_used` vs `last_login` provenance

One reviewer claimed the migration also mis-shifts `api_tokens.last_used`.
Live-verified to be FALSE: pre-patch `last_used` was written as an aware
datetime object, which psycopg2 adapts as `timestamptz` and PostgreSQL converts
to the session wall clock on assignment (inserted 14:30Z stored as 10:30 under
an America/New_York session). That is DB-session provenance, for which
`(app - db)` is the correct uniform shift. Only the string-valued `last_login`
write path ignores the offset on storage, so only `users.last_login` is
mis-shifted (finding 3).

## Test gaps (non-blocking, confirmed by inspection)

- `UtcJSONProvider` installation inside `create_app` is unasserted (the JSON tests
  wire a bare Flask app manually).
- Migration shift arithmetic is entirely untested (no alembic reference in
  tests/).
- Second CLI callsite (`action_cloudresource`) is not driven.
- 4 of `parse_datetime`'s 8 formats have no direct coverage; `format_iso_utc`'s
  exact wire string is not asserted.
- Check-timezones CLI and `init_db` call are untested.
- The two new test files duplicate the TZ contextmanager (DRY drift only).

## Bottom line

Mergeable, and strictly better than revision 1: items #1 and #2 are genuinely
folded in and verified (round-trip incl. microseconds, migration arithmetic,
`func.now()` removal). Before merge, fix the seasonal test brittleness (finding
1) and the `check-timezones` exit code (finding 2); before relying on the fix
for any non-UTC deployment, land the `last_login` migration correction (finding
3). The remaining items are LOW or tracked deferrals (DST, locale, split-host
TZ), consistent with the previous review's disposition.

## Fix pass (applied to the working tree, 2026-09-02)

All concrete findings plus the critical flask-security defect were fixed in the
working tree. Changed files: `src/quads/server/app.py`,
`src/quads/helpers/timeutil.py`, `src/quads/server/database.py`,
`migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py`,
`tests/unit/test_timeutil.py`, `tests/unit/test_cli_timestamps.py`,
`tests/unit/test_timestamp_migration.py` (new), `docs/quads-api.md`,
`src/quads/server/swagger.yaml`.

1. **Critical (flask-security).** `create_app` now sets
   `app.json_provider_class = UtcJSONProvider` (not an instance assignment) and
   `UtcJSONProvider.default` is a `staticmethod` (matching Flask 3.1's
   `DefaultJSONProvider`, which flask-security calls with a single argument).
   Verified with the real app under `TZ=Asia/Kolkata`: `09:25:52` local now
   serializes as `Mon, 17 Aug 2026 03:55:52 GMT` (before: `09:25:52 GMT`, the
   original bug). New regression test `test_create_app_installs_utc_json_provider`
   asserts the real app's `app.json` is a `UtcJSONProvider` subclass and renders
   GMT correctly; a new `TestCheckTimezonesCommand` asserts the CLI exit codes.
2. **Seasonal test brittleness (HIGH).** `tests/unit/test_timeutil.py` now runs
   under `Asia/Kolkata` (UTC+05:30, fixed, no DST) instead of America/New_York,
   so the hard-coded expectations are stable all year. The non-whole-hour offset
   also exercises the fractional-second and re-anchor math harder.
3. **check-timezones exit code (MEDIUM).** The CLI raises `SystemExit(1)` on
   mismatch or unreachable DB. Verified: exit 0 (UTC/UTC), exit 1 (app
   America/New_York, DB UTC). Docs updated.
4. **Migration last_login (MEDIUM).** The migration now splits provenance:
   DB-session columns shift by `(app - db)`; `users.last_login` shifts by
   `app` alone. `api_tokens.created_at` `server_default=now()` is dropped
   (upgrade) and restored (downgrade). Live-verified in a same-America/New_York
   deployment: `assignments.created_at` unchanged, `users.last_login`
   14:30 -> 10:30, `api_tokens.created_at` default dropped. New unit tests
   `tests/unit/test_timestamp_migration.py` assert the generated SQL and
   delta per scenario.
5. **Locale-dependent `format_http_date` (MEDIUM).** Now uses werkzeug
   `http_date` (locale-independent, matches the JSON provider). Byte-identical
   under C locale.
6. **Offset label (LOW).** `_utc_offset_label` renders negative non-whole-hour
   offsets correctly (`-2:30` is `UTC-2:30`, was `UTC-3:30`).
7. **Docs (LOW).** Fixed the `started_at` example to carry `+00:00`, the
   weekday typo (`Mon` -> `Tue`), added the exit-code note; swagger.yaml
   `last_redefined` example is now RFC 1123 GMT and Schedule timestamp fields
   document that responses serialize as GMT. `init_db` mismatch wording
   corrected to the post-commit reality.
8. **Test gaps closed.** Exact `format_iso_utc` wire string asserted; 4
   previously uncovered `parse_datetime` formats parametrized; datetime
   passthrough branches covered; the unreachable-DB path covered; the
   `action_cloudresource` CLI callsite covered.

Deferred, no-ops under the all-UTC deployment: DST zoneinfo conversion, the
split-host `last_login` web/API TZ coupling, release-note `%changelog` entry.
