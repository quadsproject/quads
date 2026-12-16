# Timezone investigation

Investigation of issue [quadsproject/quads#709](https://github.com/quadsproject/quads/issues/709):
API timestamps labeled `GMT` but returning server-local time.

## Verdict

Valid bug. The API emits RFC 1123 timestamps with a hardcoded `GMT` label while
the underlying `datetime` values are naive server-local wall time. On any host
whose timezone is not UTC, the label is wrong by the UTC offset (4 hours in EDT,
5 in EST).

## Mechanism

1. **The `GMT` suffix is a literal, not a conversion.**

   - `src/quads/server/blueprints/api_tokens.py` (`created_at`, `last_used`):
     `strftime("%a, %d %b %Y %H:%M:%S GMT")`
   - `src/quads/server/blueprints/users.py` (`last_login`): same format string
   - `src/quads/server/models.py` `from_dict()` parses that same string back
     (`datetime.strptime(value, "%a, %d %b %Y %H:%M:%S GMT")`); `as_dict()`
     returns raw naive `datetime` objects.

2. **Flask's default JSON encoder supplies the label for every other field.**
   `create_app()` (`src/quads/server/app.py`) does not install a custom JSON
   provider, so naive datetimes serialize via `http_date` as
   `"Mon, 17 Aug 2026 09:25:52 GMT"`, `GMT` again hardcoded. Confirmed by
   reproduction:

   ```
   naive datetime(2026, 8, 17, 9, 25, 52) -> "Mon, 17 Aug 2026 09:25:52 GMT"
   ```

   This covers schedule `start`/`end`/`build_start`/`build_end`, assignment and
   token `created_at`, `last_redefined`, `last_build`, and so on, because every
   one of those responses goes through `as_dict()` + `jsonify`.

3. **All stored values are local wall time.**

   - Writes use naive `datetime.now()`: `src/quads/server/dao/schedule.py`,
     `src/quads/server/dao/assignment.py` (`last_redefined`),
     `src/quads/server/models.py` (`blacklisted_on`).
   - `created_at` defaults to `func.now()` (`src/quads/server/models.py`),
     i.e. DB server time. Columns are plain `DateTime` with no
     `timezone=True` and no `connect_args` (`server/config.py`,
     `server/database.py`), so PostgreSQL casts `now()` to the session
     `TimeZone`, which defaults to the host timezone.

4. **The deployment never forces UTC.** No `TZ=` in
   `systemd/quads-server.service`, `quads-web.service`, or `quads-db.service`;
   nothing in the RPM spec or `conf/`. On a stock Fedora host in
   `America/New_York`, every naive timestamp is EDT/EST wall time while being
   emitted as `GMT`.

## Nuances

- **Internal consistency hides the bug internally.** `src/quads/cli/cli.py`
  parses the GMT-formatted value back and compares against naive local
  `datetime.now()`. Local -> label -> local round-trips cleanly, so QUADS
  itself is unaffected. Only external API consumers (python-quads-lib, scripts
  computing elapsed time, expiration windows, deadlines) are off by the UTC
  offset.

- **A mixed-timezone inconsistency already exists.** `api_tokens.last_used` is
  written UTC-aware (`src/quads/server/dao/api_token.py`,
  `datetime.now(timezone.utc)`) while `created_at` on the same row is DB-local.
  Two fields in one response that disagree.

- **Not always wrong.** On a host configured for UTC the labels are accurate.
  The defect is the hardcoded `GMT` on naive-local datetimes, not the RFC 1123
  format itself.

- **API contract documents the label.** `src/quads/server/swagger.yaml` shows
  `Mon, 19 May 2026 12:00:00 GMT` as the example, so this is a corrigible
  API-contract bug.

## Impact

Any client computing elapsed time, expiration windows, or scheduling deadlines
from these timestamps is off by 4 hours (EDT) or 5 hours (EST). Schedule `end`
fields make assignments appear to expire earlier or later than they do.

## Fix shape

Store and emit real UTC:

- Write with `datetime.now(timezone.utc)` (and/or run the DB with UTC
  `TimeZone`) at every timestamp write site.
- Update the parsers and comparisons that depend on local time:
  `models.py` `from_dict()`, `cli.py` lock-release comparisons.
- Emit tz-aware values (ISO 8601 with offset, or actually-UTC RFC 1123).

This is a contract change: existing clients parse the current
local-time-as-GMT value, so the server and clients must move to UTC together.
