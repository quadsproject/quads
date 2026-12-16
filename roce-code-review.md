RoCE feature - how to read the guidance document (roce-feat.md v2)
====================================================================

This is a plain-text summary for a Gerrit discussion. The full research lives
in the repo file roce-feat.md (markdown). Read that file for details, evidence
and file:line references; this note only tells you how to read it and what the
key decisions are.

WHAT THE DOCUMENT SAYS

The patchset (1243988, currently 4 files, +1284 lines) ships RoCE support for
Juniper switches as a standalone argparse program under tools/roce.py plus a
vendor library under tools/external/juniper_roce.py. The proposal in the
document is to keep all of the functionality but move it into the QUADS 3.0
plugin architecture:

1. The feature becomes an operation of --mod-switch-conf, the existing
   ad-hoc switch configuration command. No new standalone tool is shipped.

2. The new CLI surface is:

     quads --mod-switch-conf --roce --roce-action install --sw <ip>
     quads --mod-switch-conf --roce --roce-action install --sw-list <file>
     quads --mod-switch-conf --roce --roce-action uninstall --sw <ip>
     quads --mod-switch-conf --roce --roce-action uninstall --sw-list <file>
     quads --mod-switch-conf --roce --roce-action configure --host <h> --interfaces em1,em3 [--dry-run]
     quads --mod-switch-conf --roce --roce-action remove    --host <h> --interfaces em1,em3 [--dry-run]

   --roce is the primary selector. --roce-action takes one of the four
   operation names as its value. --host and --dry-run are reused unchanged.

3. Placement mirrors the dayzero repository structure but not the dayzero
   runtime:

   - Vendor library moves verbatim to plugins/builtin/roce/juniper.py. It is
     a library package, not a plugin category; no discovery change is needed.
   - SwitchPlugin gains one non-abstract roce() method (default returns False
     so external site plugins keep loading; an abstract method would break
     them silently).
   - SwitchDispatcher gains a roce() passthrough.
   - JuniperSwitchPlugin implements roce() using the moved library; a second
     switch vendor is a second plugin, not a second dispatch site.

4. Why not dayzero as runtime: dayzero runs once per released cloud from
   tools/notify.py, is cloud-level only, is non-fatal by design, and cannot be
   re-run or see host/interface context. RoCE install is switch-level and
   configure/remove is per-host at allocation time. The validator category
   (operator-invoked via --validate-env) is the real precedent for
   deterministic operator-run actions.

KEY POINTS TO SIGNAL IN REVIEW

5. The unrelated badfish delta that was in earlier revisions is gone:
   commit 7b26bcb (iDRAC "already committed" fix) is now merged into
   development, and the current revision sits directly on it. Effective patch
   surface is only the four RoCE files. Nothing further to split.

6. One naming trap: Interface.vendor is the NIC vendor (from lshw), not the
   switch vendor. Do not dispatch the switch CLI dialect on it. The active
   switch plugin is the honest switch-vendor signal.

7. The commit message claims a "verify" action that does not exist. The
   implementation has exactly install/uninstall/configure/remove. Correct the
   message.

8. The design keeps everything additive: no schema migration (the roce_capable
   field is deferred; a NIC-vendor gate or an explicit operator flag covers the
   need), no new plugin category, no dayzero wiring, no dispatcher model
   change. That is what keeps 3.0 testing unperturbed.

WHAT THE IMPLEMENTATION GUIDE (section 7) ASKS THE AUTHOR TO DO

9. Verify the patch is rebased on current development first.

10. git-mv the vendor library to plugins/builtin/roce/ keeping the Junos
    command tables byte-identical.

11. Add the non-abstract SwitchPlugin.roce() default and the dispatcher
    passthrough.

12. Add the parser arguments, plus a one-line gate in cli/main.py so that
    --roce without --mod-switch-conf errors instead of being silently ignored
    by the default command view.

13. Branch action_mod_switch_conf on --roce and implement the validation
    matrix: RoCE and --change/--nicN are mutually exclusive; install/uninstall
    need exactly one of --sw or --sw-list; configure/remove need --host and
    --interfaces. Validation errors exit 2 like all other missing-option
    cases.

14. Return integer exit codes (0 success, 1 failure, raise on validation);
    do not return a bool. The current legacy branch already discards the
    dispatcher return value, and bool is an int subclass, so a naive return
    would make failures exit 0. This is called out as a real bug to avoid
    copying.

15. Port the tests to tests/plugins/test_switch_roce.py. Keep the valuable
    cases: idempotent skip, base-config required, per-switch session reuse,
    interface-name validation, dry-run with no SSH, continue on per-interface
    error, and multi-switch partial failure (one switch fails, the other still
    applied). Replace the failure tests that count expect() calls with
    command-identity injection (raise on the "commit" sendline).

16. Rewrite docs/quads-roce-setup.md for the quads CLI, add a deprecation note
    mapping each old standalone command to its replacement, update README, and
    fix the commit message.

GUARD RAILS (section 7, "allowed" list)

17. The final diff is limited to: cli/parser.py, cli/main.py, cli/cli.py,
    plugins/interfaces/switch.py, plugins/dispatchers/switch.py,
    plugins/builtin/switches/juniper.py, the new plugins/builtin/roce/
    package, tests/plugins/test_switch_roce.py plus tests/cli additions,
    docs/quads-roce-setup.md and README.md, and the three deletions
    (tools/roce.py, tools/external/juniper_roce.py, tests/tools/test_roce.py).

18. Forbidden in this change: models/migrations, discovery/app wiring,
    dayzero/notify, structural conf/plugins.yml changes, keeping the
    standalone tool as a shim, touching the legacy --change/--nicN behavior.

OPEN QUESTIONS FOR THE AUTHOR/REVIEWERS

19. Flag surface: locked as --roce (primary, store_true) plus --roce-action
    with choices install/uninstall/configure/remove. One choices= argument was
    chosen over four secondary --roce-* flags because it matches the existing
    sub-mode idiom (--export, --qinq, --boot-mode), keeps help/docs/tests at a
    single argument, extends to future operations by adding one choice string,
    and gets invalid-value rejection from argparse for free. The action branch
    reads the same roce_action value regardless, so this is a parser-only
    decision. The four-flag form remains an acceptable alternative if a
    reviewer prefers it, the implementation is unaffected.

20. Exit-code behavior for the existing --change/--nicN path: it currently
    exits 0 even when the switch plugin fails. The document fixes this for the
    RoCE branch only and leaves the legacy behavior unchanged. If reviewers
    want the legacy path fixed too, that is a one-line follow-up, not part of
    this change.

21. The docs' earlier "update roce.py to select the implementation based on
    switch vendor" instruction is obsolete: vendor selection is the plugin
    itself. If a second vendor joins later, the plan adds an explicit
    --switch-plugin selection knob (post-3.0) but never Interface.vendor
    routing.

SUMMARY FOR A REVIEWER

22. Functionality is sound and worth keeping; the change wants to relocate it,
    not rewrite it. The three architectural objections to the current shape:
    standalone tool in the legacy tools/ area, god-class orchestration, and a
    docs-specified third dispatch site. The proposed shape resolves all three
    with additive changes only. Approve the direction; review the
    implementation section as the checklist.
