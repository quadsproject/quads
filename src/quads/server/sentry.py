import logging
import os
import re
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode

from quads.config import Config
from quads.server.dao.baseDao import InvalidArgument

logger = logging.getLogger(__name__)

_DEFAULT_SYSTEM_CA_BUNDLES = (
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/ssl/certs/ca-bundle.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/certs/ca-certificates.crt",
)
_FILTERED = "[Filtered]"

_SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "proxy-authorization",
    }
)

_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "private_key",
    "ssh_key",
    "authorization",
    "cookie",
)

_QAT_TOKEN_RE = re.compile(r"\bqat_[A-Za-z0-9_-]+\b")
_AUTH_HEADER_VALUE_RE = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)

_initialized = False


def _reset_state() -> None:
    """Reset initialization state (intended for unit tests)."""
    global _initialized
    _initialized = False


def is_sentry_enabled() -> bool:
    """Return True if Sentry has been initialized for this process."""
    return _initialized


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(substr in lowered for substr in _SENSITIVE_KEY_SUBSTRINGS)


def _scrub_string(value: str) -> str:
    value = _QAT_TOKEN_RE.sub(_FILTERED, value)
    value = _AUTH_HEADER_VALUE_RE.sub(r"\1 " + _FILTERED, value)
    return value


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, dict):
        scrubbed = {}
        for k, v in value.items():
            if _is_sensitive_key(k):
                scrubbed[k] = _FILTERED
            else:
                scrubbed[k] = _scrub_value(v)
        return scrubbed
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    return value


def _scrub_query_string(value: Any) -> Any:
    """Scrub sensitive keys/values in a raw query string.

    Sentry's WSGI integration sends request.query_string as a raw string, so the
    dict-based scrubbing in _scrub_value never reaches it.
    """
    if not isinstance(value, str):
        return _scrub_value(value)
    pairs = parse_qsl(value, keep_blank_values=True)
    if not pairs:
        return _scrub_string(value)
    scrubbed = []
    changed = False
    for key, val in pairs:
        if _is_sensitive_key(key):
            scrubbed.append((key, _FILTERED))
            changed = True
        else:
            new_val = _scrub_string(val)
            changed = changed or new_val != val
            scrubbed.append((key, new_val))
    return urlencode(scrubbed, safe="[]") if changed else value


def before_send(event: dict, hint: dict) -> Optional[dict]:
    """Scrub credentials/tokens and drop expected client-input exceptions."""
    exc_info = hint.get("exc_info") if isinstance(hint, dict) else None
    if exc_info and len(exc_info) >= 2 and isinstance(exc_info[1], InvalidArgument):
        return None

    request = event.get("request")
    if isinstance(request, dict):
        headers = request.get("headers")
        if isinstance(headers, dict):
            for header_name in list(headers.keys()):
                if isinstance(header_name, str) and header_name.lower() in _SENSITIVE_HEADERS:
                    headers[header_name] = _FILTERED
                else:
                    headers[header_name] = _scrub_value(headers[header_name])
        if "cookies" in request:
            request["cookies"] = _FILTERED
        if "data" in request:
            request["data"] = _scrub_value(request["data"])
        if "query_string" in request:
            request["query_string"] = _scrub_query_string(request["query_string"])

    for section in ("extra", "contexts", "tags"):
        if section in event:
            event[section] = _scrub_value(event[section])

    if "message" in event and isinstance(event["message"], str):
        event["message"] = _scrub_string(event["message"])

    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        event["logentry"] = _scrub_value(logentry)

    exception = event.get("exception")
    if isinstance(exception, dict) and isinstance(exception.get("values"), list):
        for exc_val in exception["values"]:
            if isinstance(exc_val, dict) and isinstance(exc_val.get("value"), str):
                exc_val["value"] = _scrub_string(exc_val["value"])

    breadcrumbs = event.get("breadcrumbs")
    if isinstance(breadcrumbs, dict) and isinstance(breadcrumbs.get("values"), list):
        breadcrumbs["values"] = _scrub_value(breadcrumbs["values"])
    elif isinstance(breadcrumbs, list):
        event["breadcrumbs"] = _scrub_value(breadcrumbs)

    return event


def _parse_bool_env(name: str) -> Optional[bool]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_sample_rate(raw: Any) -> float:
    if raw is None or raw == "":
        return 0.0
    try:
        rate = float(raw)
    except (TypeError, ValueError):
        logger.warning("Invalid sentry.traces_sample_rate %r; defaulting to 0.0", raw)
        return 0.0
    if rate < 0.0 or rate > 1.0:
        logger.warning("sentry.traces_sample_rate %r out of range [0.0, 1.0]; clamping", rate)
        return max(0.0, min(1.0, rate))
    return rate


def init_sentry(app=None, config=None) -> bool:
    """Initialize Sentry for quads-server when enabled and sentry-sdk is installed.

    Safe to call in environments without sentry-sdk (optional dependency for RPM
    compatibility) and no-ops during test runs.
    """
    global _initialized

    if _initialized:
        return True

    if app is not None and app.config.get("TESTING", False):
        return False

    cfg = config if config is not None else Config
    sentry_cfg = cfg.get("sentry") or {}
    if not isinstance(sentry_cfg, dict):
        logger.warning("Invalid 'sentry' configuration block; expected a mapping")
        return False

    env_enabled = _parse_bool_env("SENTRY_ENABLED")
    enabled = env_enabled if env_enabled is not None else bool(sentry_cfg.get("enabled", False))
    if not enabled:
        return False

    dsn_raw = os.environ.get("SENTRY_DSN") or sentry_cfg.get("dsn") or ""
    if not isinstance(dsn_raw, str):
        logger.warning("Invalid sentry.dsn %r; expected a string", dsn_raw)
        return False
    dsn = dsn_raw.strip()
    if not dsn:
        logger.warning("Sentry is enabled in configuration, but no DSN is set (sentry.dsn / SENTRY_DSN)")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
    except ImportError:
        logger.warning(
            "Sentry is enabled in configuration, but 'sentry-sdk' is not installed; "
            "install python3-sentry-sdk or quads[sentry] to enable error reporting"
        )
        return False

    environment = (
        os.environ.get("SENTRY_ENVIRONMENT") or sentry_cfg.get("environment") or cfg.get("lab_name") or "production"
    )
    traces_sample_rate = _parse_sample_rate(
        os.environ.get("SENTRY_TRACES_SAMPLE_RATE", sentry_cfg.get("traces_sample_rate", 0.0))
    )

    ca_raw = os.environ.get("SENTRY_CA_CERTS") or sentry_cfg.get("ca_certs") or ""
    if not isinstance(ca_raw, str):
        logger.warning("Invalid sentry.ca_certs %r; expected a string", ca_raw)
        ca_raw = ""
    configured_ca = ca_raw.strip()
    ca_certs: Optional[str] = None
    if configured_ca:
        if os.path.isfile(configured_ca):
            ca_certs = configured_ca
        else:
            logger.warning("Configured sentry.ca_certs file does not exist: %s", configured_ca)
    else:
        for candidate in _DEFAULT_SYSTEM_CA_BUNDLES:
            if os.path.isfile(candidate):
                ca_certs = candidate
                break

    init_kwargs = {
        "dsn": dsn,
        "environment": str(environment),
        "release": f"quads@{getattr(cfg, 'QUADSVERSION', Config.QUADSVERSION)}",
        "integrations": [
            FlaskIntegration(),
            SqlalchemyIntegration(),
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
        ],
        "traces_sample_rate": traces_sample_rate,
        "send_default_pii": False,
        "include_local_variables": False,
        "before_send": before_send,
    }
    if ca_certs:
        init_kwargs["ca_certs"] = ca_certs

    sentry_sdk.init(**init_kwargs)
    sentry_sdk.set_tag("service", "quads-server")
    _initialized = True
    logger.info(
        "Sentry initialized for quads-server (environment=%s, release=%s)", environment, init_kwargs["release"]
    )
    return True


def capture_exception(exc: BaseException) -> None:
    """Capture an exception with Sentry if initialized."""
    if not _initialized:
        return
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:
        logger.debug("Failed to report exception to Sentry", exc_info=True)


def set_user_context(user) -> None:
    """Attach minimal non-secret user context to the current Sentry scope."""
    if not _initialized:
        return
    try:
        import sentry_sdk

        if user is None:
            sentry_sdk.set_user(None)
            return
        user_data = {}
        user_id = getattr(user, "id", None)
        if user_id is not None:
            user_data["id"] = str(user_id)
        email = getattr(user, "email", None)
        if email:
            user_data["email"] = email
        sentry_sdk.set_user(user_data or None)
    except Exception:
        logger.debug("Failed to set Sentry user context", exc_info=True)
