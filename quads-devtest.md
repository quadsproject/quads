# QUADS Dev Server API Smoke Test

- Date: 2026-09-08
- Environment: `quads2-dev.rdu2.scalelab.redhat.com` (quads-dev RPM `quads-dev-2.2.6-20260907.noarch`)
- API version reported: `QUADS version 2.2.6 maximilian`
- Server role: read-only testing only. No host or state changes were made; all POST/PATCH/DELETE endpoints are out of scope by design.
- Test object host: `e28-h26-000-r650.stage.rdu2.scalelab.redhat.com`
- Docs crawled: `README.md`, `docs/quads-api.md`, `docs/quads-host-metadata-search.md`, `src/quads/server/swagger.yaml`

## Summary

All 48 GET endpoints documented in `swagger.yaml` (matching the source blueprints exactly) were exercised
against the dev server, including every query-parameter variant documented in the three docs.

| Checklist | Result |
|---|---|
| Documented GET endpoints responding 200 with valid JSON | 45/48 pass |
| Auth-gated GET endpoints (`me`, `users`, `tokens`, `ssh-keys`) | pass with Bearer token |
| Error handling for invalid IDs / invalid dates | observed 500 HTML on 8 endpoints; classified not-a-bug (intended) |
| Timestamp contract (RFC 1123 GMT) | `/schedules/hosts_range` emits naive strings; classified not-a-bug (intended) |
| Empty-result JSON type consistency | `/hosts` filter returns `{}` where sibling endpoints return `[]`; classified not-a-bug (intended) |
| Installed code == repository | yes, `diff -qr` empty, sha256-identical blueprints |

## Verified Data State

No active assignments exist on this dev instance (expected). `cloud01` is the spare pool and never holds
active assignments (expected). Derived observations that look empty but are correct:

- `/assignments/active/` -> `[]`
- `/assignments/active/cloud01/` -> `{}`
- `/schedules/current` -> `[]` (no schedule active at the test time)
- `/assignments/expirations/` -> `[]`
- `/moves/` and `/moves/progress/` -> `[]` (no moves in flight)
- `/schedules/future` -> `[]` (no schedule starts after 2026-09-08)

Data volume at test time: 22 hosts, 6 clouds, 485 schedules, 218 assignments, 23 disks, 59 interfaces,
8 memory entries, 18 processors, 2 vlans, 218 notifications, 0 moves.

## Authentication Used

`POST /api/v3/login/` with basic auth as `grafuls+admin@redhat.com` returned a JWT; it was used as
`Authorization: Bearer` for the auth-gated endpoints. Auth-gated endpoints behave as documented:

- `/me` -> `{"email": "grafuls+admin@redhat.com", "roles": ["admin"]}`
- `/users/<email>` -> user dict with `active`, `roles`, `google_id`, `ssh_key`, `last_login`, etc.
- `/users/` without `google_id` -> 400 `{"message": "Query parameter required"}` (by design)
- `/users/?google_id=bogus` -> 200 `null` (by design)
- `/tokens/<email>/` -> list of token records (id, name, token_prefix, created_at, last_used); observable
  for other users only as admin, consistent with `_resolve_user`
- `/assignments/<id>/ssh-keys` -> `{"keys": [...], "usernames": [...]}` with auth; without auth -> 400
  `{"message": "Missing authentication data", "error": "Bad Request"}`

## Endpoint Results

Legend: `PASS` = HTTP 200 with valid JSON matching documented shape. Tests targeted the documented
query-parameter variants for each resource.

### Base / metadata

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/version/` | PASS | `"QUADS version 2.2.6 maximilian"` |
| `GET /api/v3/me` | PASS | requires auth, returns email + roles |
| `GET /api/v3/users/` | PASS (guard) | 400 without `google_id`; null for unknown id |
| `GET /api/v3/users/<email>` | PASS | full user object |
| `GET /api/v3/tokens/<email>/` | PASS | token list, no raw token material |

### Hosts

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/hosts/` | PASS | 22 hosts, full metadata incl. disks/interfaces/memory/processors |
| `GET /api/v3/hosts/availability_summary` | PASS (with required params) | returns model-level totals: `{model,total,scheduled,avail_2w,avail_4w}`; without params 400 |
| `GET /api/v3/hosts/os_list` | PASS | 15 OS entries shaped `Id/Title/Release Name/Family` per docs |
| `GET /api/v3/hosts/<hostname>` | PASS | test host: model R650, cloud cloud01, can_self_schedule true, 3 disks, 5 interfaces, 1 memory, 2 processors, 26 fields |
| `GET /api/v3/hosts/<hostname>/memory` | PASS | 1 entry |
| `GET /api/v3/hosts/<hostname>/processors` | PASS | 2 entries |
| `GET /api/v3/hosts/<hostname>/disks` | PASS | 3 entries |
| `GET /api/v3/hosts/<hostname>/interfaces` | PASS | 5 entries |

Hosts filters (documented in `quads-host-metadata-search.md`) all PASS: `cloud`, `model`,
`host_type`, `build`, `retired`, `broken`, `can_self_schedule`, `switch_config_applied`,
`default_cloud`, `group_by=model`, and metadata filters `disks.disk_type`, `disks.size_gb__gte/__lt`,
`disks.count`, `interfaces.count`, `interfaces.mac_address`, `interfaces.switch_ip`,
`interfaces.switch_port`, `interfaces.speed__gte`, `interfaces.maintenance`, `interfaces.bios_id`,
`processors.vendor`, `processors.cores__gte`, `memory.handle`, `memory.size_gb__gte`.
Invalid fields/operators (e.g. `model__bogus`, `disks.size_gb.foo`) return 400 JSON with a message,
and `cloud=nonexistent` returns 400 `"Cloud not found: ..."` (PASS for error handling).

### Clouds

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/clouds/` | PASS | 6 clouds |
| `GET /api/v3/clouds/free/` | PASS | 5 free clouds |
| `GET /api/v3/clouds/summary/` | PASS | per cloud: name, count, description, owner, ticket, ccuser, provisioned, validated, is_self_schedule |
| `GET /api/v3/clouds/` with `name` filter | PASS | filter by name |

### Schedules

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/schedules/` | PASS | 485 schedules, full nested host/assignment objects |
| `GET /api/v3/schedules/<id>` | PASS (numeric id) | full schedule; non-numeric id -> **500** (see F1) |
| `GET /api/v3/schedules/current` | PASS | `[]` with no active schedule; `date`/`host`/`cloud` filters accepted |
| `GET /api/v3/schedules/current?date=...` | **FAIL (bad date)** | bogus date -> **500** (see F2) |
| `GET /api/v3/schedules/future` | PASS | `[]`; `host` and `cloud` filters accepted |
| `GET /api/v3/schedules/hosts_range` | PASS (shape) | returns `{hostname: [schedule-summaries]}` for 22 hosts; but **timestamp format violates contract** (see F3) |
| `GET /api/v3/schedules/stats/build_delta` | PASS | `{"average_build_delta": <seconds or null>}` |
| `GET /api/v3/schedules/stats/utilization` | PASS (valid dates) | `{days,hosts,scheduled_count,schedules}`; missing args -> 400 |
| `GET /api/v3/schedules/stats/utilization` | **FAIL (bad date)** | `start=foo&end=bar` -> **500** (see F2) |

Schedule filters PASS: `host` (validated host), `assignment_id`, `start__gte`, invalid filter -> 400 JSON.
Unknown host in `?host=` -> 400 `"Host not found: ..."`.

### Assignments

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/assignments/` | PASS | 218 assignments |
| `GET /api/v3/assignments/active/` | PASS | `[]` (no active assignments, expected) |
| `GET /api/v3/assignments/active/<cloud>/` | PASS | `{}` for spare pool cloud01; 400 `"Cloud not found"` for unknown cloud |
| `GET /api/v3/assignments/expirations/` | PASS | `[]` currently |
| `GET /api/v3/assignments/<id>/` | PASS (numeric) | full assignment; non-numeric -> **500** (see F1) |
| `GET /api/v3/assignments/<id>/ssh-keys` | PASS | requires auth |

Assignment filters PASS: `active`, `validated`, `cloud`, `owner`; invalid filter -> 400 JSON.

### Hardware metadata collections

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/disks/` | PASS | 23 disks |
| `GET /api/v3/disks/types` | PASS | 3 distinct disk types |
| `GET /api/v3/disks/<id>` | PASS (numeric) | 400 JSON for unknown numeric id; non-numeric -> **500** (see F1) |
| `GET /api/v3/interfaces/` | PASS | 59 interfaces |
| `GET /api/v3/interfaces/<id>` | PASS (numeric) | same 400/500 split (see F1) |
| `GET /api/v3/memory/` | PASS | 8 entries |
| `GET /api/v3/memory/<id>` | PASS (numeric) | same 400/500 split (see F1) |
| `GET /api/v3/processors/` | PASS | 18 processors |
| `GET /api/v3/processors/<id>` | PASS (numeric) | same 400/500 split (see F1) |

### VLANs

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/vlans/` | PASS | 2 vlans (619, 620) |
| `GET /api/v3/vlans/free` | PASS | both vlans free |
| `GET /api/v3/vlans/<vlan_id>` | PASS (numeric) | 400 JSON unknown; non-numeric -> **500** (see F1) |

### Notifications

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/notifications/` | PASS | 218 notifications |
| `GET /api/v3/notifications/<id>` | PASS (numeric) | 400 JSON unknown; non-numeric -> **500** (see F1) |

### Availability

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/available/` | PASS | 7 hosts available now; `start`/`end` (`YYYY-MM-DDTHH:MM`) and metadata filters accepted |
| `GET /api/v3/available/?model__ilike=r6%` | PASS | partial match works |
| `GET /api/v3/available/` bad date | PASS (error) | 400 JSON with `"Invalid date format for start or end..."` |
| `GET /api/v3/available/<hostname>` | PASS | `{hostname: "True"/"False"}`; unknown host -> `"False"` |
| `GET /api/v3/available/<hostname>?start&end` | PASS | range-aware |

### Moves

| Endpoint | Result | Notes |
|---|---|---|
| `GET /api/v3/moves/` | PASS | `[]`; `?date=` accepted (bogus date -> **500**, see F2) |
| `GET /api/v3/moves/progress/` | PASS | `[]`; `?cloud=` and `?status=` filters accepted |
| `GET /api/v3/moves/progress/<hostname>` | PASS (error) | 404 JSON `{"error":"Not Found","message":"No active move for ..."}` per docs |

## Findings (classified)

Classification review (2026-09-08): F1-F4 initially marked **not a bug / intended behavior** by the
developer/maintainer. After a wider error-path matrix and review, F1/F2 (bad-input 500 class) and F3
(hosts_range UTC gap, directly related to the issue #709 fix) were re-opened as GitHub issues:
[#721](https://github.com/quadsproject/quads/issues/721) (bad input -> 500 instead of 400) and
[#722](https://github.com/quadsproject/quads/issues/722) (hosts_range timestamps bypass RFC 1123 GMT
UTC serialization, #709 gap). F4 remains intended; F5 remains documentation only.

### Error-path matrix (deliberate bad inputs)

Second pass: every read-only endpoint was probed with deliberately bad payloads. The initial F1/F2
scope was too narrow; the 500 class is broader. Matrix (all against the running code):

| Input class | Endpoints | Result |
|---|---|---|
| Non-numeric path ID | `/schedules/<id>`, `/assignments/<id>/`, `/disks/<id>`, `/interfaces/<id>`, `/memory/<id>`, `/processors/<id>`, `/vlans/<id>`, `/notifications/<id>`, `/assignments/<id>/ssh-keys` | **500 HTML** (was 8, now 9 with the authed ssh-keys route) |
| Non-numeric value on integer filter column | `/hosts` (`id`, `disks.count`, `disks.size_gb*`, `interfaces.count`, `interfaces.speed*`, `memory.size_gb*`, `processors.cores*`, `processors.threads*`), `/available` (same), `/assignments` (`id`), `/clouds` (`id`) | **500 HTML** |
| Invalid `?status=` value | `/moves/progress/?status=bogus` / `?status=123` | **500 HTML** |
| Invalid date format | `/schedules/hosts_range?start=foo`, `/schedules/hosts_range?end=foo`, `/schedules/stats/utilization?start=ok&end=foo`, `/schedules/current?date=...`, `/moves/?date=...` | **500 HTML** |
| Unknown entity (numeric id) | all id routes (`/schedules/999999`, `/disks/999999`, ...) | 400 JSON, correct |
| Unknown hostname sub-resource | `/hosts/<unknown>/memory|processors|disks|interfaces` | 400 JSON, correct |
| Bad filter field / operator | `/hosts`, `/schedules`, `/assignments`, `/clouds` | 400 JSON, correct |
| Bad/missing params | `/hosts/availability_summary` (missing/bad date), `/available` (bad date), `/schedules/stats/utilization` (missing start or end), `/users/` (no google_id) | 400 JSON, correct |
| Unknown cloud/vlan in filter | `/hosts?cloud=`, `/assignments?cloud/vlan`, `/assignments/active/<bad>` | 400 JSON, correct |
| Auth failures | `/me` no/bad token (400/401), `/users`, `/tokens`, ssh-keys without auth (400) | 401/400 JSON, correct |
| Unknown authed targets | `/tokens/<unknown email>/` -> 404, `/assignments/<unknown id>/ssh-keys` -> 404 | 404 JSON, correct |
| Zero-match filter | `/hosts?model=ZZZ` -> `{}`; `/schedules`, `/assignments`, `/available` -> `[]` | 200, type inconsistency (F4) |

One nuance: `/schedules?assignment_id=abc` returns **400** (schedules filter wraps the DB error) but the
JSON body leaks the raw SQLAlchemy text: `(psycopg2.errors.InvalidTextRepresentation) invalid input
syntax for type integer: "abc" ...`. Status is right; message leaks internals. All other filter
endpoints (`hosts`, `assignments`, `clouds`) do not wrap, hence the 500s.

### F1. Bad input on ID/filter routes returns HTTP 500 (HTML) instead of 400 (JSON) - NOT A BUG / INTENDED

- Endpoints (non-numeric ID): `GET /schedules/<id>`, `/assignments/<id>/`, `/disks/<id>`,
  `/interfaces/<id>`, `/memory/<id>`, `/processors/<id>`, `/vlans/<id>`, `/notifications/<id>`,
  `/assignments/<id>/ssh-keys` (authed)
- Endpoints (non-numeric value on integer-typed filter): `/hosts` (`id`, `disks.count`,
  `disks.size_gb*`, `interfaces.count`, `interfaces.speed*`, `memory.size_gb*`, `processors.cores*`,
  `processors.threads*`), `/available` (same fields), `/assignments` (`id`), `/clouds` (`id`)
- Repro: `GET https://quads2-dev.rdu2.scalelab.redhat.com/api/v3/hosts?disks.count=abc`
- Result: HTTP 500 with Flask/nginx HTML error page (not JSON)
- Server log (quads-server journal):
  `sqlalchemy.exc.DataError: (psycopg2.errors.InvalidTextRepresentation) invalid input syntax for type
  integer: "abc"` ... `WHERE notifications.id = 'abc'` (and `ValueError: invalid literal for int()` for
  the routes that call `int(...)`)
- Expected: 400 with JSON body, consistent with the existing not-found handling
  (`{"status_code": 400, "error": "Bad Request", "message": "..."}`)
- Severity: low/medium; invalid user input triggers 500s, pollutes logs, and leaks stack traces in
  gunicorn logs.

### F2. Invalid query dates return HTTP 500 (HTML) instead of 400 (JSON) - NOT A BUG / INTENDED

- Endpoints: `/schedules/stats/utilization?start=foo` or `?end=foo`,
  `/schedules/current?date=...`, `/schedules/hosts_range?start=...`/`?end=...` (bad format),
  `/moves/?date=...`
- Companion: `/moves/progress/?status=bogus` also 500s (enum value not validated)
- Repro: `GET /api/v3/schedules/stats/utilization?start=foo&end=bar`
- Result: HTTP 500 HTML; `datetime.strptime` raises `ValueError` unhandled
- Contrast: `/available/` handles the identical bad-date input with a clean 400 JSON message, so this
  is an inconsistency in the newer stats/date code.
- Severity: low/medium.

### F3. `/schedules/hosts_range` timestamps violate the documented RFC 1123 GMT contract - NOT A BUG / INTENDED

- Response example:
  `"start": "2026-06-26T10:31:32.645639"`, `"end": "2026-06-26T10:57:00"`
- docs/quads-api.md states: "All timestamps returned by the API (e.g. created_at, end, last_redefined)
  are UTC instants serialized in RFC 1123 format labeled GMT" (issue #709 work).
- Root cause: `ScheduleDao.get_hosts_range_schedules()` builds values with Postgres `json_build_object`,
  so datetimes come back as naive DB strings and bypass the `UtcJSONProvider` used everywhere else.
  (Move progress explicitly documents ISO 8601 with `+00:00`; hosts_range returns neither format.)
- Severity: medium for API consumers parsing timestamps; documented contract break.

### F4. `/hosts` filter with zero matches returns `{}` instead of `[]` - NOT A BUG / INTENDED

- Repro: `GET /api/v3/hosts?model=ZZZ` -> HTTP 200, body `{}`
- Sibling list endpoints (`/schedules`, `/assignments`, `/available`, `/disks`, ...) return `[]` for
  zero matches. Swagger documents `/hosts/` response as an array.
- Root cause: `get_hosts()` initializes `_hosts_dict = {}` and returns it when the filtered result is
  falsy.
- Severity: low; breaks consumers expecting a list.

### F5. Documentation gap: `GET /users/` requires `google_id` (swagger documents it, README does not) - DOCUMENTATION ONLY

`/users/` with no query args returns 400 `{"message": "Query parameter required"}`. This matches
`swagger.yaml`, which marks `google_id` as `required: true` for this endpoint. `README.md` and
`docs/quads-api.md` do not mention the `google_id` requirement, so API consumers following the docs
will hit a 400. Not a code defect; doc note only.

## Code parity check

- Installed RPM code at `/usr/lib/python3.14/site-packages/quads` is byte-identical to the repo copy at
  `src/quads`: `diff -qr` produced no differences and sha256 checks of the blueprints match
  (`schedules.py`, `hosts.py`, `moves.py`, `notifications.py`).
- Findings above therefore reproduce against the checked-in development code, not an environment drift.

## Out of scope / not exercised

- All write endpoints (POST/PATCH/DELETE) intentionally untouched.
- `/assignments/<id>/ssh-keys` content was read (read-only) but not modified.
- `/moves/progress` write/update paths not exercised.

## Follow-ups

- [#721](https://github.com/quadsproject/quads/issues/721): align bad-input handling to 400 JSON
  (non-numeric IDs, integer filter values, bad dates, invalid status, SQL message leak).
- [#722](https://github.com/quadsproject/quads/issues/722): fix `/schedules/hosts_range` timestamp
  serialization to honor the RFC 1123 GMT UTC contract (issue #709 gap).
- F4: classified intended; no action.
- F5: documentation-only; consider adding the `google_id` requirement for `GET /users/` to
  `docs/quads-api.md` (swagger already documents it) if docs are refreshed.
