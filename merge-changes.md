# Gerrit Change Review and Merge Plan

Reviewed 2026-09-02 (fifth pass). Status and merge order were re-verified live
against GerritHub (all refs fetched from `review.gerrithub.io`) and by actually
simulating the merge sequence on top of the current `development` tip
(`8c2c605`, which includes the merged Google OAuth docs, %posttrans fix, and
Jira guard).

**Outcome: 3 changes merged (OAuth docs, %posttrans fix, Jira guard), 4 merge-pending in order
(1247770, 1246775, 1246798, 1243544 -- the last already CR+2/Verified+1), 1 needing rebase + reapproval (1243675),
2 to abandon.** `1243544` remains the only change submittable without new votes.

## Changes at a Glance

| # | Change | Author | Summary | ps | Size | Gerrit votes | Verdict |
|---|--------|--------|---------|----|------|--------------|---------|
| ~ | [1243918](https://review.gerrithub.io/c/quadsproject/quads/+/1243918) | Gonzalo | Google OAuth setup docs | 1 | +142/-0 | **MERGED 2026-09-02** | done |
| ~ | [1243782](https://review.gerrithub.io/c/quadsproject/quads/+/1243782) | Kambiz | harden %posttrans scriptlet | 1 | +10/-0 | **MERGED 2026-09-02** (Will +2/Verified) | done |
| ~ | [1243781](https://review.gerrithub.io/c/quadsproject/quads/+/1243781) | Kambiz | guard Jira block on plugin state | 3 | +49/-45+ | **MERGED 2026-09-02** (ps3: url guard, CliException, 3 tests) | done |
| 3 | [1247770](https://review.gerrithub.io/c/quadsproject/quads/+/1247770) | Will | harden dynamic content path handling | 2 | +101/-2 | CR+1 (CI), no Verified | **Merge** |
| 4 | [1246775](https://review.gerrithub.io/c/quadsproject/quads/+/1246775) | Will | gate instack metadata to owners | 4 | +665/-9 | CR+1 (CI), no Verified | **Merge** |
| 5 | [1246798](https://review.gerrithub.io/c/quadsproject/quads/+/1246798) | Gonzalo | fix UTC timestamp serialization | 2 | +371/-16 | CR+1 (CI), no Verified | **Merge** |
| 6 | [1243544](https://review.gerrithub.io/c/quadsproject/quads/+/1243544) | Kambiz | auto-bootstrap Foreman RBAC | 9 | +1164/-2 | **CR+2 + Verified+1 (Gonzalo)** | **Merge -- submittable now** |
| 7 | [1243675](https://review.gerrithub.io/c/quadsproject/quads/+/1243675) | Alekos | optimize foreman provisioning | 10 | +115/-98 | CR+1 (CI); human +2 stale | **Merge -- needs re-approval** |
| 8 | [1244617](https://review.gerrithub.io/c/quadsproject/quads/+/1244617) | Kambiz | pagination fix in put_parameters_by_name | 1 | +2/-1 | CR+1 (CI) | **Abandon** |
| 9 | [1244618](https://review.gerrithub.io/c/quadsproject/quads/+/1244618) | Kambiz | harden prepare_host_provisioning | 1 | +37/-16 | CR+1 (CI) | **Abandon** |

All ten changes target the `development` branch. All are `mergeable: True`
against the current tip.

**Vote semantics (learned this pass):** the `quads-ci` account (1009998) casts
`Code-Review+1` on a green build -- it is a CI signal, NOT a human review. The
`Verified` label is NOT CI-wired; `Verified+1` has only ever come from Gonzalo
(1004250). A change is submittable only with human `Code-Review+2` AND
`Verified+1` (DefaultSubmitRule). So "CR+1" everywhere below means "CI green",
not "reviewed".

---

## Merge Order -- VERIFIED by merge simulation

I fetched every current ref from Gerrit and cherry-picked the batch in wave
order onto `gerrit/development` (`3bfa2f1`, which already contains the merged
OAuth docs). Result:

```
Wave 1  (1243782/1243918/1243781 all MERGED; 1247770 is the lone survivor and cherry-picks CLEAN on the merged tip 8c2c605)
  1247770  dynamic content hardening (solo files: dynamic_content.py + its test)

Wave 2  (after wave 1; CLEAN on top of wave 1)
  1246775  instack security gate
  1246798  UTC timestamp fix

Wave 3  (after wave 2; CLEAN on top of wave 2)
  1243544  Foreman RBAC bootstrap        <-- ALREADY CR+2 / Verified+1; can go in first if desired

Wave 4  (after wave 3; only trivial test-file conflict)
  1243675  foreman provisioning refactor
```

**Wave-4 conflict, measured on current ps (better than last pass):**
only `tests/tools/test_foreman.py` conflicts -- a pure EOF append (1243544's
`TestForemanRbac` vs 1243675's `TestPrepareHostProvisioning`). `foreman.py`
itself merges CLEANLY with 1243544's ps9 (the old doc predicted a "minor
context conflict" there; verified not to occur with current patchsets).
Resolution: keep both classes; git auto-merges the `import logging` that
1243675 adds, but any hand-merge MUST retain it (the `TestPrepareHostProvisioning`
tests call `caplog.at_level(logging.INFO)`, and neither pre-existing file had
that import). Merged file compiles and contains all three test classes.

Abandon pair re-verified: **both 1244617 and 1244618 FAIL to apply** onto a tree
containing merged 1243675 (1243675 deletes `put_parameters_by_name` and rewrites
`prepare_host_provisioning`). Hard conflicts confirmed -- abandon verdicts stand.

Wave order is safe but not uniquely forced: 1243544 and 1243675 are the only
pair that interact (test_foreman.py EOF), and either order yields the same
trivial resolution. Keeping 1243544 first (as documented) is fine; and since it
is already submit-ready, it can be submitted immediately regardless of the other
waves.

---

## Status on GerritHub (checked 2026-09-02)

| Change | ps | Current revision | Status | Human review | CI | Submittable? |
|--------|----|------------------|--------|--------------|----|--------------|
| 1243918 | 1 | 3bfa2f1 | **MERGED** 2026-09-02 03:07Z | -- | -- | merged |
| 1243782 | 1 | 365efcb | **MERGED** 2026-09-02 06:43Z (Will CR+2 + Verified+1) | -- | -- | merged |
| 1243781 | 3 | ffbefbd | **MERGED** 2026-09-02 (merge 8c2c605) | -- | -- | merged |
| 1247770 | 2 | af40a39 | NEW | none | green (CR+1) | no |
| 1246775 | 4 | 4c64bff | NEW | comments addressed | green (CR+1) | no |
| 1246798 | 2 | 8cf0186 | NEW | none | green (CR+1) | no |
| 1243544 | 9 | 0d33e0e | NEW | **CR+2 Gonzalo** | green (CR+1) | **YES** |
| 1243675 | 10 | ed858a3 | NEW | +2 stale (Kambiz on ps8, nullified by rebase) | green (CR+1) | no -- needs re-review + Verified |
| 1244617 | 1 | 1c46cf0 | NEW | none | green (CR+1) | abandon |
| 1244618 | 1 | 8b05b2f | NEW | none | green (CR+1) | abandon |

**Changes since the third pass (2026-09-01 doc):**
1. **1243918 MERGED** into development as `3bfa2f1` (`docs: add Google OAuth
   setup guide`, 2026-09-02 03:07Z). Removed from the plan. Its README/table row
   is now in the base, which is exactly what 1243544 edits next to -- verified
   no conflict.
2. **1243544 is now submit-ready**: Gonzalo voted Code-Review+2 AND Verified+1
   on ps9 (2026-08-25). Submit requirements SATISFIED. The old doc's blanket
   statement "all nine changes sit at CR+1 / no Verified" is stale for this one.
3. **1246775 ps4** uploaded by Will (2026-09-01 07:40) with a patchset note
   "Added one fix and replied to the rest": Gonzalo's 3 ps3 comments are all
   addressed -- `common.py:9` reorder FIXED in ps4 (module constants moved to
   top), `auth_helpers.py:80` `or []` answered (None/empty-ccuser guard),
   `instack.py:27` check_access answered (API/web boundary separation). CI green.
   No remaining "before merge" action on the doc side; it just needs CR+2/Verified.
4. **1243675 ps10**: Kambiz's CR+2 + Verified+1 (cast on ps8, 2026-08-11) were
   nullified by the ps9/ps10 rebase; Kambiz currently shows 0/0 on ps10. One
   open thread: Gonzalo (foreman.py:171) wants the `put_parameters` change
   actually tested ("not sure how this ... still work, needs to be tested");
   Alekos replied on 2026-08-14 that he aligned the payload to the apidoc. CI
   green on ps10. Needs a fresh human +2 + Verified after re-review.
5. **1247770 ps2** has had CI CR+1 since 2026-09-01 08:52 (the old doc said
   "no votes yet"); still no +2/Verified.

---

## Conflict Map

```
Files with multiple changes (current patchsets):

cli.py           1243781 (lines 1639-1693)  +  1246798 (lines 685, 1094)    = NO CONFLICT (CLEAN in sim)
auth_helpers.py  1246775 (appends function) +  1246798 (changes import/l48) = NO CONFLICT (CLEAN)
app.py           1246798 (adds JSON provider) + 1243544 (adds RBAC thread)  = IMPORT CONFLICT, GIT AUTO-MERGED (CLEAN in sim)
foreman.py       1243544 (adds RBAC methods) + 1243675 (rewrites provisioning) = NO CONFLICT on current ps (was "minor conflict" in old doc)
test_foreman.py  1243544 (appends TestForemanRbac) + 1243675 (appends TestPrepareHostProvisioning) = EOF CONFLICT (trivial; keep both + import logging)
README.md        1243918 (OAuth row, now in base)  +  1243544 (Foreman row) = NO CONFLICT (CLEAN)
foreman.py       1244617 vs 1243675                                         = HARD CONFLICT (method deleted) -- verified: 1244617 fails to apply
foreman.py       1244618 vs 1243675                                         = HARD CONFLICT (method rewritten) -- verified: 1244618 fails to apply
dynamic_content.py       1247770 (safe_join rewrite)                        = SOLO
test_dynamic_content.py  1247770 (new file)                                 = SOLO
```

---

## Detailed Reviews

### Wave 1

#### 1243782 -- harden %posttrans scriptlet for upgrade failures

**Files:** `rpm/quads.spec` (+10/-0)

Fixes two real RPM upgrade failures:
1. PostgreSQL not running during `flask db upgrade` -- adds `systemctl start quads-db` + 30-iteration `pg_isready` wait loop
2. Missing `alembic_version` table (from `flask init-db` installs) -- checks and runs `flask db stamp head` first

**Review findings:**
- Both failure modes are production-real (race with systemd ordering, and DuplicateColumn on upgrade)
- 30-second `pg_isready` loop is standard RPM scriptlet practice
- If `pg_isready` never succeeds, script falls through to `flask db upgrade` which fails on its own -- acceptable since the 30s wait handles the common race, and a truly-down PostgreSQL fails visibly
- `sudo -u postgres psql` is fine (scriptlet runs as root)

**Risk:** None. Additive hardening, happy path unchanged. CI green since 2026-07-28.

---

#### 1243781 -- guard --add-schedule Jira block on plugin state

**MERGED 2026-09-02** (ps3 `ffbefbd`, merge `8c2c605`). Landed after the
additional review below and a third patchset carrying the url guard +
CliException change and 3 new tests (see the Additional Review section and the
colleague-review disposition at the end of this file).

**Files:** `src/quads/cli/cli.py` (+49/-47)

Wraps the Jira integration block in `if jira_conf.get("enabled", False)` and reads config from `conf.plugins.get("jira", {})` instead of top-level `conf`. Fixes `KeyError` crash when Jira plugin is disabled.

**Review findings:**
- Real crash path: `conf["jira_url"]` raises `KeyError` when Jira isn't configured
- `jira_conf["url"]` (bracket access) is intentionally not `.get()` -- if Jira is enabled but URL is missing, crash on misconfiguration is correct
- `jira_docs_links` / `jira_vlans_docs_links` read from `conf` (top-level) not `jira_conf` -- this is correct, these keys live in `quads.yml`
- The `.get(..., "")` fallback prevents `KeyError` on optional keys

**Migration note (2nd review):** Deployments that configured Jira via top-level `quads.yml` keys (`jira_url`, etc.) but have NOT added a `jira: {enabled: true, url: ...}` section to their `plugins.yml` will silently lose `--add-schedule` Jira commenting after this change. The shipped `plugins.yml` already carries `jira.enabled: true`, so this is a 2-line config migration for old installs -- call it out in release notes.

---

#### 1247770 -- harden dynamic content path handling

**Files:** `src/quads/web/blueprints/dynamic_content.py`, `tests/web/test_dynamic_content.py` (new) (+101/-2)

**Fixes:** quadsproject/quads#710. The `content` blueprint's dynamic routes (`/<page>` and `/<directory>/<page>`, registered at the app ROOT with no prefix; `/content/...` is the blueprint's static route) joined a user-controlled URL segment into a `render_template` path. On the supported Fedora 43/44 RPM stack (Flask 3.1.2/3.1.3, Jinja2 3.1.6) both loaders reject the `..` segment, so nothing was readable outside WEB_CONTENT_PATH, but the unhandled `TemplateNotFound` surfaced as a 500 for malformed paths (`GET /../index`).

**Fix:**
- `safe_join(WEB_CONTENT_PATH, directory)` guard on the two-segment route, 404 when the join escapes
- `TemplateNotFound` caught in both routes -> 404
- Defense-in-depth: a single `..` segment is the only traversal form reachable (Flask `<directory>`/`<page>` converters forbid `/`, and Werkzeug does not decode `%2F` into a segment), so malformed input now cleanly 404s.

**Status change:** ps2 (af40a39) has had CI CR+1 since 2026-09-01 08:52. Still no human +2/Verified.

**Risk:** Low. Web-only robustness/404 fix; no auth, no DB, no hot path. Reviewer: "Good fix, merge-worthy".

---

### Wave 2

#### 1246775 -- gate instack metadata to cloud assignment owners

**Files:** `quads_api.py`, `auth.py`, `swagger.yaml`, `auth_helpers.py`, `common.py`, `instack.py`, `wiki.py`, `CloudOperations.py`, `tests/web/*`, `tests/api/test_auth.py` (+665/-9)

**Security fix.** Previously every cloud's `instackenv.json`/`ocpinventory.json` (containing IPMI `pm_passwords`) was served unauthenticated. Now:
- `GET /instack/<file>`: 401 for anonymous/invalid tokens, 403 for non-owners, 200 for owner/cc-user/admin
- Only files matching `<cloud>_(instackenv|ocpinventory).json` pattern are servable
- Download links on assignments page only shown to owner/cc-user/admin
- Adds `GET /api/v3/me` endpoint for token-to-identity resolution
- Adds `is_cloud_owner()` helper with case-insensitive matching, email localpart extraction, admin bypass

**Gonzalo's 3 ps3 comments -- ALL ADDRESSED in ps4 (2026-09-01):**
1. `auth_helpers.py:80` "what is `or []`?" -- Will answered: guards `None`/empty ccuser (`instack.py` passes `assignment.ccuser`, which is None for assignment-less clouds). Will's reading is correct: `own_clouds` computed from a duplicated list of `ccusers`-derived entries; `or []` prevents iteration over `None`.
2. `common.py:9` "move function below the variables" -- **FIXED in ps4**: `WEB_CONTENT_PATH` and `EXCLUDE_DIRS` now sit at the top of the module.
3. `instack.py:27` "use check_access decorator" -- Will answered: the decorator lives on the API server and depends on direct DB imports (cross-layer dependency); the web app correctly delegates via `get_authenticated_user()`. Agreed boundary; not changed.

**Review findings (unchanged, still valid):**
- Security hole properly closed; no remaining leak paths (nginx proxies to Flask, no static root serving instack)
- Path traversal safe: regex runs before file I/O
- Test coverage thorough (owner, cc-user, admin, invalid token, non-owner, anonymous, malformed auth, unknown pattern, missing file, case-insensitive, retention filenames, summary route)

**Risk:** Low. Additive gating. Remaining gate: human CR+2 + Verified (none cast yet).

---

#### 1246798 -- fix API timestamp serialization to emit real UTC

**Files:** `cli.py`, `app.py`, `api_tokens.py`, `moves.py`, `users.py`, `api_token.py`, `models.py`, `auth_helpers.py`, `dayzero.py`, `timeutil.py` (new), `tests/unit/*` (+371/-16)

Fixes issue #709: QUADS stored naive-local datetimes but labeled them "GMT" on the API, which is wrong on non-UTC servers. A 09:25 EDT value was reported as "09:25 GMT" instead of "13:25 GMT".

**Solution:** New `timeutil.py` module with `ensure_utc()` / `format_http_date()` / `parse_http_date_local()`. Custom `UtcJSONProvider` in Flask converts all datetime serialization to real UTC. CLI uses `parse_http_date_local()` to re-anchor API timestamps back to local for comparison against `datetime.now()`.

**Review findings:**
- Approach is correct: minimum-disruption fix at the serialization boundary without migrating all internal datetime storage
- `UtcJSONProvider` covers all `jsonify()` paths. Manual `strftime("... GMT")` calls in `api_tokens.py`, `users.py` are explicitly replaced. `moves.py` `.isoformat()` calls use `format_iso_utc()`
- `datetime.now(timezone.utc)` -> `datetime.now()` in auth_helpers/api_token is safe -- unifies the naive-local convention, `UtcJSONProvider` handles the UTC conversion
- CLI lock math is correct: test verifies 46.5-47.6h for 48h lock minus 1h elapsed under America/New_York TZ
- **Breaking change for non-UTC servers** (timestamps now correct vs previously wrong). Should be called out in release notes.

**Known limitation (accepted):** `local_timezone()` is a fixed offset, so values stored under one DST offset and serialized under another are off by 1h -- strictly better than the current always-wrong-GMT; full fix (tz-aware storage) out of scope.

**Risk:** Low-medium. Zero observable change on UTC servers. CI green on ps2.

---

### Wave 3

#### 1243544 -- auto-bootstrap Foreman RBAC objects for QUADS

**Files:** `plugins.yml`, `switch-host-setup.md`, `README.md`, `app.py`, `foreman.py`, `foreman_setup.py` (new), `test_foreman.py`, `test_foreman_setup.py` (new) (+1164/-2)

New `foreman_setup.py` module that automatically creates the Foreman RBAC objects QUADS requires on server startup:
- Roles: `clouduser_hosts` (host permissions scoped to `user.login = current_user`) and `clouduser_views` (view permissions)
- Usergroup: `cloudusers` with both roles
- Foreman user per QUADS cloud, added to the usergroup
- All operations idempotent; race safety via `fcntl.flock`
- Runs as daemon thread (3s delay, won't block startup)

**STATUS CHANGE -- submit-ready:** Gonzalo voted Code-Review+2 + Verified+1 on ps9 (2026-08-25 16:09); CI green. Gerrit submit requirements SATISFIED. This is the only change in the plan that can be submitted without further action. All review threads closed (docs gap acknowledged by Kambiz on 2026-08-25; app.py import/style comments marked Done; tests added on 2026-08-18).

**Two minor follow-ups (non-blocking; see Follow-up #5/#6):**
1. `ensure_filter` checks only `permission_names[0]`; should check all permissions.
2. `cleanup_duplicate_filters` dedup key omits `search` scope.

**Risk:** Low. Self-contained. Failures logged, never block startup. NOTE: if merged, it pushes `foreman.py`/`test_foreman.py` forward, which is exactly what wave 4 (1243675) must merge on top of -- trivial.

---

### Wave 4

#### 1243675 -- optimize foreman provisioning resource selection

**Files:** `foreman.py`, `plugins/builtin/provisioners/foreman.py`, `assignments.py`, `test_foreman.py` (+115/-98)

Comprehensive refactor of `prepare_host_provisioning`:
- Removes `put_parameters_by_name` (passes IDs directly via `put_parameters`, eliminating the pagination bug that 1244617 patches)
- Adds `get_os_id()` for direct Foreman API lookup (single call vs list-then-filter)
- Adds `_select_os_resource` helper for DRY medium/ptable selection with logging
- Fixes `self.logger` -> `logger` in exception handler (real `AttributeError` bug)
- Changes `get_available_os`/`get_mediums`/`get_ptables` defaults from `{}` to `[]`
- Fixes provisioner plugin signature: `build: bool` -> `cloud: str` (corrects pre-existing type mismatch -- the plugin previously passed a bool as `cloud`, so owner assignment never worked)
- Adds 5-test `TestPrepareHostProvisioning` class

**STATUS CHANGE -- needs re-approval:** Kambiz's CR+2 + Verified+1 (ps8) were nullified when the change was rebased to ps9/ps10; Kambiz currently sits at 0/0. CI is green on ps10. One open thread: Gonzalo (foreman.py:171) wants `put_parameters` actually exercised ("needs to be tested"); Alekos replied 2026-08-14 that the payload was aligned to the apidoc (`ptable_name`/`medium_name` not needed for the PUT). Before submit: re-review ps10, cast fresh CR+2 + Verified, and run the provisioning path against DEV (per Gonzalo's comment) as the practical verification.

**Merge mechanics (verified):** merge FROM Gerrit ps10 (`refs/changes/75/1243675/10`, ed858a3), NOT the stale local `review/1243675` branch (ps8, 9979e10 -- no `get_os_id`, no test class). After 1243544: only `tests/tools/test_foreman.py` EOF conflict (keep both classes; keep `import logging`). `foreman.py` merges cleanly.

**Follow-up candidates from 1244618 (NOT in ps10; see Follow-up #7):** owner-missing guard, config-based default medium/ptable, fail-fast on `mark_for_build`.

**Foreman API version note:** `get_os_id(os_type)` calls `/operatingsystems/{os_type}` with a title string ("RHEL 9.2"). Alekos tested on DEV and it works; verify production Foreman accepts title-in-path before deploy. (Follow-up #8.)

**Risk:** Low-medium. Touches provisioning hot path, DEV-tested.

---

### Abandon

#### 1244617 -- pagination fix in put_parameters_by_name

**Reason (re-verified):** Fully subsumed by 1243675 -- 1243675 deletes the method entirely. Cherry-picking 1244617 onto a tree containing merged 1243675 FAILS (hard conflict on deleted method). Cannot coexist.

**Note:** The singular `put_parameter_by_name` method (line 201) has the same pagination bug and survives 1243675's refactor. Neither change fixes it. Currently test-only usage but worth a follow-up fix (Follow-up #1).

---

#### 1244618 -- harden prepare_host_provisioning

**Reason (re-verified):** Hard conflict with 1243675 -- cherry-picking 1244618 onto a tree containing merged 1243675 FAILS (same method rewritten both ways). 1243675 is the cleaner patch (removes dead code, passes IDs directly, has tests, fixes `self.logger`). 1244618 still carries the `self.logger` bug.

Its three useful ideas survive as Follow-up #7 (owner-missing guard, config default medium/ptable, fail-fast), not amendments.

---

## Overlap Matrix (foreman.py cluster)

| Fix | 1244617 | 1244618 | 1243675 | 1243544 |
|-----|---------|---------|---------|---------|
| Pagination in `put_parameters_by_name` | Fixed | -- | Eliminated | -- |
| Empty medium/ptable guard | -- | Yes | Yes | -- |
| `self.logger` -> `logger` | -- | **No** | Yes | -- |
| `{}` -> `[]` defaults | -- | -- | Yes | -- |
| Config-based default medium/ptable | -- | **Unique** | No | -- |
| Fail-fast per-step errors | -- | **Unique** | Partial | -- |
| Owner-missing as warning | -- | **Unique** | No | -- |
| Remove dead `put_parameters_by_name` | -- | -- | Yes | -- |
| Direct ID passing | -- | -- | Yes | -- |
| Fix plugin `build` -> `cloud` | -- | -- | Yes | -- |
| Tests for `prepare_host_provisioning` | -- | -- | Yes | -- |
| RBAC helpers (delete, post, etc.) | -- | -- | -- | Yes |
| Foreman RBAC bootstrap | -- | -- | -- | Yes |

---

## Follow-up Items (not blocking any merge)

1. `put_parameter_by_name` (singular, `foreman.py:201`) has the same pagination bug that the plural version had. Currently test-only usage but should be fixed.
2. Standalone helper `provisioner.py:75` `prepare_host_provisioning(hostname, build=True)` has a stale signature (2 args instead of 3, wrong type annotation). Appears to be dead code. Should be removed or fixed.
3. `jira_docs_links` / `jira_vlans_docs_links` config keys live in `quads.yml` while the rest of Jira config lives in `plugins.yml`. Minor fragmentation, worth consolidating.
4. 1246798 (timestamp fix) is a breaking change for non-UTC servers (timestamps now correct). Call out in release notes.
5. 1243544's `ensure_filter` should check all permissions in the set, not just the first.
6. 1243544's `cleanup_duplicate_filters` should include the `search` value in the dedup key.
7. 1243675 -- the three 1244618 amendments (owner-missing guard, config default medium/ptable, fail-fast) are NOT in ps10. Re-graded to follow-ups; patch on top later if ops wants them.
8. 1243675 -- production Foreman must accept `/operatingsystems/{title}` (`get_os_id`). Verify against production before deploy.
9. 1243675 -- needs fresh CR+2 + Verified on ps10 before submit; run provisioning path on DEV per Gonzalo's open comment.
10. Dev `instack.py` still 500s (`IsADirectoryError`) on `/instack/..` -- pre-existing; no data readable but ugly. 1246775's regex+auth gate closes it on merge.

---

## Other open changes on `development` (NOT in this plan)

15 open changes total; the 6 below were outside the original scope. None change
the batch's merge order, but note the file overlap:

- **1243039 (libvirt support)** -- touches `foreman_setup.py`, `app.py`, `cli.py`, `rpm/quads.spec`: the SAME files as waves 1 and 3. CR+1, likely needs a rebase once 1243781/1243544 merge. Watch for conflicts.
- 1237153 (delete-assignment refactor) -- `assignments.py` blueprint + swagger. Disjoint from the batch.
- 1237556 (flake8 tox env) -- `tox.ini` only. Disjoint.
- 1238096 (Arista plugin, WIP, CR-1) -- `cli.py` + switch plugin files. Disjoint except cli.py.
- 1243783 (SSHHelper IdentityFile) -- `ssh_helper.py` only. Disjoint.
- 1243988 (RoCE Juniper) -- `roce.py` + juniper_roce + docs. Disjoint.

---

## Additional Review 2026-09-02 -- 1243782 and 1243781 (two independent reviewer agents + main pass)

Fresh independent review of the two Wave-1 changes, per request. Both changes were
re-reviewed from their Gerrit ps1 diffs; two `reviewer` subagents independently
re-derived every fact against the repo and live Gerrit, then the verdicts were
cross-checked against a separate main-agent pass. **Both vote MERGE.** All ten
documented findings hold; two carry caveats, several new nuances surfaced.

### 1243782 -- %posttrans scriptlet hardening

| Finding | Agent verdict | Note |
|---------|---------------|------|
| 1. Both failure modes real | CONFIRMED-WITH-CAVEAT | pre-patch went straight to `db upgrade` (no DB start/wait); `create_all` (database.py:31) builds no `alembic_version`, so re-running migrations on init-db DBs genuinely fails (DuplicateColumn; several migrations re-create enums). Caveat: stamp-head is exact only for DBs initialized by THIS release (all 13 migrations verified to match models.py); a DB init-db'd by an OLDER release lacks later migration columns |
| 2. 30x1s pg_isready loop is standard | CONFIRMED | bounded, fallthrough, no gating risk |
| 3. DB-down degrades loudly, not silently | CONFIRMED | probe silenced (2>/dev/null + grep) -> stamp skipped -> `db upgrade` fails loudly |
| 4. `sudo -u postgres psql -d quads` valid | CONFIRMED | root scriptlet, peer auth -> postgres role; quads-db listens on default socket matching pg_isready target; DB name matches `SQLALCHEMY_DATABASE_URI` |
| 5. Additive, happy path unchanged | CONFIRMED-WITH-CAVEAT | `start` on active unit no-op; migrated DBs short-circuit stamp. Caveat: "Risk: None" overstates -- cross-release stamp risk (below). Also: the doc's implied PATH-from-quads.sh rationale is wrong (quads.sh exports only SQLALCHEMY_DATABASE_URI), BUT flask comes from python3-flask hard Requires (/usr/bin/flask), so both flask calls resolve |

**New findings:**
1. **Cross-release silent-skip (agent, pc0.6):** an init-db DB created by an older release (no alembic_version) gets stamped at current head, permanently skipping migrations added since (e.g. `users.ssh_key` a3f8b2d91c4e, `schedules.move_source_cloud` 324bab5d5ac5). Irreversible once stamped; converts the old loud failure into a latent schema gap. Narrow (init-db installs are the manual/dev path; RPM installs run migrations) but real. Mitigation: release-note callout, or a schema-version reconciliation if ops cares. Not a blocker.
2. `systemctl start` failure does NOT abort (no `set -e` in scriptlets) -- pg_isready keeps failing, no stamp, `db upgrade` fails loudly. Same crash-on-failure semantics as pre-existing code. Not new.

**Vote: MERGE.**

**COPR / Fedora packaging-guideline cross-reference (2026-09-02):** verified against Fedora's RPM Scriptlets + Systemd guidelines and the actual COPR project (`quadsdev/python3-quads`, built from this `quads-dev` spec; chroots fedora-43/44/45/rawhide-x86_64).
- **COPR build-time: unaffected.** mock/rpmbuild never executes scriptlets; the patch only appends plain POSIX shell to the pre-existing `%posttrans` (`sh -n` clean), so build reproducibility in every chroot is untouched.
- **Consume-time on COPR-fedora: all commands supported.** `systemctl` (spec already calls it 20+ times, incl. `restart quads-server` in the same `%posttrans`); `sudo` (Fedora default base pkg, AND the pre-existing `%post` line 242 already runs `sudo -u postgres psql` on first install — no new support surface); `pg_isready`/`psql` (hard `Requires: postgresql`/`postgresql-server`, spec lines 77-78); `flask` CLI (hard `python3-flask` + `python3-flask-migrate`, lines 57/68); `seq`/`sleep`/`grep` (coreutils, base).
- **Guideline conformance:** `%posttrans` + `/var/lib/rpm-state/%{name}/upgrade_pending` marker is exactly Fedora's recommended "save state for %posttrans" recipe; the scriptlet's final `rm -rf` guarantees exit 0 (no new line is ever the last command), complying with the MUST-exit-zero rule. Two minor deltas, non-blocking: (1) with `AutoReq: no`, `sudo`/systemd/coreutils are not declared for the scriptlet (`Requires(posttrans): sudo` would be the tidy declaration); (2) the systemd guideline says upgrades "may only restart a running service, may not start it if off" — `systemctl start quads-db` starts a disabled DB, deliberately (migrations need it) and idempotently (no-op when running). Both are carry-over debt, not regressions.

### 1247770 -- harden dynamic content path handling (first-hand main-pass review 2026-09-02)

**Verdict: MERGE. Clean, vetted, merge-worthy.** Full line-by-line pass; third-pass review and ps2 test results stand.

**Code walk (change ps2, exact):**
- Single-segment route `/<page>`: `file` passed to `render_template` is a BASENAME from `os.walk(get_file_paths())` — never user input. User `page` only does substring selection. No traversal is possible through this route at all (user cannot inject a path). New code adds `except TemplateNotFound -> 404` (previously 500).
- Two-segment route `/<directory>/<page>`: Flask `<directory>` converter forbids `/`, so `directory` is exactly one segment; the only escaping segment is `..`. `safe_join(WEB_CONTENT_PATH, directory)` returns None for `..` -> 404 BEFORE any render. `os.path.join(directory, file)` with a non-`..` single segment + walk-derived basename stays inside WEB_CONTENT_PATH. Airtight: no file outside the content root can reach a loader.
- Encoded variants `%2f`/`%5c` never decode into a segment (Werkzeug preserves them) -> single-segment route, literal page string, 404 by no-match (tested).
- Defense-in-depth: Flask 3.x `DispatchingJinjaLoader` rejects `../` template names on this stack anyway, but safe_join does not depend on loader policy; tests assert 404 regardless.

**Impact (verified against production config):**
- `conf/quadsweb.yml`: `web_content_path: /opt/quads/web`, `web_exclude_dirs: .git static instack visual` — content listing ALREADY prunes instack in production, so `GET /<instack-file>` 404s via content route; the only instack route is `/instack/<file>` (instack_bp registered AFTER dynamic_content_bp, app.py:102/104), gated by 1246775. Complementary, not overlapping. No leak via dynamic content regardless of merge order.
- User-visible change: malformed paths now 404 instead of 500. Real pages unchanged.
- No auth, DB, or hot-path impact. Blueprint registration unchanged.

**Residual (all non-blocking / out of scope):**
- Substring `page in file` can render a same-basename root file when a nested file matches (pre-existing quirk).
- safe_join check sits inside the match loop though it only depends on `directory` — could be hoisted (cosmetic).
- Content renders through Jinja, so literal `{{` in a page is interpreted (pre-existing).
- Tests: 8 functions cover happy paths, both traversal classes, encoded variants, exclusion, static route. Adequate.

### 1243781 -- guard --add-schedule Jira block on plugin state -- **MERGED 2026-09-02 (ps3, merge 8c2c605)**

| Finding | Agent verdict | Note |
|---------|---------------|------|
| 1. Real crash: unconditional `conf["jira_url"]` KeyError | CONFIRMED | repo-wide grep: jira_url/username/password/token defined NOWHERE in conf/; `Config.__getitem__` raises KeyError for missing attrs. REPRODUCED live: `Config['jira_url']` -> KeyError with repo conf. Every successful --add-schedule crashed; the change also repairs `tests/cli/test_schedule.py::test_add_schedule` |
| 2. `jira_conf["url"]` bracket access intentional | CONFIRMED-WITH-CAVEAT | crash-on-misconfig is real but the KeyError is NOT a JiraException, so it escapes `except JiraException` as an uncaught traceback; "intentional" is an inference (mirrors old style) and diverges from the jira plugin's `.config.get("url")` convention. Non-blocking; fail-fast is still desirable |
| 3. Docs links stay on top-level conf | CONFIRMED | keys live only in conf/quads.yml:105,108; matches web twin schedules.py:41-42 |
| 4. `.get(..., "")` fallback | CONFIRMED | `[""]` instead of KeyError; mirrors schedules.py |
| 5. Migration note for top-level-config installs | CONFIRMED | shipped plugins.yml:88-98 already carries all fields with enabled:true; 2-line migration |

**New findings:**
1. **Guard branch untested (main pass+agent).** tests/cli/test_schedule.py runs against repo conf/ where `jira.enabled: true`, so the ACTUAL fix (skip when disabled) is never exercised; the guarded block executes in tests and degrades via post_request's catch-all Exception -> False + get_transitions -> []. The change adds no test. Non-blocking, but a follow-up unit test for the disabled branch would pin the fix.
2. `conf.plugins` is dereferenced unconditionally before the enabled check (cli.py:1642). If plugins.yml is entirely absent -> AttributeError instead of skip. Pre-existing pattern (cli.py:1069/1081 already read conf.plugins; RPM always ships plugins.yml). Not new breakage.
3. With `enabled: true` + basic auth and literal `${JIRA_USERNAME}` placeholders (config does no env substitution; placeholders are truthy), Jira() never raises JiraException -- misconfig surfaces as async network failure + "Failed to update Jira ticket" warning, so `exit(1)` only fires if keys are removed outright. Pre-existing semantics.
4. Guard consistency validated: plugin manager (manager.py:29) registers plugins only when `enabled: true`, so the CLI `enabled`-flag guard and the web side's dispatcher-presence guard are consistent -- no CLI/web divergence.

**Vote: MERGE.**

**Full in-depth review (2026-09-02, after 1243782 merged; change still ps1/NEW; CI green):**
Walked the complete `action_add_schedule` and every branch.

- **The fix is real and now the ONLY blocker of its kind:** `jira_url`/`jira_username`/`jira_password`/`jira_token` are defined NOWHERE in the shipped configs (grep-confirmed); `Config.__getitem__` raises KeyError for missing attrs (config.py); the parent code hit `conf["jira_url"]` unconditionally. Crash path reproduced live with the repo's Config. Every `--add-schedule` crashed on a stock install.
- **Guard placement verified:** `jira_conf = conf.plugins.get("jira", {})` + `if jira_conf.get("enabled", False)` wraps the entire block at correct indentation; `return 0` still reachable when disabled; no dangling branches.
- **Enabled-path behavior verified end-to-end:** with the shipped plugins.yml (enabled:true, url/username/password/token/ticket_queue present), Jira() constructs fine; BasicAuth from literal `${JIRA_USERNAME}`/`${JIRA_PASSWORD}` placeholders (Config does no env substitution) → request-time 401 → caught by post_request's broad `except` → False → "Failed to update Jira ticket" warning; get_transitions → [] → "Failed to update ticket status" warning. Degrades gracefully, no crash, CI passes (build 197).
- **Auth failure modes (Jira ctor, external/jira.py:47-57):** token mode missing token → JiraException → exit(1) (correct); basic mode missing username/password → JiraException → exit(1) (correct); missing `url` is a bare `jira_conf["url"]` KeyError that does NOT descend from JiraException → escapes as a raw traceback. Fail-fast still holds; cosmetic only. The web twin and ticketing plugin read the same plugins.jira section via .get, so this is an accepted local divergence.
- **Config-migration impact (the one real behavior change):** installs that configured Jira ONLY via top-level quads.yml keys (manually added `jira_url` etc., no plugins.jira section) previously worked and now silently lose `--add-schedule` Jira commenting (enabled defaults False). Behavior aligned with the web side (which already keys off the plugin dispatcher). Release-note item: migrate old top-level Jira config into `plugins.jira` in plugins.yml (shipped default already has it, enabled:true).
- **Defensive fallbacks match the codebase convention:** `conf.get("jira_docs_links", "").split(",")` is byte-identical to web `schedules.py:52-53`; template tolerates `[""]` (renders one blank line under the "more information here:" heading — cosmetic).
- **Event-loop reuse is safe:** `get_or_create_event_loop()` once (helpers.py:8), then sequential `run_until_complete` on distinct coroutines — legal; loop closed at process exit.
- **Reduced failure surface when disabled:** template-`open` FileNotFoundError and `ass.vlan` AttributeError candidates on the no-assignment path are now unreachable when Jira is off (previously every `--add-schedule` risked them even with Jira unused).
- **No new fragility:** `conf.plugins` is dereferenced unconditionally before the enabled check, but cli.py:1069/1081 already do the same for the foreman plugin; a missing plugins.yml breaks the CLI systemically, not newly.
- **Tests:** none added. Existing `test_schedule.py::test_add_schedule` runs with repo conf (jira.enabled:true) and exercises the enabled path incl. network degradation; the DISABLED branch (the actual fix) is uncovered. Recommended follow-up: a test asserting no Jira call when `enabled:false`.
- **Interaction with merged 1243782:** none — disjoint areas (CLI vs RPM scriptlet). Cherry-picks clean on current development (verified).

**Verdict: MERGE.** No defects found; two non-blocking notes (missing disabled-branch test; `Requires(posttrans)`-style declarative n/a here, but migrate-config release note).

**Colleague review disposition (2026-09-02):** 5 concerns triaged. ADDRESSED in working tree (unchanged behavior, better UX/testability): (a) url guard now raises CliException instead of an uncaught KeyError when Jira enabled without url; (b) `exit(1)` in the JiraException handler replaced with `raise CliException(str(ex))` (consistent with the file's own pattern; entrypoint logs + exit 2). REJECTED with reasons: (c) empty-string split `[""]` is harmless (template renders a blank line, no bullet/href) and identical to the web twin schedules.py:52-53, so changing only cli.py would diverge; (d) moving jira_docs_links reads into jira_conf would BREAK the feature since those keys live in quads.yml (lines 104-108), not plugins.yml - keep top-level, matching the web twin. TEST COVERAGE added (3 tests in tests/cli/test_schedule.py, all green with full tests/cli suite 191 passed): disabled -> Jira never constructed; enabled -> Jira constructed + post_comment awaited; enabled-without-url -> CliException. The Jira block only runs on the `--host-list` branch of add_schedule, so the tests drive that branch via a tmp_path host-list file.
