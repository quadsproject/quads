import importlib.util
import logging
import os
import sys
from dataclasses import dataclass, field

import yaml
from rich.table import Table

from quads.config import QUADS_CONF_DIR
from quads.helpers.console import make_console

logger = logging.getLogger(__name__)

EXPECTED_FILES = [
    "quads.yml",
    "quadsweb.yml",
    "selfservice.yml",
    "plugins.yml",
    "oauth.yml",
]

DEFAULT_VALUE_CHECKS = [
    ("quads.yml", "domain", "example.com", "error"),
    ("quads.yml", "quads_url", "https://quads.scalelab.example.com", "error"),
    ("quads.yml", "quads_api_secret_key", "change-this-to-a-random-secret-key", "error"),
    ("plugins.yml", "plugins.foreman.url", "http://foreman.example.com/hosts/", "error"),
    ("plugins.yml", "plugins.foreman.api_url", "https://foreman.example.com/api/v2", "error"),
    ("plugins.yml", "plugins.email.smtp_host", "mail.example.com", "error"),
]


@dataclass
class CheckFinding:
    file: str
    check_type: str
    severity: str
    key: str
    message: str


@dataclass
class ConfCheckResult:
    findings: list = field(default_factory=list)
    files_checked: int = 0

    @property
    def passed(self):
        return not self.findings


class _DuplicateKeyLoader(yaml.SafeLoader):
    pass


def _build_duplicate_key_loader():
    duplicates = []

    def _construct_mapping(loader, node, deep=False):
        loader.flatten_mapping(node)
        seen = {}
        for key_node, _ in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                duplicates.append((key, key_node.start_mark.line + 1))
            seen[key] = True
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)

    loader_cls = type("DupLoader", (_DuplicateKeyLoader,), {})
    loader_cls.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        _construct_mapping,
    )
    return loader_cls, duplicates


def _resolve_dotted_path(data, dotted_key):
    parts = dotted_key.split(".")
    current = data
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return None, False
        current = current[part]
    return current, True


def check_yaml_syntax(filepath):
    try:
        with open(filepath, "r") as f:
            yaml.safe_load(f)
        return None
    except yaml.YAMLError as exc:
        msg = str(exc)
        if hasattr(exc, "problem_mark"):
            mark = exc.problem_mark
            msg = f"line {mark.line + 1}, column {mark.column + 1}: {exc.problem}"
        return CheckFinding(
            file=os.path.basename(filepath),
            check_type="syntax_error",
            severity="error",
            key="",
            message=msg,
        )


def find_duplicate_keys(filepath):
    loader_cls, duplicates = _build_duplicate_key_loader()
    try:
        with open(filepath, "r") as f:
            yaml.load(f, Loader=loader_cls)  # noqa: S506
    except yaml.YAMLError:
        return []

    findings = []
    basename = os.path.basename(filepath)
    for key, line in duplicates:
        findings.append(
            CheckFinding(
                file=basename,
                check_type="duplicate_key",
                severity="warning",
                key=str(key),
                message=f"Duplicate key '{key}' at line {line}",
            )
        )
    return findings


def check_default_values(conf_dir):
    findings = []
    loaded = {}

    for filename, dotted_key, default_val, severity in DEFAULT_VALUE_CHECKS:
        filepath = os.path.join(conf_dir, filename)
        if not os.path.isfile(filepath):
            continue

        if filename not in loaded:
            try:
                with open(filepath, "r") as f:
                    loaded[filename] = yaml.safe_load(f) or {}
            except yaml.YAMLError:
                continue

        data = loaded[filename]
        value, found = _resolve_dotted_path(data, dotted_key)
        if not found:
            continue

        if value == default_val:
            findings.append(
                CheckFinding(
                    file=filename,
                    check_type="default_value",
                    severity=severity,
                    key=dotted_key,
                    message=f"'{dotted_key}' is set to default '{default_val}'",
                )
            )

    findings.extend(_check_oauth_defaults(conf_dir, loaded))
    findings.extend(_check_missing_api_secret_key(conf_dir, loaded))
    findings.extend(_check_sentry_config(conf_dir, loaded))
    return findings


def _check_missing_api_secret_key(conf_dir, loaded):
    # %config(noreplace) hosts keep their old quads.yml across upgrades, so the
    # key may not be present at all; startup refuses to run without it anyway.
    data = loaded.get("quads.yml")
    if not data:
        return []
    value, found = _resolve_dotted_path(data, "quads_api_secret_key")
    if found and value:
        return []
    return [
        CheckFinding(
            file="quads.yml",
            check_type="default_value",
            severity="error",
            key="quads_api_secret_key",
            message=(
                "'quads_api_secret_key' is not set in quads.yml; generate one with "
                'python3 -c "import secrets; print(secrets.token_urlsafe(48))"'
            ),
        )
    ]


def _check_sentry_config(conf_dir, loaded):
    quads_path = os.path.join(conf_dir, "quads.yml")
    if "quads.yml" not in loaded and os.path.isfile(quads_path):
        try:
            with open(quads_path, "r") as f:
                loaded["quads.yml"] = yaml.safe_load(f) or {}
        except yaml.YAMLError:
            return []

    data = loaded.get("quads.yml")
    if not isinstance(data, dict):
        return []

    sentry_cfg = data.get("sentry")
    if sentry_cfg is None:
        return []
    if not isinstance(sentry_cfg, dict):
        return [
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="error",
                key="sentry",
                message="'sentry' must be a YAML mapping",
            )
        ]

    if not sentry_cfg.get("enabled", False):
        return []

    findings = []
    dsn_raw = os.environ.get("SENTRY_DSN") or sentry_cfg.get("dsn") or ""
    if not isinstance(dsn_raw, str):
        findings.append(
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="error",
                key="sentry.dsn",
                message="'sentry.dsn' must be a string",
            )
        )
    elif not dsn_raw.strip():
        findings.append(
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="error",
                key="sentry.dsn",
                message="'sentry.enabled' is true, but 'sentry.dsn' (or SENTRY_DSN) is not set",
            )
        )

    ca_raw = os.environ.get("SENTRY_CA_CERTS") or sentry_cfg.get("ca_certs") or ""
    if not isinstance(ca_raw, str):
        findings.append(
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="error",
                key="sentry.ca_certs",
                message="'sentry.ca_certs' must be a string",
            )
        )
    elif ca_raw.strip() and not os.path.isfile(ca_raw.strip()):
        findings.append(
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="error",
                key="sentry.ca_certs",
                message=f"Configured 'sentry.ca_certs' file not found: {ca_raw.strip()}",
            )
        )

    raw_rate = sentry_cfg.get("traces_sample_rate", 0.0)
    if raw_rate is not None and raw_rate != "":
        try:
            rate = float(raw_rate)
            if isinstance(raw_rate, bool) or rate < 0.0 or rate > 1.0:
                raise ValueError
        except (TypeError, ValueError):
            findings.append(
                CheckFinding(
                    file="quads.yml",
                    check_type="sentry_config",
                    severity="error",
                    key="sentry.traces_sample_rate",
                    message="'sentry.traces_sample_rate' must be a number between 0.0 and 1.0",
                )
            )

    if importlib.util.find_spec("sentry_sdk") is None:
        findings.append(
            CheckFinding(
                file="quads.yml",
                check_type="sentry_config",
                severity="warning",
                key="sentry.enabled",
                message=(
                    "'sentry.enabled' is true, but 'sentry-sdk' is not installed "
                    "(install python3-sentry-sdk or quads[sentry])"
                ),
            )
        )

    return findings


def _check_oauth_defaults(conf_dir, loaded):
    oauth_path = os.path.join(conf_dir, "oauth.yml")
    if not os.path.isfile(oauth_path):
        return []

    if "oauth.yml" not in loaded:
        try:
            with open(oauth_path, "r") as f:
                loaded["oauth.yml"] = yaml.safe_load(f) or {}
        except yaml.YAMLError:
            return []

    data = loaded["oauth.yml"]
    domains, found = _resolve_dotted_path(data, "oauth_settings.allowed_domains")
    if not found or not isinstance(domains, list):
        return []

    if "example.com" not in domains:
        return []

    ss_path = os.path.join(conf_dir, "selfservice.yml")
    require_auth = False
    if os.path.isfile(ss_path):
        if "selfservice.yml" not in loaded:
            try:
                with open(ss_path, "r") as f:
                    loaded["selfservice.yml"] = yaml.safe_load(f) or {}
            except yaml.YAMLError:
                pass
        require_auth = loaded.get("selfservice.yml", {}).get("require_auth_provider", False)

    if require_auth:
        severity = "error"
        message = (
            "'oauth_settings.allowed_domains' contains default 'example.com' " "and require_auth_provider is enabled"
        )
    else:
        severity = "warning"
        message = (
            "'oauth_settings.allowed_domains' contains default 'example.com'. "
            "Update this if you plan to use Google OAuth2"
        )

    return [
        CheckFinding(
            file="oauth.yml",
            check_type="default_value",
            severity=severity,
            key="oauth_settings.allowed_domains",
            message=message,
        )
    ]


def check_missing_files(conf_dir):
    findings = []
    for filename in EXPECTED_FILES:
        filepath = os.path.join(conf_dir, filename)
        if not os.path.isfile(filepath):
            findings.append(
                CheckFinding(
                    file=filename,
                    check_type="missing_file",
                    severity="error",
                    key="",
                    message=f"Configuration file '{filename}' not found",
                )
            )
    return findings


def run_conf_check(conf_dir=None):
    if conf_dir is None:
        conf_dir = QUADS_CONF_DIR
    result = ConfCheckResult()

    result.findings.extend(check_missing_files(conf_dir))

    syntax_failed = set()
    for filename in EXPECTED_FILES:
        filepath = os.path.join(conf_dir, filename)
        if not os.path.isfile(filepath):
            continue
        result.files_checked += 1
        finding = check_yaml_syntax(filepath)
        if finding:
            result.findings.append(finding)
            syntax_failed.add(filename)

    for filename in EXPECTED_FILES:
        filepath = os.path.join(conf_dir, filename)
        if not os.path.isfile(filepath) or filename in syntax_failed:
            continue
        result.findings.extend(find_duplicate_keys(filepath))

    parseable_files = {
        f for f in EXPECTED_FILES if os.path.isfile(os.path.join(conf_dir, f)) and f not in syntax_failed
    }
    if parseable_files:
        result.findings.extend(check_default_values(conf_dir))

    return result


def main(logger=None):
    if logger is None:
        logger = logging.getLogger(__name__)

    console = make_console(width=None if sys.stdout.isatty() else 200)
    result = run_conf_check()

    if result.passed:
        table = Table(title="Configuration Health Check", show_header=True, header_style="bold cyan")
        table.add_column("Status", style="green")
        table.add_column("Files Checked", justify="right")
        table.add_row("All checks passed", str(result.files_checked))
        console.print(table)
        return 0

    table = Table(title="Configuration Check Results", show_header=True, header_style="bold cyan")
    table.add_column("File", style="cyan")
    table.add_column("Check")
    table.add_column("Severity")
    table.add_column("Key")
    table.add_column("Message")

    for finding in result.findings:
        severity_style = "red" if finding.severity == "error" else "yellow"
        table.add_row(
            finding.file,
            finding.check_type,
            f"[{severity_style}]{finding.severity}[/{severity_style}]",
            finding.key,
            finding.message,
        )

    console.print(table)
    error_count = sum(1 for f in result.findings if f.severity == "error")
    warn_count = sum(1 for f in result.findings if f.severity == "warning")
    logger.info(f"Files checked: {result.files_checked}, Errors: {error_count}, Warnings: {warn_count}")
    return 1
