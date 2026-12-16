# QUADS 2.2.6 -> 3.0 Configuration Migration

Use this to migrate a QUADS 2.2.6 host's `/opt/quads/conf/` directory to the QUADS 3.0 config
layout before upgrading the RPM. QUADS 3.0 splits the old single `/opt/quads/conf/quads.yml`
into five files: `quads.yml`, `plugins.yml`, `quadsweb.yml`, `selfservice.yml`, and `oauth.yml`.

## What it does

* Reads the existing 2.2.6 `/opt/quads/conf/quads.yml` (and any existing `quadsweb.yml`,
  `selfservice.yml`) and seeds the QUADS 3.0 config set from it - host-specific values are
  carried over (email/IRC/webhook settings, Jira, Foreman, Badfish/IPMI, Juniper, VLAN/network
  settings, etc.), no values are hardcoded.
* Backs up **every existing target file** to `<name>.2.2.6` before replacing it, so
  `quads.yml` ends up as `quads.yml.2.2.6` as required.
* Skips values that 3.0 no longer honors (`default_wipe`, `ssm_enable_sched_window`,
  `foreman_default_ptable`/`default_medium`, legacy `jira_*`/`ipmi_*` keys) and always uses the
  3.0 release string for the email `user_agent`.
* Generates the missing `oauth.yml` (SSO settings) and prints the exact values an admin must
  fill in by hand (Google OAuth `client_id`/`client_secret` - copy from another working
  QUADS 3.0 host or your Google Cloud Console).
* Runs a sanity check: YAML parse of all five files, required keys, and value continuity
  against the 2.2.6 source.
* Saves the current crontab to `/root/crontab_2.2.6` before any crontab change.

## Requirements

* Run as **root** on the host being upgraded.
* System `python3` with `python3-pyyaml` only - no pip, no venv.
* Safe to run while the 2.2.6 quads server is still running: QUADS reads configuration at
  startup, and the RPM uses `%config(noreplace)` so the new files are kept on upgrade.

## Usage

```console
# Pre-flight: work on the live host, or test against a copy:
python3 quads2.2_to_3.0_config_migrate.py --dry-run

# Do the migration (writes configs, backs up originals, sanity check, crontab copy):
python3 quads2.2_to_3.0_config_migrate.py

# Then upgrade QUADS via dnf, e.g.:
#   dnf -y update quads
```

Options:

| Option | Description |
|---|---|
| `--conf-dir DIR` | Config directory (default `/opt/quads/conf`) |
| `--dry-run` | Print generated YAML and the plan, write nothing |
| `--check` | Sanity-check an already migrated config directory |
| `--update-crontab` | Prune obsolete `quads` entries from the host crontab in place |
| `--crontab-backup PATH` | Where to save the current crontab (default `/root/crontab_2.2.6`) |

## Crontab handling

The script never replaces the host crontab wholesale. It first saves it to
`/root/crontab_2.2.6`, and (only with `--update-crontab`) edits it in place: non-quads lines
and commented lines are preserved byte-for-byte, and only active `quads --<cmd>` lines whose
command no longer exists in QUADS 3.0 are removed. All standard 2.2.6 cron commands
(`--move-hosts`, `--validate-env`, `--notify`, `--regen-heatmap`, `--regen-instack`,
`--foreman-rbac`) still exist in 3.0, so on typical hosts nothing is dropped.

## Notes

* Do **not** restart the still-running 2.2.6 quads service between running this script and
  completing the `dnf` upgrade - it reads `/opt/quads/conf/quads.yml` at startup.
* After the script you must fill in `oauth.yml` `google_oauth.client_id`/`client_secret`
  (printed as a manual-action reminder) before enabling SSO.
* The script refuses to re-run once backups exist, so re-running after a mistake requires
  restoring the `.2.2.6` files.

## Migration script

```python
#!/usr/bin/env python3
"""Migrate a QUADS 2.2.6 config directory to QUADS 3.0 layout.

Reads the 2.2.6 single-file /opt/quads/conf/quads.yml, seeds the QUADS 3.0
config set (quads.yml, plugins.yml, quadsweb.yml, selfservice.yml, oauth.yml)
from it. Every existing target file is backed up to <name>.2.2.6 before being
replaced, so the legacy quads.yml ends up as quads.yml.2.2.6 as required.

Runs with system python3 + python3-pyyaml only. Safe to run while a 2.2.6
quads server is still up: the running process keeps its config in memory and
the new files are only used by QUADS 3.0 after the upgrade.

Crontab handling: this script never replaces the host crontab wholesale.
It first saves the current crontab (crontab -l) to /root/crontab_2.2.6
(--crontab-backup to change the path). With --update-crontab it then edits
the crontab in place: non-quads lines are preserved byte-for-byte, active
'quads --<cmd>' lines whose command no longer exists in QUADS 3.0 are
dropped, everything else is kept.

Usage:
    python3 quads2.2_to_3.0_config_migrate.py [--conf-dir DIR] [--dry-run] [--check] [--update-crontab]

Options:
    --conf-dir DIR      config directory (default /opt/quads/conf)
    --dry-run           print generated YAML, do not write anything
    --check             sanity-check an already migrated config directory
    --update-crontab    prune obsolete quads entries from the host crontab in place
"""

import argparse
import os
import re
import secrets
import subprocess
import sys

import yaml

DEFAULT_CONF_DIR = "/opt/quads/conf"

# Keys that existed in the 2.2.6 quads.yml and were moved to plugins.yml or
# dropped in 3.0. Their presence marks the file as 2.2.6 layout.
LEGACY_KEYS = [
    "mail_display_name",
    "mail_user_agent",
    "email_notify",
    "email_host",
    "report_cc",
    "irc_notify",
    "ircbot_ipaddr",
    "ircbot_port",
    "ircbot_channel",
    "webhook_notify",
    "webhook_url",
    "jira_url",
    "jira_auth",
    "jira_username",
    "jira_password",
    "jira_token",
    "foreman_unavailable",
    "foreman_url",
    "foreman_api_url",
    "foreman_username",
    "foreman_password",
    "foreman_default_os",
    "foreman_default_ptable",
    "foreman_default_medium",
    "foreman_default_boot_order",
    "foreman_rbac_exclude",
    "ipmi_username",
    "ipmi_password",
    "junos_username",
    "default_wipe",
]

# QUADS 3.0 quads.yml keys in file order, with shipped defaults.
# Keep in sync with conf/quads.yml.
QUADS_DEFAULTS = {
    "spare_pool_name": "cloud01",
    "spare_pool_description": "Spare Pool",
    "spare_pool_owner": "quads",
    "domain": "example.com",
    "log": "/opt/quads/log/quads.log",
    "quads_base_url": "http://127.0.0.1:5000/",
    "quads_url": "https://quads.scalelab.example.com",
    "quads_request_url": None,
    "quads_request_deadline_day": None,
    "quads_api_username": "apiuser@example.com",
    "quads_api_password": "password",
    "badfish_interfaces_path": "/opt/quads/conf/idrac_interfaces.yml",
    "exclude_hosts": "cyclades|s4810|z9000|5548|foreman|c08-h30-r630|c08-h05-r930|b08-|e05-h25|zfs01",
    "json_web_path": "/opt/quads/web/instack",
    "json_retention_days": 0,
    "untouchable_hosts": "foreman.example.com c08-h30-r630.example.com",
    "infra_location": "rdu2",
    "ipmi_cloud_username": "quads",
    "ipmi_cloud_password": "password",
    "ipmi_cloud_username_id": 4,
    "ipmi_reset_sleep": 10,
    "pdu_management": False,
    "openstack_management": False,
    "openshift_management": False,
    "validation_grace_period": 120,
    "sw_vlan_first": 1100,
    "models": "R620,R630,R640,R650,R660,R6625,R760,R930,R730XD,FC640,DL360,6018R,6048R,1029U-TRTP,1029U-TN10RT,1029P,5039MS,6049P",
    "cloud_reservation_lock": 48,
    "quads_notify_until_extended": True,
    "jira_docs_links": "http://wiki.example.com/faq/,http://wiki.example.com/usage/,http://docs.example.com/wiki/ScaleLabTipsAndTricks",
    "jira_vlans_docs_links": "http://wiki.example.com/vlans/,http://wiki.example.com/public-vlans/",
    "default_pxe_interface": "em2",
    "omit_network_move": None,
}

# QUADS 3.0 plugins.yml structure with shipped defaults.
# Keep in sync with conf/plugins.yml.
PLUGINS_DEFAULTS = {
    "slack": {"enabled": False, "webhook_url": ""},
    "gchat": {"enabled": False, "webhook_url": ""},
    "irc": {"enabled": False, "server": "", "port": 6667, "ssl": False, "default_channel": "#quads"},
    "aws": {
        "enabled": False,
        "region": "us-east-1",
        "access_key": "",
        "secret_key": "",
        "default_ami": "",
        "subnet_id": "",
        "security_group_ids": [],
        "key_name": "",
        "max_instances": 50,
    },
    "ibm_cloud": {
        "enabled": False,
        "api_key": "",
        "region": "us-south",
        "vpc_id": "",
        "subnet_id": "",
        "resource_group_id": "",
        "ssh_key_id": "",
        "default_image_id": "",
        "default_profile": "cx2-2x4",
        "max_instances": 50,
    },
    "email": {
        "enabled": True,
        "mail_display_name": "QUADS Scheduler",
        "smtp_host": "",
        "smtp_port": 25,
        "from_address": "",
        "reply_to": "",
        "user_agent": "Rufus Postman 3.0.0",
        "report_cc": "",
    },
    "badfish": {"enabled": True, "ipmi_username": "", "ipmi_password": ""},
    "foreman": {
        "enabled": True,
        "url": "",
        "api_url": "",
        "username": "",
        "password": "",
        "token": "",
        "default_os": "RHEL 7",
        "default_boot_order": "foreman",
        "rbac_exclude": None,
        "rbac_user_mail": None,
        "rbac_auth_source_id": 1,
    },
    "standard": {"enabled": True, "ipmi_credential_retries": 3, "ipmi_credential_retry_delay": 10},
    "juniper": {"enabled": True, "username": ""},
    "jira": {
        "enabled": True,
        "auth_type": "basic",
        "url": "",
        "username": "",
        "password": "",
        "token": "",
        "ticket_queue": "SCALELAB",
    },
    "environment": {"enabled": True},
    "cloudcmd": {"enabled": True},
    "clouddata": {"enabled": True},
}

# QUADS 3.0 quadsweb.yml keys with shipped defaults.
# Keep in sync with conf/quadsweb.yml.
WEB_DEFAULTS = {
    "web_content_path": "/opt/quads/web",
    "web_exclude_dirs": ".git static instack visual",
    "visual_web_dir": "/opt/quads/web/visual",
    "ticket_url": "https://issues.example.com/browse",
    "ticket_queue": "SCALELAB",
    "lab_name": "Lab",
    "show_gpu": True,
    "nic_vendors": ["Mellanox Technologies", "Broadcom Inc. and subsidiaries", "Intel Corporation"],
}

# QUADS 3.0 selfservice.yml keys with shipped defaults.
# Keep in sync with conf/selfservice.yml. ssm_enable_sched_window was dropped.
SS_DEFAULTS = {
    "ssm_enable": True,
    "ssm_host_limit": 10,
    "ssm_default_lifetime": 5,
    "ssm_user_cloud_limit": 3,
    "ssm_jira_create_ticket": False,
    "ssm_deadline_day": "sunday",
    "ssm_deadline_hour": 21,
    "ssm_description_prefix": "[SSM]",
    "require_auth_provider": False,
}

# Commands valid against QUADS 3.0 quads CLI, for the crontab sanity check.
QUADS3_COMMANDS = {
    "move-hosts",
    "validate-env",
    "notify",
    "regen-heatmap",
    "regen-instack",
    "foreman-rbac",
    "conf-check",
}


def load_yaml(path, required=False):
    if not os.path.isfile(path):
        if required:
            raise SystemExit("ERROR: required file not found: %s" % path)
        return None
    with open(path) as fh:
        return yaml.safe_load(fh) or {}


def is_legacy_layout(conf):
    return any(key in conf for key in LEGACY_KEYS)


def build_quads(old, web_conf, ss_conf):
    data = dict(QUADS_DEFAULTS)
    data.update({k: v for k, v in old.items() if k in QUADS_DEFAULTS})
    return data


def build_plugins(old, web_conf):
    plugins = {name: dict(cfg) for name, cfg in PLUGINS_DEFAULTS.items()}
    domain = old.get("domain") or ""
    plugins["email"].update(
        {
            "enabled": bool(old.get("email_notify", True)),
            "smtp_host": old.get("email_host", ""),
            "mail_display_name": old.get("mail_display_name", plugins["email"]["mail_display_name"]),
            # user_agent is the release version string - always the 3.0 value,
            # never the stale 2.2.6 one
            "from_address": "quads@%s" % domain if domain else "",
            "reply_to": "dev-null@%s" % domain if domain else "",
            "report_cc": old.get("report_cc", ""),
        }
    )
    plugins["irc"].update(
        {
            "enabled": bool(old.get("irc_notify", False)),
            "server": old.get("ircbot_ipaddr", ""),
            "port": int(old.get("ircbot_port", 6667)),
            "default_channel": old.get("ircbot_channel") or "#quads",
        }
    )
    plugins["gchat"].update(
        {
            "enabled": bool(old.get("webhook_notify", False)),
            "webhook_url": old.get("webhook_url", ""),
        }
    )
    plugins["jira"].update(
        {
            "auth_type": old.get("jira_auth", "basic"),
            "url": old.get("jira_url", ""),
            "username": old.get("jira_username", ""),
            "password": old.get("jira_password", ""),
            "token": old.get("jira_token", ""),
            "ticket_queue": (web_conf or {}).get("ticket_queue", plugins["jira"]["ticket_queue"]),
        }
    )
    plugins["foreman"].update(
        {
            "enabled": not bool(old.get("foreman_unavailable", False)),
            "url": old.get("foreman_url", ""),
            "api_url": old.get("foreman_api_url", ""),
            "username": old.get("foreman_username", ""),
            "password": old.get("foreman_password", ""),
            "default_os": old.get("foreman_default_os", "RHEL 7"),
            "default_boot_order": old.get("foreman_default_boot_order", "foreman"),
            "rbac_exclude": old.get("foreman_rbac_exclude"),
        }
    )
    plugins["badfish"].update(
        {
            "ipmi_username": old.get("ipmi_username", ""),
            "ipmi_password": old.get("ipmi_password", ""),
        }
    )
    plugins["juniper"].update({"username": old.get("junos_username", "")})
    return plugins


def build_web(old, web_conf):
    data = dict(WEB_DEFAULTS)
    data.update({k: v for k, v in (web_conf or {}).items() if k in WEB_DEFAULTS})
    return data


def build_selfservice(old, ss_conf):
    data = dict(SS_DEFAULTS)
    data.update({k: v for k, v in (ss_conf or {}).items() if k in SS_DEFAULTS})
    return data


def build_oauth(old):
    domain = old.get("domain") or ""
    return {
        "google_oauth": {
            "client_id": "",
            "client_secret": "",
            "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
            "client_kwargs": {"scope": "openid email profile"},
        },
        "oauth_settings": {
            "flask_secret_key": secrets.token_urlsafe(32),
            "allowed_domains": [domain] if domain else [],
            "session_lifetime_hours": 24,
            "remember_me_duration_days": 30,
        },
    }


def dump_yaml(title, data):
    text = yaml.safe_dump(data, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return "# Generated by quads2.2_to_3.0_config_migrate.py - %s\n%s" % (title, text)


def generate(old, web_conf, ss_conf):
    return {
        "quads.yml": dump_yaml("quads.yml (3.0)", build_quads(old, web_conf, ss_conf)),
        "plugins.yml": dump_yaml("plugins.yml (3.0)", {"plugins": build_plugins(old, web_conf)}),
        "quadsweb.yml": dump_yaml("quadsweb.yml (3.0)", build_web(old, web_conf)),
        "selfservice.yml": dump_yaml("selfservice.yml (3.0)", build_selfservice(old, ss_conf)),
        "oauth.yml": dump_yaml("oauth.yml (3.0)", build_oauth(old)),
    }


def _get_dotted(data, dotted):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


BOOL_INVERT = object()


def validate_generated(files, old):
    """Parse generated files and run continuity/required-key checks.

    Returns list of (level, message): level is 'warn' or 'error'.
    """
    findings = []

    for name, text in files.items():
        try:
            yaml.safe_load(text)
        except yaml.YAMLError as exc:
            findings.append(("error", "%s: invalid YAML: %s" % (name, exc)))
    if any(level == "error" for level, _ in findings):
        return findings

    targets = {name: yaml.safe_load(text) for name, text in files.items()}
    plugins = _get_dotted(targets, "plugins") or {}
    if not isinstance(plugins, dict):
        plugins = {}

    def check(filename, dotted, present, level="error"):
        cur = _get_dotted(targets.get(filename, {}), dotted)
        if cur is None:
            findings.append((level, "missing %s.%s" % (filename, dotted)))
            return
        if not present and not cur:
            findings.append(("warn", "%s.%s is empty" % (filename, dotted)))

    email = plugins.get("email", {})
    foreman = plugins.get("foreman", {})
    check("quads.yml", "domain", bool(old.get("domain")))
    check("plugins.yml", "plugins.email.report_cc", bool(old.get("report_cc")))
    if email.get("enabled", True):
        check("plugins.yml", "plugins.email.smtp_host", bool(old.get("email_host")))
        check("plugins.yml", "plugins.email.from_address", bool(old.get("domain")))
    if foreman.get("enabled", True):
        check("plugins.yml", "plugins.foreman.url", bool(old.get("foreman_url")))
        check("plugins.yml", "plugins.foreman.api_url", bool(old.get("foreman_api_url")))
    check("oauth.yml", "oauth_settings.flask_secret_key", True)
    check("oauth.yml", "oauth_settings.allowed_domains", bool(old.get("domain")))

    continuity = [
        ("plugins.yml", "plugins.email.enabled", "email_notify", bool),
        ("plugins.yml", "plugins.email.smtp_host", "email_host", str),
        ("plugins.yml", "plugins.email.mail_display_name", "mail_display_name", str),
        ("plugins.yml", "plugins.email.report_cc", "report_cc", str),
        ("plugins.yml", "plugins.irc.enabled", "irc_notify", bool),
        ("plugins.yml", "plugins.irc.server", "ircbot_ipaddr", str),
        ("plugins.yml", "plugins.irc.port", "ircbot_port", int),
        ("plugins.yml", "plugins.irc.default_channel", "ircbot_channel", str),
        ("plugins.yml", "plugins.gchat.enabled", "webhook_notify", bool),
        ("plugins.yml", "plugins.gchat.webhook_url", "webhook_url", str),
        ("plugins.yml", "plugins.jira.auth_type", "jira_auth", str),
        ("plugins.yml", "plugins.jira.url", "jira_url", str),
        ("plugins.yml", "plugins.jira.username", "jira_username", str),
        ("plugins.yml", "plugins.jira.password", "jira_password", str),
        ("plugins.yml", "plugins.jira.token", "jira_token", str),
        ("plugins.yml", "plugins.foreman.enabled", "foreman_unavailable", BOOL_INVERT),
        ("plugins.yml", "plugins.foreman.url", "foreman_url", str),
        ("plugins.yml", "plugins.foreman.api_url", "foreman_api_url", str),
        ("plugins.yml", "plugins.foreman.username", "foreman_username", str),
        ("plugins.yml", "plugins.foreman.password", "foreman_password", str),
        ("plugins.yml", "plugins.foreman.default_os", "foreman_default_os", str),
        ("plugins.yml", "plugins.foreman.default_boot_order", "foreman_default_boot_order", str),
        ("plugins.yml", "plugins.foreman.rbac_exclude", "foreman_rbac_exclude", str),
        ("plugins.yml", "plugins.badfish.ipmi_username", "ipmi_username", str),
        ("plugins.yml", "plugins.badfish.ipmi_password", "ipmi_password", str),
        ("plugins.yml", "plugins.juniper.username", "junos_username", str),
    ]
    for filename, dotted, legacy_key, cast in continuity:
        old_value = old.get(legacy_key)
        if old_value is None:
            continue
        new_value = _get_dotted(targets.get(filename, {}), dotted)
        if new_value is None:
            continue  # missing key already reported by check()
        if cast is BOOL_INVERT:
            if isinstance(old_value, str):
                old_value = old_value.strip().lower() in ("true", "1", "yes", "on")
            old_value = not bool(old_value)
        elif cast is bool:
            if isinstance(old_value, str):
                old_value = old_value.strip().lower() in ("true", "1", "yes", "on")
        elif cast is int:
            try:
                old_value = int(old_value)
            except (TypeError, ValueError):
                continue
        if str(old_value) != str(new_value):
            findings.append(
                ("error", "continuity failed: %s -> %r (expected %r)" % (legacy_key, new_value, old_value))
            )

    for key in ("quads.yml", "plugins.yml", "quadsweb.yml", "selfservice.yml", "oauth.yml"):
        if key not in targets:
            findings.append(("error", "%s not generated" % key))
    return findings


def _crontab_lines():
    """Return active crontab lines, or None if no crontab/not readable."""
    try:
        out = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    except (subprocess.SubprocessError, FileNotFoundError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.splitlines()


def _quads_cmd(line):
    """Return the 'quads --<cmd>' token of an active crontab line, else None."""
    match = re.search(r"quads\s+--([a-z0-9-]+)", line)
    return match.group(1) if match else None


def backup_crontab(path):
    """Save the current crontab to path. Returns (ok, message). Never overwrites an existing backup."""
    if path is None:
        return True, ""
    lines = _crontab_lines()
    if lines is None:
        return False, "crontab: no crontab installed or not readable - nothing saved"
    if os.path.exists(path):
        return False, "crontab: backup %s already exists - keeping it, not overwriting" % path
    try:
        with open(path, "w") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as exc:
        return False, "crontab: could not write backup %s: %s" % (path, exc)
    return True, "crontab: saved current crontab to %s (%d lines)" % (path, len(lines))


def migrate_crontab(dry_run=False):
    """Prune active crontab 'quads --<cmd>' entries unknown to QUADS 3.0.

    Non-quads lines (and commented lines) are preserved byte-for-byte.
    Returns a list of report lines.
    """
    report = []
    lines = _crontab_lines()
    if lines is None:
        return ["crontab: not readable or empty; left untouched"]
    kept, dropped = [], []
    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            kept.append(line)
            continue
        cmd = _quads_cmd(line)
        if cmd is None:
            kept.append(line)
        elif cmd in QUADS3_COMMANDS:
            kept.append(line)
        else:
            dropped.append((cmd, line.strip()))
    for cmd, line in dropped:
        report.append("crontab: dropping obsolete quads entry: --%s (%s)" % (cmd, line))
    if not dropped:
        report.append("crontab: no obsolete quads entries; nothing to change")
    if dropped and not dry_run:
        new_text = "\n".join(kept) + "\n"
        try:
            subprocess.run(["crontab", "-"], input=new_text, text=True, check=True, timeout=10)
            report.append("crontab: updated in place (%d obsolete line(s) removed)" % len(dropped))
        except (subprocess.SubprocessError, FileNotFoundError) as exc:
            report.append("crontab: WARNING could not install updated crontab: %s" % exc)
    return report


def sanity_check(old, files):
    findings = validate_generated(files, old)
    errors = [m for level, m in findings if level == "error"]
    warns = [m for level, m in findings if level == "warn"]
    if errors:
        print("SANITY CHECK FAILED:")
        for msg in errors:
            print("  ERROR: %s" % msg)
        for msg in warns:
            print("  WARN: %s" % msg)
        return 1
    print("Sanity check passed: all 5 config files parse and migrated values match.")
    for msg in warns:
        print("  WARN: %s" % msg)
    return 0


def manual_actions(files, conf_dir):
    """Values with no 2.2.6 source that an admin must fill in after migrating."""
    oauth = yaml.safe_load(files["oauth.yml"])
    plugins = yaml.safe_load(files["plugins.yml"])["plugins"]
    actions = []

    if not oauth["google_oauth"]["client_id"] or not oauth["google_oauth"]["client_secret"]:
        actions.append(
            "  %s\n"
            "    google_oauth.client_id      (currently empty) - set to your Google OAuth client ID\n"
            "    google_oauth.client_secret  (currently empty) - set to your Google OAuth client secret\n"
            "    Copy both from another working QUADS 3.0 host or from your Google Cloud Console OAuth client.\n"
            "    allowed_domains and flask_secret_key are already generated by this script."
            % os.path.join(conf_dir, "oauth.yml")
        )
    if plugins["foreman"]["enabled"] and not plugins["foreman"]["token"]:
        actions.append(
            "  %s\n"
            "    plugins.foreman.token (currently empty) - leave empty for username/password auth,\n"
            "    or set it if your Foreman API uses token auth." % os.path.join(conf_dir, "plugins.yml")
        )
    return actions


def print_manual_actions(files, conf_dir):
    actions = manual_actions(files, conf_dir)
    if not actions:
        return
    print("\n" + "=" * 70)
    print("Manual action required after migration - no 2.2.6 source for these:")
    for action in actions:
        print(action)
    print("=" * 70)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Migrate QUADS 2.2.6 config to QUADS 3.0 layout")
    parser.add_argument(
        "--conf-dir", default=DEFAULT_CONF_DIR, help="config directory (default %s)" % DEFAULT_CONF_DIR
    )
    parser.add_argument("--dry-run", action="store_true", help="print generated YAML, do not write anything")
    parser.add_argument("--check", action="store_true", help="sanity-check an already migrated config directory")
    parser.add_argument(
        "--update-crontab",
        action="store_true",
        help="prune obsolete quads entries from host crontab in place (never touches non-quads lines)",
    )
    parser.add_argument(
        "--crontab-backup",
        default="/root/crontab_2.2.6",
        help="save the current crontab here before any changes (default /root/crontab_2.2.6)",
    )
    args = parser.parse_args(argv)

    conf_dir = args.conf_dir
    quads_path = os.path.join(conf_dir, "quads.yml")
    backup_path = quads_path + ".2.2.6"

    if args.check:
        old = load_yaml(backup_path)
        if not old:
            print("note: %s not found - value continuity checks against the 2.2.6 file are skipped" % backup_path)
        files = {}
        for name in ("quads.yml", "plugins.yml", "quadsweb.yml", "selfservice.yml", "oauth.yml"):
            path = os.path.join(conf_dir, name)
            if not os.path.isfile(path):
                print("SANITY CHECK FAILED: %s not found" % path)
                return 1
            files[name] = open(path).read()
        rc = sanity_check(old or {}, files)
        for line in migrate_crontab(dry_run=True):
            print(line)
        return rc

    old = load_yaml(quads_path, required=True)
    if not is_legacy_layout(old):
        print("ERROR: %s does not contain 2.2.6-only keys; looks like 3.0 layout already. Nothing to do." % quads_path)
        return 1

    web_conf = load_yaml(os.path.join(conf_dir, "quadsweb.yml"), required=False)
    ss_conf = load_yaml(os.path.join(conf_dir, "selfservice.yml"), required=False)
    files = generate(old, web_conf, ss_conf)

    if args.dry_run:
        for name in ("quads.yml", "plugins.yml", "quadsweb.yml", "selfservice.yml", "oauth.yml"):
            print("\n===== %s =====" % name)
            sys.stdout.write(files[name])
        planned = []
        for name in files:
            path = os.path.join(conf_dir, name)
            if os.path.exists(path):
                planned.append("%s -> %s.2.2.6" % (path, path))
        print("DRY RUN: no files written.")
        if planned:
            print("DRY RUN: would back up:\n  %s" % "\n  ".join(planned))
        else:
            print("DRY RUN: no existing files to back up.")
        print_manual_actions(files, conf_dir)
        print("DRY RUN: would save current crontab to %s" % args.crontab_backup)
        for line in migrate_crontab(dry_run=True):
            print("DRY RUN: " + line)
        return 0

    # Refuse to run when any backup already exists: keeps re-runs harmless.
    conflicting = []
    for name in files:
        backup = os.path.join(conf_dir, name + ".2.2.6")
        if os.path.exists(backup):
            conflicting.append(backup)
    if conflicting:
        for backup in conflicting:
            print("ERROR: backup already exists: %s" % backup)
        print("Remove the backup(s) manually if you really want to re-run the migration.")
        return 1

    # Back up any existing target file, then write the new one.
    for name, text in files.items():
        path = os.path.join(conf_dir, name)
        if os.path.exists(path):
            backup = path + ".2.2.6"
            os.rename(path, backup)
            print("backed up %s -> %s" % (path, backup))
        with open(path, "w") as fh:
            fh.write(text)
        print("wrote %s" % path)

    print_manual_actions(files, conf_dir)
    rc = sanity_check(old, files)
    if rc != 0:
        return rc
    backup_ok, backup_msg = backup_crontab(args.crontab_backup)
    print(backup_msg)
    if not backup_ok and args.update_crontab:
        print("crontab: skipping prune (--update-crontab) because the backup could not be made")
        return 0
    for line in migrate_crontab(dry_run=not args.update_crontab):
        print(line)
    if not args.update_crontab:
        print("crontab: left untouched (re-run with --update-crontab to prune obsolete quads entries)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

```
