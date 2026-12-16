# Second Review Delta -- merge-changes.md

Second full pass (2026-09-01) over `merge-changes.md`. This file records exactly what was
changed in the plan and why, plus the verification evidence behind each change. All claims
were checked against: the working tree at `development` tip, local branches
`secure_ipmi_auth` (1246775) and `review/1243675` (1243675), and the live Gerrit head
revisions of all nine changes.

**Bottom line: all six Merge + two Abandon verdicts survive. The changes below are corrections
and re-gradings, not reversals.**

---

## Summary of edits to merge-changes.md

1. Header table -- verdict text for 1243544 and 1243675 updated to match re-graded follow-ups.
2. Merge-order block -- Wave 4 line now carries the "fetch ps10 / follow-ups" note; Abandon
   line for 1244618 corrected (items are tracked, not merged).
3. Wave 1, 1243781 -- added **Migration note**: old installs with top-level `jira_url` in
   `quads.yml` and no `jira` section in `plugins.yml` silently lose `--add-schedule` Jira
   commenting after this change.
4. Wave 3, 1243544 -- "Two minor bugs to fix before merge" re-titled to follow-ups
   (Follow-up #5/#6), with verification note.
5. Wave 4, 1243675 -- added **Merge gate** paragraph (stale local branch, label state);
   "Amendments needed from 1244618 before merge" replaced by re-graded follow-up framing
   (three items annotated "not a blocker"); stale duplicated amendment block removed.
6. Abandon, 1244618 -- "three improvements folded into 1243675" corrected: they are NOT in
   ps10; re-graded to follow-ups. Abandon verdict unchanged.
7. Follow-up list -- items 7-9 added; item 6 restored (accidentally consumed during an edit
   and re-inserted).
8. New trailing section: **Second Review -- Verification Deltas**, condensing all of this.

---

## Corrections (facts the plan got wrong)

### C1. Local `review/1243675` branch is stale (ps8); plan reviewed ps10

- Local branch head `9979e10` = patch set 8 per Gerrit (`refs/changes/75/1243675/8`).
- Gerrit head is ps10 = `ed858a3`.
- ps8 has **no `get_os_id`** and **no `TestPrepareHostProvisioning` class** -- both are
  ps9/ps10 additions. The plan's description of `get_os_id()` and its version-note paragraph
  refer to code that does not exist on the local branch.
- Consequence: merging from the local branch ships the older patch. Plan now instructs to
  fetch `refs/changes/75/1243675/10`.

### C2. "CR+2 from Kambiz, CI green on ps10" is stale

- Live Gerrit (all nine changes): **Code-Review +1, no +2, no Verified** on current
  revisions. The +2/CI state was lost on a rebase or never occupied the head revision.
- Nothing in the plan is submittable as-is; re-review + CI on head revisions before submit.

### C3. 1244618's three improvements are NOT folded into 1243675

- Original text: "Three valuable improvements from 1244618 are folded into 1243675".
- Verified against ps10 head: owner-missing guard, config-based default medium/ptable, and
  fail-fast are all **absent**; `prepare_host_provisioning` still lands `put_element(..., None)`
  on missing owner, `_select_os_resource` still takes `items[0]`, and the end-of-method
  `results` check is unchanged.
- Corrected to: not merged into ps10; tracked as follow-ups (Follow-up #7). Abandon verdict
  for 1244618 stands (hard conflict, worse patch).

### C4. 1243781 silently disables Jira commenting for old configs

- Current tip has an unguarded `conf["jira_url"]` read in `action_add_schedule` (cli.py:1667) --
  the KeyError crash the change fixes is real.
- Shipped `conf/plugins.yml` carries `jira: {enabled: true, ...}`, so new installs are fine.
- Edge: a deploy that set top-level `jira_url` in `quads.yml` but never added a `jira` section
  to `plugins.yml` goes from working (Jira) to silently skipping Jira.
- Action: 2-line config migration; release-note item. Added to the plan as a migration note.

---

## Re-gradings (plan called these blockers; they are follow-ups)

### R1. 1243675 "amendments from 1244618" -> Follow-up #7

Three items, all verified still missing at ps10:

1. **Owner-missing guard** -- `get_user_id(cloud)` can return `None`; code then passes `None`
   as `owner_id` to `put_element`. Edge case, **pre-existing** (before 1243675 the plugin
   passed a bool as `cloud`, so owner assignment was always broken), self-surfacing: Foreman
   either rejects (function returns False) or clears the owner (visible). Not a blocker.
2. **Config-based default medium/ptable** -- `_select_os_resource` takes `items[0]`. This is an
   enhancement, not a bug; when multiple resources exist the code already logs a warning
   listing all options. Not a blocker.
3. **Fail-fast on `mark_for_build`** -- the end-of-method `results` check already returns False
   on any failure; early-return is equivalent outcome, style only. Not a blocker.

Rationale: landing these three would invalidate the reviewed (per C2, to-be-re-reviewed) ps10
and re-risk a provisioning hot path for marginal value. Patch on top later if ops wants them.

### R2. 1243544 "two minor bugs to fix before merge" -> Follow-up #5/#6

Both verified verbatim in the change's `foreman.py` additions:

1. `ensure_filter` calls `role_has_permission(role_id, permission_names[0])` -- only the first
   permission is checked. A pre-existing partial filter (e.g. `edit_params` without
   `view_params`) would skip creating the combined filter.
2. `cleanup_duplicate_filters` keys on `frozenset(p["name"] ...)` without the `search` value,
   so two same-permission filters with different search scopes collide.

Neither triggers in the current setup: the module is the only creator of these filters and the
cleanup runs before ensure; only `clouduser_hosts` carries a search. Both are 2-line follow-ups.

---

## Verification evidence (matches plan; no change needed)

- **1246775** -- gated `/instack` route: 401 anonymous/invalid/malformed, 403 non-owner,
  200 owner/cc-user/admin; regex gate runs before file I/O (pattern
  `(?P<cloud>.+?)_(?:instackenv|ocpinventory)\.json(?:_.+)?` also covers retention filenames);
  `get_active_cloud_assignment` exists (`quads_api.py:333`); `/api/v3/me` wiring correct
  (auth_bp registered flat under `/api/v3`, `os.path.join(API_URL, "me")` resolves); web
  `User.roles` are plain strings so the admin bypass works for session and Bearer flows; no
  leak path found (nginx fully proxies; `/content` static blueprint serves only
  `WEB_CONTENT_PATH/static`, instack files live under `.../instack/`); tests cover every
  scenario the plan lists.
- **1246798** -- `UtcJSONProvider(DefaultJSONProvider)` renders datetimes via
  `http_date(ensure_utc(o))` on `flask_app.json` (all jsonify paths); `moves.py`,
  `api_tokens.py`, `users.py` GMT/isoformat replaced with `format_http_date`/`format_iso_utc`;
  wire format unchanged (RFC 1123 GMT). Accepted limitation: `local_timezone()` is a fixed
  offset -> 1h DST edge; strictly better than always-wrong GMT; full fix (tz-aware storage)
  out of scope.
- **1243544** -- `foreman_setup.py` (rev 9): get-first/create-if-missing with re-check,
  `fcntl.flock` single-runner, 3s daemon thread, TESTING/plugin-enabled gates, failures
  logged not fatal. `Foreman(api_url, username, password)` is valid (semaphore optional).
- **1243782** -- patched `%posttrans` matches plan exactly: `systemctl start quads-db`,
  30-iteration `pg_isready` wait, missing-`alembic_version` -> `flask db stamp head`.
- **1243675 (ps10)** -- `self.logger`->`logger`, `{}`->`[]` defaults, `_select_os_resource`
  guard, `put_parameters_by_name` removal, `_id`-only payload, plugin `build`->`cloud`
  (fixes real pre-existing bug: bool was passed as `cloud`, so owner assignment never
  worked), 5-test `TestPrepareHostProvisioning` -- all as planned.
- **Abandons** -- 1244617 fully subsumed (method deleted by 1243675); 1244618 hard-conflicts
  and is the weaker patch.

## Gates before merging (unchanged plan, re-confirmed)

1. Waves 1-3 (1243782, 1243781, 1243918, 1246775, 1246798, 1243544): merge as planned; add
   the 1243781 migration note to release notes.
2. Wave 4 (1243675): fetch Gerrit ps10, obtain +2 + CI on it, and confirm production Foreman
   accepts `/operatingsystems/{title}` in the URL path for `get_os_id` (behavior change vs
   ps8's list-then-filter; tested on DEV only).
