# Patchset Review: fix: harden dynamic content path handling

**Change**: [#1247770](https://review.gerrithub.io/c/quadsproject/quads/+/1247770) -- +97/-2 across 2 files
**Files**: `src/quads/web/blueprints/dynamic_content.py` (modified), `tests/web/test_dynamic_content.py` (new)
**Fixes**: [quadsproject/quads#710](https://github.com/quadsproject/quads/issues/710)

## Verdict: Good fix, merge-worthy with two actionable items

The patch correctly addresses issue #710. The `safe_join` usage is sound
(verified against Werkzeug source: returns `None` on traversal, line 162 of
`werkzeug/security.py`). The `TemplateNotFound` catch is proper
defense-in-depth. Code is clean, follows SOLID, and DRY is fine at this scale.

## Findings

### 1. `instack.py` has the same un-hardened pattern (High, separate follow-up)

`instack.py:17-18` uses bare `os.path.join(WEB_CONTENT_PATH, "instack", file)`
where `file` is user-controlled from the URL. No `safe_join`, no
`TemplateNotFound` catch. While Flask's `<file>` converter rejects `/`, a `..`
segment is valid and `os.path.join("/base/instack", "..")` resolves to `/base`.
This is the same class of bug this patch fixes.

**Recommendation**: Follow-up patchset applying equivalent hardening to
`instack.py`.

### 2. No traversal test for route 2 (Medium, gap in this patchset)

The `/<directory>/<page>` route is where `safe_join` was actually added, but
the tests only cover traversal on route 1 (`/<page>`). Missing:

- `GET /../sub/index` (traversal in directory segment)
- `GET /..%2fsub/index` (encoded traversal in directory segment)

This is the main gap. A test like `test_directory_traversal_returns_404`
hitting the second route would close it.

**Recommendation**: Add traversal tests targeting the second route in this
patchset.

### 3. `safe_join`/`relpath` round-trip is over-engineered (Minor)

The current code does:

```python
template = safe_join(WEB_CONTENT_PATH, directory, file)
return render_template(os.path.relpath(template, WEB_CONTENT_PATH))
```

Since only `directory` is user-controlled (and `file` comes from `os.walk`), a
simpler approach:

```python
if safe_join(WEB_CONTENT_PATH, directory) is None:
    return abort(404)
return render_template(os.path.join(directory, file))
```

This validates `directory` alone, avoids the absolute-then-relative round-trip,
and keeps the original `render_template` pattern.

**Recommendation**: Simplify if revisiting.

### 4. `EXCLUDE_DIRS` not patched in tests (Minor)

Tests never patch `EXCLUDE_DIRS`. It currently works by accident because the
YAML config loads `".git static instack visual"` as a string, and Python's `in`
operator does substring matching. If config is absent, `EXCLUDE_DIRS` is `None`
and `get_file_paths` crashes with `TypeError`.

**Recommendation**: Patch `EXCLUDE_DIRS` to a known list value in the test
fixture.

### 5. Fixture teardown not crash-safe (Nit)

The module-scoped `app` fixture manually saves/restores globals in a `yield`
teardown. If `create_app()` raises, the restore block never runs. A
`try/finally` around the yield would be safer. Low blast radius since this is
the only module using these fixtures.

**Recommendation**: Wrap yield in try/finally.

### 6. `if page in file` substring match (Info, pre-existing)

`/ind` matches `index.html`, `/dex` matches `index.html`, etc. Not introduced
by this patch and not a security issue (only matches files already inside
`WEB_CONTENT_PATH`). Worth noting for a future cleanup.

**Recommendation**: Out of scope, future cleanup.

## Summary

| # | Finding | Severity | Action |
|---|---------|----------|--------|
| 1 | `instack.py` same vulnerability | High | Follow-up patchset |
| 2 | No traversal test for route 2 | Medium | Add test in this patchset |
| 3 | `safe_join`/`relpath` simplification | Minor | Simplify if revisiting |
| 4 | `EXCLUDE_DIRS` not patched in tests | Minor | Patch to known value |
| 5 | Fixture teardown crash-safety | Nit | try/finally |
| 6 | Substring match quirk | Info | Pre-existing, future |

Items 1-2 are worth addressing before merge. The rest are non-blocking.
