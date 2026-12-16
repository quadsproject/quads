# Patch: resolve timestamp review items #1 and #2 (issue #709 follow-up)

Status: PLANNED, NOT APPLIED. Working tree is pristine; apply only after review.

Source branch: `review/1246798` at commit `8cf0186790b522cbbecc3933462611ed4048e5b6`.

Primary review: `tz-review.md`. Consolidated external review consulted:
`/tmp/reviews/review-1246798-consolidated.md` (verdict GO conditional, items 1 and
2 are the must-resolve in-commit items).

## What the patch does

1. Item #1, `parse_datetime`/`format_iso_utc` asymmetry
   (`src/quads/helpers/timeutil.py`):
   - Add `%f` variants to `parse_datetime` so the module's own serializer output
     (`2026-09-02T08:26:58.284052+00:00`) parses. Before this, `format_iso_utc`
     emitted fractional seconds that `parse_datetime` rejected with ValueError.
   - Tighten `parse_http_date` to accept a trailing `UTC` suffix by normalizing to
     `GMT` (consolidated review LOW-4, a latent crash in dead-code territory).
2. Item #2, `func.now()`/DB-session-timezone coupling:
   - `src/quads/server/models.py`: switch the three `default=func.now()` columns
     to application-side `default=datetime.now` so every stored naive value honors
     the "naive == app-local wall clock" invariant:
     - `TimestampMixin.created_at` (assignments, hosts, schedules)
     - `ApiToken.created_at`
     - `Cloud.last_redefined`
     - `func` becomes unused in models.py and is removed from the sqlalchemy import.
   - `src/quads/server/database.py`: `check_db_timezone_consistency()` compares
     `SELECT EXTRACT(TIMEZONE FROM now())::int` (DB session offset, seconds)
     against `datetime.now().astimezone().utcoffset()` (app offset). Logs ERROR on
     mismatch, returns True (match), False (mismatch), None (DB unreachable).
     Called at the end of `init_db`.
   - `src/quads/server/app.py`: `flask --app quads.server.app check-timezones`
     CLI command using the app-configured engine (`db.engine`), `@with_appcontext`.
   - `migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py`: alembic
     data migration (down_revision = head `b03922beaffb`) shifting historical rows
     by `(app offset - DB offset)` for uniform-provenance columns:
     `assignments.created_at`, `hosts.created_at`, `schedules.created_at`,
     `api_tokens.created_at`, `api_tokens.last_used`, `users.last_login`.
     No-op when both offsets match (the standard all-UTC deployment).
   - `docs/quads-api.md`: deployment invariant (app and DB must share a timezone),
     `check-timezones` and `db upgrade` steps, and a correction: moves
     `started_at`/`completed_at` are ISO 8601 `+00:00`, not RFC 1123 GMT.
3. Tests (`tests/unit/test_timeutil.py`, +5):
   - microsecond ISO round-trip through `parse_datetime`
   - `parse_http_date` accepts `UTC` suffix
   - `parse_datetime` raises ValueError on garbage
   - `check_db_timezone_consistency` True under UTC / False under America/New_York
     (deterministic: the test DB session is UTC)

## Why `clouds.last_redefined` is NOT in the migration

It has mixed provenance: created with the `func.now()` default, then overwritten
with app-side `datetime.now()` on every assignment change (assignment.py,
clouds.py PATCH). A uniform delta shift would corrupt the app-written majority on
mixed-TZ deployments, so it is excluded. All other migrated columns had a single
origin until this change and are safe to shift.

## Deployment assumptions

- Run `flask --app quads.server.app db upgrade` BEFORE starting the new app, so
  the migration touches only historical rows and post-upgrade application-side
  writes are not re-shifted.
- The historical migration is correct only when the DB session timezone has not
  changed since the affected rows were written.
- Standard all-UTC deployment: migration is a no-op, `check-timezones` is silent.

## Verification record (2026-09-02)

- Full suite on the modified tree: 952 passed (TZ=UTC, API server + postgres up,
  venv at ./venv, 947 baseline + 5 new tests).
- black + flake8 clean on all changed files (line-length 119).
- Patch verified against a pristine `git archive HEAD` snapshot: applies cleanly
  and `py_compile` passes on all touched modules.
- Guard behavior: True (UTC app / UTC DB), False (America/New_York app / UTC DB,
  ERROR logged with both offsets).
- Migration arithmetic smoke test: a 14:30 UTC value stored by the DB shifts to
  10:30 under a New York app (delta -14400s), correct.

## Deliberately deferred (tracked follow-ups, not in this patch)

- Locale divergence (consolidated review MEDIUM-3): `format_http_date` uses
  locale-dependent `strftime` %a/%b while the JSON provider uses werkzeug
  (locale-independent). NOT fixed here on purpose: fixing the format side alone
  would emit English while a de_DE CLI `strptime` still expects German names,
  worsening the mixed-locale case. Format and parse must change as a pair
  (locale-independent English tables on both sides).
- DST-aware offsets via `zoneinfo.ZoneInfo` (`local_timezone()` returns the
  current fixed offset; cross-season datetimes are off by up to 1 hour for
  absolute UTC consumers).
- `dayzero.py` `PermissionError` to `OSError` scope creep: split into its own
  commit.
- Remaining test gaps: second CLI callsite `action_cloudresource`, explicit
  `UtcJSONProvider` wiring assertion in `create_app`, DST transition cases.

## How to apply

```
git apply tz-resolve.patch
```

Both `tz-patch-full.md` (this file) and `tz-resolve.patch` contain the same
change; the patch file is the machine-readable form. If the branch has moved,
rebase the diff, then rerun:

```
SQLALCHEMY_DATABASE_URI=postgresql://quads:quads@localhost:5432/quads TZ=UTC \
  venv/bin/python -m pytest tests/unit/test_timeutil.py tests/api -q -p no:warnings
```

## Patch contents

```diff
From 8cf0186790b522cbbecc3933462611ed4048e5b6 Mon Sep 17 00:00:00 2026
From: tz-resolve planning patch
Subject: [PATCH] resolve timestamp review items #1 and #2

diff --git a/docs/quads-api.md b/docs/quads-api.md
index 226a580..2065411 100644
--- a/docs/quads-api.md
+++ b/docs/quads-api.md
@@ -25,7 +25,14 @@ For more details on the API, please refer to our [Swagger Documentation](https:/
 * This is a gunicorn wsgi service on localhost/5000 managed via the `quads-server` systemd service reverse-proxied by nginx.
 * All timestamps returned by the API (e.g. `created_at`, `end`, `last_redefined`) are
   UTC instants serialized in RFC 1123 format labeled `GMT` (e.g. `Mon, 30 Apr 2024
-  12:07:15 GMT`), regardless of the server's local timezone.
+  12:07:15 GMT`), regardless of the server's local timezone. Move progress timestamps
+  (`started_at`, `completed_at`) are ISO 8601 with an explicit `+00:00` offset instead.
+* The database server and the application server must run in the same timezone: rows
+  written by the application (all `created_at` defaults, `last_redefined`, `last_login`,
+  `last_used`) are stored as application-local wall clock. Run
+  `flask --app quads.server.app check-timezones` after deploying to verify, and run
+  `flask --app quads.server.app db upgrade` at deploy time so the shipped migration
+  re-anchors historical rows written by the database session in the old format.
 
 ```bash
 systemctl enable quads-server.service
diff --git a/src/quads/helpers/timeutil.py b/src/quads/helpers/timeutil.py
index 68dba7d..cb46d00 100644
--- a/src/quads/helpers/timeutil.py
+++ b/src/quads/helpers/timeutil.py
@@ -3,10 +3,16 @@
 QUADS stores and manipulates almost every datetime as a *naive* (timezone-less)
 value expressed in the server's local time:
 
-* database column defaults use ``func.now()``
+* database column defaults are set in the application with ``datetime.now()``
+  (previously ``func.now()``, which stored the database session wall clock)
 * most application writes use ``datetime.now()``
 * CLI/API inputs such as schedule ``start``/``end`` are local wall-clock times
 
+The scheme is only correct when the application server and the database session
+run in the same timezone; ``flask --app quads.server.app check-timezones``
+surfaces a mismatch, and the schema migration shipped with this change re-anchors
+rows that were generated by the database (``func.now()``) in the old format.
+
 Before these helpers existed the REST API simply stamped those naive local
 values with a ``GMT`` label (``%a, %d %b %Y %H:%M:%S GMT``), which is only
 accurate when the server happens to run in UTC.  On servers running in a
@@ -70,11 +76,15 @@ def parse_http_date(value):
     """Parse an RFC 1123 ``... GMT`` string as an aware UTC datetime.
 
     ``value`` may also already be a datetime, in which case it is returned
-    unchanged.
+    unchanged.  Strings ending in ``UTC`` instead of ``GMT`` are accepted as
+    well.
     """
     if isinstance(value, datetime):
         return value
-    return datetime.strptime(str(value), HTTP_DATE_FORMAT).replace(tzinfo=timezone.utc)
+    text = str(value).strip()
+    if text.endswith("UTC"):
+        text = text[:-3] + "GMT"
+    return datetime.strptime(text, HTTP_DATE_FORMAT).replace(tzinfo=timezone.utc)
 
 
 def parse_http_date_local(value):
@@ -93,7 +103,7 @@ def parse_datetime(value):
     Handles the formats the API and web frontend use in practice:
 
     * RFC 1123 ``... GMT`` strings (reported local time as UTC → local wall clock)
-    * ISO 8601 strings with or without a zone offset
+    * ISO 8601 strings with or without a zone offset, with or without fractional seconds
     * plain ``%Y-%m-%d %H:%M`` / ``%Y-%m-%dT%H:%M`` strings (local wall clock)
 
     ``datetime`` instances are returned unchanged.  Anything that cannot be
@@ -106,7 +116,16 @@ def parse_datetime(value):
     if text.endswith("GMT") or text.endswith("UTC"):
         return parse_http_date_local(text)
 
-    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
+    for fmt in (
+        "%Y-%m-%dT%H:%M:%S.%f%z",
+        "%Y-%m-%dT%H:%M:%S%z",
+        "%Y-%m-%dT%H:%M:%S.%f",
+        "%Y-%m-%dT%H:%M:%S",
+        "%Y-%m-%dT%H:%M",
+        "%Y-%m-%d %H:%M:%S.%f",
+        "%Y-%m-%d %H:%M:%S",
+        "%Y-%m-%d %H:%M",
+    ):
         try:
             parsed = datetime.strptime(text, fmt)
         except ValueError:
diff --git a/src/quads/server/app.py b/src/quads/server/app.py
index f482203..71b52f2 100644
--- a/src/quads/server/app.py
+++ b/src/quads/server/app.py
@@ -10,6 +10,7 @@ from flask_cors import CORS
 from flask.cli import with_appcontext
 from werkzeug.http import http_date
 
+from quads.server.database import check_db_timezone_consistency
 from quads.server.database import create_user, modify_user, remove_user, populate, drop_all
 from quads.server.database import init_db as db_init
 from quads.server.extensions import basic_auth, security, login_manager
@@ -93,6 +94,12 @@ def create_app(test_config=None) -> Flask:
         """Drops the db tables."""
         drop_all(flask_app.config)
 
+    @flask_app.cli.command("check-timezones")
+    @with_appcontext
+    def check_timezones():
+        """Logs a warning when the app and database session timezones differ."""
+        check_db_timezone_consistency(db.engine)
+
     @flask_app.cli.command("add-user")
     @click.option("--username", required=True, help="The username/email of the user")
     @click.option(
diff --git a/src/quads/server/database.py b/src/quads/server/database.py
index 4ac5344..ac6bc40 100644
--- a/src/quads/server/database.py
+++ b/src/quads/server/database.py
@@ -1,7 +1,53 @@
+import logging
+from datetime import datetime
+
 from sqlalchemy import text
 
 from quads.server.models import Base, Engine, Role, User, db, engine_from_config
 
+logger = logging.getLogger(__name__)
+
+
+def check_db_timezone_consistency(engine=None):
+    """Compare the application local timezone with the database session timezone.
+
+    The timestamp helpers in ``quads.helpers.timeutil`` treat every naive
+    datetime in the database as application-local wall clock time.  Rows written
+    by the database itself (``func.now()`` defaults, which are application-side
+    since this change) used the database session wall clock instead, which is
+    only equivalent when both sides run in the same timezone.  This check logs a
+    warning when they differ so the mislabeling described in issue #709 is not
+    silently reintroduced.
+
+    Returns ``True`` when the timezones match, ``False`` when they differ and
+    ``None`` when the database could not be queried.
+    """
+    engine = engine or Engine
+    try:
+        with engine.connect() as conn:
+            db_offset_seconds = conn.execute(text("SELECT EXTRACT(TIMEZONE FROM now())::int")).scalar()
+    except Exception as ex:
+        logger.warning(f"Could not read the database session timezone: {ex}")
+        return None
+
+    app_offset_seconds = int(datetime.now().astimezone().utcoffset().total_seconds())
+    if db_offset_seconds == app_offset_seconds:
+        logger.info(
+            "Database session timezone (%+dmin) matches the application local timezone.",
+            db_offset_seconds // 60,
+        )
+        return True
+
+    db_hours, db_minutes = db_offset_seconds // 3600, (abs(db_offset_seconds) // 60) % 60
+    app_hours, app_minutes = app_offset_seconds // 3600, (abs(app_offset_seconds) // 60) % 60
+    logger.error(
+        f"Database session timezone (UTC{db_hours:+d}:{db_minutes:02d}) differs from the "
+        f"application local timezone (UTC{app_hours:+d}:{app_minutes:02d}). Datetimes "
+        "generated by the database are mislabeled as GMT. Align the database server and "
+        "the application timezone, then rerun this check."
+    )
+    return False
+
 
 def init_db(config=None):
     # Import all modules here that might define models so that
@@ -29,6 +75,7 @@ def init_db(config=None):
         tmp_engine.dispose()
 
     Base.metadata.create_all(bind=engine)
+    check_db_timezone_consistency(engine)
 
 
 def drop_all(config=None):
diff --git a/src/quads/server/models.py b/src/quads/server/models.py
index db69113..03da037 100644
--- a/src/quads/server/models.py
+++ b/src/quads/server/models.py
@@ -20,7 +20,6 @@ from sqlalchemy import (
     ForeignKey,
     PickleType,
     DateTime,
-    func,
     create_engine,
     inspect,
     MetaData,
@@ -76,7 +75,7 @@ def engine_from_config(config):
 class TimestampMixin:
     @declared_attr.cascading
     def created_at(self):
-        return Column(DateTime, default=func.now())
+        return Column(DateTime, default=datetime.now)
 
 
 class Serialize:
@@ -368,7 +367,7 @@ class ApiToken(Base):
     token_hash = Column(String(64), unique=True, nullable=False, index=True)
     token_prefix = Column(String(12), nullable=False)
     user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
-    created_at = Column(DateTime, default=func.now(), nullable=False)
+    created_at = Column(DateTime, default=datetime.now, nullable=False)
     last_used = Column(DateTime, nullable=True)
 
     user = relationship("User", backref=backref("api_tokens", lazy="dynamic", cascade="all, delete-orphan"))
@@ -442,7 +441,7 @@ class Cloud(Serialize, Base):
     __tablename__ = "clouds"
     id = Column(Integer, primary_key=True)
     name = Column(String, unique=True)
-    last_redefined = Column(DateTime, default=func.now())
+    last_redefined = Column(DateTime, default=datetime.now)
 
     def __repr__(self):
         return "<Cloud(id='{}', name='{}', last_redefined='{}')>".format(self.id, self.name, self.last_redefined)
diff --git a/tests/unit/test_timeutil.py b/tests/unit/test_timeutil.py
index 882cdb1..acb3eff 100644
--- a/tests/unit/test_timeutil.py
+++ b/tests/unit/test_timeutil.py
@@ -14,10 +14,12 @@ import time
 from contextlib import contextmanager
 from datetime import datetime, timezone
 
+import pytest
 from flask import Flask, jsonify
 
 from quads.helpers import timeutil
 from quads.server.app import UtcJSONProvider
+from quads.server.database import check_db_timezone_consistency
 
 
 @contextmanager
@@ -81,6 +83,24 @@ class TestParse:
             assert timeutil.parse_datetime("2026-08-17 09:25:52") == datetime(2026, 8, 17, 9, 25, 52)
             assert timeutil.parse_datetime("2026-08-17T09:25") == datetime(2026, 8, 17, 9, 25)
 
+    def test_roundtrip_through_microsecond_iso(self):
+        with local_tz("America/New_York"):
+            local = datetime(2026, 8, 17, 9, 25, 52, 284052)
+            wire = timeutil.format_iso_utc(local)
+            assert wire.endswith("+00:00")
+            assert timeutil.parse_datetime(wire) == local
+
+    def test_parse_http_date_accepts_utc_suffix(self):
+        with local_tz("America/New_York"):
+            assert timeutil.parse_http_date("Mon, 17 Aug 2026 13:25:52 UTC") == datetime(
+                2026, 8, 17, 13, 25, 52, tzinfo=timezone.utc
+            )
+
+    def test_parse_datetime_rejects_garbage(self):
+        with local_tz("America/New_York"):
+            with pytest.raises(ValueError):
+                timeutil.parse_datetime("not a timestamp")
+
 
 class TestJsonProvider:
     def test_jsonify_returns_utc_gmt(self):
@@ -106,3 +126,15 @@ class TestJsonProvider:
 
             payload = app.test_client().get("/t").get_json()
             assert payload == {"last_used": "Mon, 17 Aug 2026 13:25:52 GMT"}
+
+
+class TestDbTimezoneConsistency:
+    """The test database session runs in UTC, so results are deterministic."""
+
+    def test_matching_timezones(self):
+        with local_tz("UTC"):
+            assert check_db_timezone_consistency() is True
+
+    def test_mismatched_timezones(self):
+        with local_tz("America/New_York"):
+            assert check_db_timezone_consistency() is False
diff --git a/migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py b/migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py
new file mode 100644
index 0000000..40f8920
--- /dev/null
+++ b/migrations/versions/5c9e3f71ad84_normalize_timestamps_to_local.py
@@ -0,0 +1,70 @@
+"""Normalize database-generated timestamps to application local time
+
+Revision ID: 5c9e3f71ad84
+Revises: b03922beaffb
+Create Date: 2026-09-02 00:00:00.000000
+
+Timestamp columns that used the ``func.now()`` default stored the database
+session wall clock.  The timestamp serialization (issue #709) now assumes the
+application local wall clock everywhere, so historical rows must be shifted by
+``(application offset - database offset)`` to remain accurate when the two
+timezones differ.  This migration is a no-op for deployments where both offsets
+match (the standard all-UTC deployment).
+
+Run ``flask --app quads.server.app db upgrade`` at deploy time, before the new
+application writes rows with application-side defaults, so that only historical
+rows are shifted.
+"""
+
+from datetime import datetime
+
+import sqlalchemy as sa
+from alembic import op
+
+revision = "5c9e3f71ad84"
+down_revision = "b03922beaffb"
+branch_labels = None
+depends_on = None
+
+#: (table, column) pairs whose values had a single origin until this change:
+#: either the database session (``func.now()`` defaults) or aware-UTC writes
+#: stored into a naive column.  ``clouds.last_redefined`` is deliberately not
+#: included: it is written by ``datetime.now()`` on every assignment change, so
+#: its rows have mixed provenance that a single shift cannot repair.
+TIMESTAMP_COLUMNS = (
+    ("assignments", "created_at"),
+    ("hosts", "created_at"),
+    ("schedules", "created_at"),
+    ("api_tokens", "created_at"),
+    ("api_tokens", "last_used"),
+    ("users", "last_login"),
+)
+
+
+def _offset_delta():
+    conn = op.get_bind()
+    db_offset = conn.execute(sa.text("SELECT EXTRACT(TIMEZONE FROM now())::int")).scalar()
+    app_offset = int(datetime.now().astimezone().utcoffset().total_seconds())
+    return app_offset - db_offset
+
+
+def _shift(delta, sign):
+    for table, column in TIMESTAMP_COLUMNS:
+        op.execute(
+            sa.text(
+                f"UPDATE {table} SET {column} = {column} {sign} make_interval(secs => :delta) "
+                f"WHERE {column} IS NOT NULL"
+            ).bindparams(delta=delta)
+        )
+
+
+def upgrade():
+    delta = _offset_delta()
+    if delta:
+        _shift(delta, "+")
+
+
+def downgrade():
+    delta = _offset_delta()
+    if delta:
+        _shift(delta, "-")
```
