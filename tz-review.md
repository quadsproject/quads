# Review: commit 8cf0186 - API timestamp serialization fix (Gerrit 1246798)

Author: Gonzalo Rafuls. Fixes issue #709.

## Summary

The patch fixes a real bug: the REST API stamped naive server-local datetimes with a
"GMT" label, which is only accurate when the server runs in UTC. On non-UTC servers
every API timestamp was off by the local UTC offset. The fix serializes real UTC
(RFC 1123 GMT) via a custom Flask JSON provider plus helpers in
`src/quads/helpers/timeutil.py`, and re-anchors GMT strings back to local naive time
on the client (CLI, `Serialize.from_dict`) so `datetime.now()` arithmetic is unchanged.

## Verified evidence

- Full test suite passes: 947 passed under a consistent timezone (TZ=UTC for
  server, client and DB), including the 11 new unit tests
  (`tests/unit/test_timeutil.py`, `tests/unit/test_cli_timestamps.py`).
- New tests genuinely exercise the non-UTC path: `TZ` + `time.tzset()` forcing with
  `finally` restore, and the CLI lock-math test discriminates the bug's failure
  modes (correct ~47h vs double-shift ~51h vs sign error ~43h).
- black + flake8 clean on all 12 changed files.
- Round-trip integrity: every in-repo consumer of API timestamps either re-anchors
  (`Serialize.from_dict`) or only displays strings. No missed GMT consumer found
  (grepped `strptime`/`strftime`/`isoformat`/`GMT` across `src/`).
- Live dev server `quads2-dev.rdu2.scalelab.redhat.com` reachable and emitting
  RFC 1123 GMT, consistent with the documented UTC convention.
- Four CLI test failures seen during verification were a harness timezone
  mismatch (API server ran UTC while the client ran Europe/Dublin). They pass under
  any consistent timezone. Environment artifact, not a code defect.

## Contra-review team (4 agents, evidence-verified)

| Agent | Vote | Confidence | Key findings |
|---|---|---|---|
| CorrectnessAuditor | NO-GO | 0.62 | Pre-patch `func.now()` columns were correct on a UTC DB; post-patch they regress on mixed-TZ deployments (reproduced below). DST edge: snapshot offset only, +/-1h across seasons. Locale divergence in `format_http_date`. Confirms round-trip mechanics otherwise correct. |
| QualityScopeAuditor | GO | 0.88 | `format_iso_utc` emits microsecond ISO that the module's own parser rejects. Docs overclaim ("All timestamps RFC 1123" while moves emits ISO). Duplicate wire formatters diverge under non-C locales. dayzero scope creep. |
| TestQualityAuditor | GO | 0.85 | Tests correctly isolate process-global TZ; suite is TZ-robust (238 pass under America/New_York; the 2 failures are pre-existing harness artifacts). Gaps: `format_iso_utc` wire value never asserted, `parse_datetime` error branch and 2 of 5 formats untested, second CLI call site untested, provider wiring in `create_app` unasserted. |
| SecurityAuditor | GO | security | No access-control impact. Parse path strictly more permissive (no new 500). Token auth is hash-only; no expiry logic depends on the changed fields. Provider fallback unchanged. CLI None crash pre-existing. One medium data-integrity finding: the same `func.now()` regression. |

## The pivotal disagreement (three independent confirmations)

The `func.now()`-defaulted columns evaluate in the DB session timezone, which in
the standard deployment is `Etc/UTC` (verified live: `show timezone`). The new
`ensure_utc` interprets every naive value as server-local. Reproduced with
`TZ=America/New_York` on a value whose true instant is 14:30 UTC:

```
POST-patch  format_http_date: Mon, 17 Aug 2026 18:30:00 GMT   (4h off)
PRE-patch   werkzeug http_date: Mon, 17 Aug 2026 14:30:00 GMT  (correct)
```

Pre-patch, werkzeug treated naive datetimes as UTC, so `func.now()` columns
(`created_at` on TimestampMixin models, `ApiToken.created_at`,
`Cloud.last_redefined`) were correct on a UTC DB. Post-patch they are re-read as
server-local. On the exact population issue #709 targets (a non-UTC app against
this UTC DB), the patch fixes `datetime.now()`-written columns and regresses
`func.now()`-defaulted ones. On the current all-UTC deployment the output is
byte-identical, so nothing breaks today.

## Verdict: GO (conditional)

Mergeable. The core design is correct, the cutover is complete, the tests are real,
and there is zero regression on the current UTC deployment. But the patch's stated
contract ("real UTC regardless of server timezone", docs/quads-api.md) is not fully
delivered, so the items below must land before the fix is trusted on non-UTC hosts.

### Resolve in-commit (small, removes a latent defect)

1. `parse_datetime` cannot parse `format_iso_utc` output. `format_iso_utc`
   preserves microseconds, producing e.g. `2026-09-02T08:26:58.284052+00:00`, and
   `parse_datetime` has no `%f` format, so it raises ValueError on the module's own
   wire value. `build_start`/`build_end` are populated with full-precision
   `datetime.now()` (dao/schedule.py:380), so this realistically arms the moves
   wire. Latent today (no consumer feeds moves output into `from_dict`), but it
   breaks the module's symmetric serialize/parse contract and would crash the CLI
   via an uncaught ValueError. Fix: add `%f` formats to `parse_datetime` or strip
   microseconds in `format_iso_utc`.

### Resolve before the fix is relied on for non-UTC deployments

2. `func.now()`/DB-session-TZ coupling. Decide and document one of:
   (a) pin app and DB to one timezone in deployment (matching the container's
   `Etc/UTC`), or (b) switch `func.now()` defaults to app-side `datetime.now()`.
   Until then, `created_at` fields are wrong on non-UTC apps against the UTC DB,
   which is the exact scenario the fix claims to cover. Deployment-policy decision,
   so not a hard in-commit blocker, but it must not be silently shipped as fixed.

### Follow-ups (clear, tracked)

- DST: `local_timezone()` is a fixed snapshot offset. Cross-season datetimes
  serialize +/-1h off for absolute UTC consumers (in-repo round-trips cancel
  internally). Bounded; needs zoneinfo to fully close.
- Locale: `format_http_date` uses `strftime` with `%a`/`%b` (locale-dependent)
  while the JSON provider uses werkzeug (locale-independent). Under `de_DE` it
  emits `Mo, 17 Mai`, breaking RFC 1123 conformance and cross-locale re-parsing.
  Reuse the werkzeug/email.utils formatter.
- Docs: "All timestamps ... RFC 1123" is wrong for `moves/progress`
  (`started_at`/`completed_at` are ISO with `+00:00`). Unify the format or fix the
  doc.
- Scope creep: `dayzero.py` `PermissionError` to `OSError` plus formatting
  collapse is unrelated churn. Split it out.
- Test gaps: assert `format_iso_utc`'s wire value; exercise `parse_datetime`'s
  ValueError branch and all five formats; cover the second CLI call site
  (`action_cloudresource`); assert the `UtcJSONProvider` wiring in `create_app`.
- Data migration note: pre-upgrade `last_login`/`last_used` rows written as
  aware-UTC get re-read as local by the new serializer (correct only when the DB
  session timezone converts on write).

## Strongest arguments

For merge: the fix is correct end-to-end on the current deployment, verified green
(947 tests), genuinely non-UTC-testable, and the re-anchor math is proven by
discriminating tests.

Against merge: on mixed-TZ deployments, which are the fix's target, `func.now()`
columns go from correct (pre-patch) to wrong (post-patch) by the full server
offset, so the commit does not fully deliver "real UTC regardless of server
timezone". Three independent reviewers converged on this.

## Bottom line

Ship it, but land items 1 and 2 as first-class follow-ups tied to the same issue,
and have ops confirm the app/DB timezone policy before relying on the fix for a
non-UTC host.
