import builtins
import logging
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from quads.config import Config
from quads.server import sentry as quads_sentry
from quads.server.dao.baseDao import InvalidArgument


@pytest.fixture(autouse=True)
def reset_sentry_state(monkeypatch):
    quads_sentry._reset_state()
    for var in (
        "SENTRY_ENABLED",
        "SENTRY_DSN",
        "SENTRY_ENVIRONMENT",
        "SENTRY_CA_CERTS",
        "SENTRY_TRACES_SAMPLE_RATE",
    ):
        monkeypatch.delenv(var, raising=False)
    yield
    quads_sentry._reset_state()


def _install_fake_sentry_sdk(monkeypatch):
    fake_sdk = types.ModuleType("sentry_sdk")
    fake_sdk.init = MagicMock()
    fake_sdk.set_tag = MagicMock()
    fake_sdk.set_user = MagicMock()
    fake_sdk.capture_exception = MagicMock()

    integrations_pkg = types.ModuleType("sentry_sdk.integrations")
    flask_mod = types.ModuleType("sentry_sdk.integrations.flask")
    logging_mod = types.ModuleType("sentry_sdk.integrations.logging")
    sqlalchemy_mod = types.ModuleType("sentry_sdk.integrations.sqlalchemy")

    flask_mod.FlaskIntegration = MagicMock(return_value="flask-int")
    logging_mod.LoggingIntegration = MagicMock(return_value="logging-int")
    sqlalchemy_mod.SqlalchemyIntegration = MagicMock(return_value="sqlalchemy-int")

    monkeypatch.setitem(sys.modules, "sentry_sdk", fake_sdk)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations", integrations_pkg)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations.flask", flask_mod)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations.logging", logging_mod)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations.sqlalchemy", sqlalchemy_mod)
    return fake_sdk, flask_mod, logging_mod, sqlalchemy_mod


class TestInitSentry:
    def test_disabled_by_default(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {"sentry": {"enabled": False, "dsn": "https://key@sentry.example.com/1"}}
        assert quads_sentry.init_sentry(config=cfg) is False
        assert quads_sentry.is_sentry_enabled() is False
        fake_sdk.init.assert_not_called()

    def test_skips_when_app_testing_enabled(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        fake_app = SimpleNamespace(config={"TESTING": True})
        cfg = {"sentry": {"enabled": True, "dsn": "https://key@sentry.example.com/1"}}
        assert quads_sentry.init_sentry(app=fake_app, config=cfg) is False
        fake_sdk.init.assert_not_called()

    def test_enabled_without_dsn_warns_and_skips(self, monkeypatch, caplog):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {"sentry": {"enabled": True, "dsn": ""}}
        with caplog.at_level(logging.WARNING, logger="quads.server.sentry"):
            assert quads_sentry.init_sentry(config=cfg) is False
        assert "no DSN is set" in caplog.text
        fake_sdk.init.assert_not_called()

    def test_missing_sentry_sdk_is_non_fatal(self, monkeypatch, caplog):
        real_import = builtins.__import__

        def _blocked_import(name, *args, **kwargs):
            if name == "sentry_sdk" or name.startswith("sentry_sdk."):
                raise ImportError("No module named 'sentry_sdk'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _blocked_import)
        for mod in [m for m in list(sys.modules) if m == "sentry_sdk" or m.startswith("sentry_sdk.")]:
            monkeypatch.delitem(sys.modules, mod, raising=False)

        cfg = {"sentry": {"enabled": True, "dsn": "https://key@sentry.example.com/1"}}
        with caplog.at_level(logging.WARNING, logger="quads.server.sentry"):
            assert quads_sentry.init_sentry(config=cfg) is False
        assert "sentry-sdk" in caplog.text
        assert quads_sentry.is_sentry_enabled() is False

    def test_initializes_with_expected_options_and_ca_certs(self, monkeypatch, tmp_path):
        fake_sdk, flask_mod, logging_mod, sqlalchemy_mod = _install_fake_sentry_sdk(monkeypatch)
        ca_file = tmp_path / "sentry.crt"
        ca_file.write_text("-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n")

        cfg = {
            "lab_name": "rdu2-scalelab",
            "sentry": {
                "enabled": True,
                "dsn": "https://abc@sentry.rdu2.scalelab.redhat.com/2",
                "ca_certs": str(ca_file),
                "traces_sample_rate": 0.25,
            },
        }
        assert quads_sentry.init_sentry(config=cfg) is True
        assert quads_sentry.is_sentry_enabled() is True

        fake_sdk.init.assert_called_once()
        kwargs = fake_sdk.init.call_args.kwargs
        assert kwargs["dsn"] == "https://abc@sentry.rdu2.scalelab.redhat.com/2"
        assert kwargs["environment"] == "rdu2-scalelab"
        assert kwargs["release"] == f"quads@{Config.QUADSVERSION}"
        assert kwargs["traces_sample_rate"] == 0.25
        assert kwargs["send_default_pii"] is False
        assert kwargs["include_local_variables"] is False
        assert kwargs["before_send"] is quads_sentry.before_send
        assert kwargs["ca_certs"] == str(ca_file)
        assert kwargs["integrations"] == ["flask-int", "sqlalchemy-int", "logging-int"]

        flask_mod.FlaskIntegration.assert_called_once_with()
        sqlalchemy_mod.SqlalchemyIntegration.assert_called_once_with()
        logging_mod.LoggingIntegration.assert_called_once_with(level=logging.INFO, event_level=logging.ERROR)
        fake_sdk.set_tag.assert_called_once_with("service", "quads-server")

        # Calling init_sentry a second time is a no-op
        assert quads_sentry.init_sentry(config=cfg) is True
        assert fake_sdk.init.call_count == 1

    def test_defaults_to_system_ca_bundle_when_present(self, monkeypatch, tmp_path):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        sys_bundle = tmp_path / "tls-ca-bundle.pem"
        sys_bundle.write_text("bundle")
        monkeypatch.setattr(
            quads_sentry,
            "_DEFAULT_SYSTEM_CA_BUNDLES",
            ("/nonexistent/first.pem", str(sys_bundle)),
        )

        cfg = {"sentry": {"enabled": True, "dsn": "https://abc@sentry.example.com/2"}}
        assert quads_sentry.init_sentry(config=cfg) is True
        assert fake_sdk.init.call_args.kwargs["ca_certs"] == str(sys_bundle)

    def test_env_var_overrides(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        monkeypatch.setattr(quads_sentry, "_DEFAULT_SYSTEM_CA_BUNDLES", ("/nonexistent/ca-bundle.crt",))
        monkeypatch.setenv("SENTRY_ENABLED", "true")
        monkeypatch.setenv("SENTRY_DSN", "https://env@sentry.example.com/9")
        monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
        monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.5")

        cfg = {"sentry": {"enabled": False, "dsn": "https://yaml@sentry.example.com/1", "environment": "prod"}}
        assert quads_sentry.init_sentry(config=cfg) is True
        kwargs = fake_sdk.init.call_args.kwargs
        assert kwargs["dsn"] == "https://env@sentry.example.com/9"
        assert kwargs["environment"] == "staging"
        assert kwargs["traces_sample_rate"] == 0.5
        assert "ca_certs" not in kwargs

    def test_invalid_sample_rate_falls_back_safely(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {
            "sentry": {
                "enabled": True,
                "dsn": "https://abc@sentry.example.com/2",
                "traces_sample_rate": "not-a-float",
            }
        }
        assert quads_sentry.init_sentry(config=cfg) is True
        assert fake_sdk.init.call_args.kwargs["traces_sample_rate"] == 0.0

    def test_out_of_range_sample_rate_clamps(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {
            "sentry": {
                "enabled": True,
                "dsn": "https://abc@sentry.example.com/2",
                "traces_sample_rate": 5.0,
            }
        }
        assert quads_sentry.init_sentry(config=cfg) is True
        assert fake_sdk.init.call_args.kwargs["traces_sample_rate"] == 1.0

    def test_non_string_dsn_is_rejected(self, monkeypatch, caplog):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {"sentry": {"enabled": True, "dsn": 12345}}
        with caplog.at_level(logging.WARNING, logger="quads.server.sentry"):
            assert quads_sentry.init_sentry(config=cfg) is False
        assert "Invalid sentry.dsn" in caplog.text
        fake_sdk.init.assert_not_called()

    def test_non_string_ca_certs_falls_back(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        monkeypatch.setattr(quads_sentry, "_DEFAULT_SYSTEM_CA_BUNDLES", ("/nonexistent/ca.crt",))
        cfg = {"sentry": {"enabled": True, "dsn": "https://abc@sentry.example.com/2", "ca_certs": True}}
        assert quads_sentry.init_sentry(config=cfg) is True
        assert "ca_certs" not in fake_sdk.init.call_args.kwargs

    def test_real_sdk_init_accepts_options(self):
        sentry_sdk = pytest.importorskip("sentry_sdk")
        cfg = {"sentry": {"enabled": True, "dsn": "https://public@localhost/1"}}
        try:
            assert quads_sentry.init_sentry(config=cfg) is True
            assert quads_sentry.is_sentry_enabled() is True
        finally:
            quads_sentry._reset_state()
            try:
                client = sentry_sdk.get_client()
            except AttributeError:
                client = sentry_sdk.Hub.current.client
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass


class TestBeforeSendScrubbing:
    def test_drops_invalid_argument_exception(self):
        event = {"message": "bad input"}
        hint = {"exc_info": (InvalidArgument, InvalidArgument("bad arg"), None)}
        assert quads_sentry.before_send(event, hint) is None

    def test_keeps_unexpected_exceptions(self):
        event = {"message": "db failure"}
        hint = {"exc_info": (RuntimeError, RuntimeError("boom"), None)}
        assert quads_sentry.before_send(event, hint) is event

    def test_scrubs_headers_cookies_secrets_and_tokens(self):
        event = {
            "message": "Auth failed for qat_abc123XYZ_token with Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
            "request": {
                "headers": {
                    "Authorization": "Basic dXNlcjpwYXNz",
                    "Cookie": "session=secretcookie",
                    "X-Api-Key": "super-secret",
                    "User-Agent": "quads-cli/3.0.6",
                },
                "cookies": {"session": "secretcookie"},
                "data": {
                    "email": "alice@example.com",
                    "password": "my-password",
                    "nested": {
                        "ipmi_password": "bmc-secret",
                        "quads_api_secret_key": "jwt-key",
                        "ssh_key": "ssh-rsa AAAA...",
                        "host": "host01.example.com",
                    },
                },
            },
            "extra": {
                "api_token": "qat_should_not_leak",
                "safe_key": "Bearer secret_inline_token",
            },
            "exception": {
                "values": [{"value": "Failed with token qat_secret999"}],
            },
            "breadcrumbs": {
                "values": [{"message": "Using Basic dXNlcjpwYXNz", "data": {"password": "pw"}}],
            },
        }

        scrubbed = quads_sentry.before_send(event, {})
        assert scrubbed is not None
        assert "qat_abc123XYZ_token" not in scrubbed["message"]
        assert "eyJhbGciOiJIUzI1NiJ9" not in scrubbed["message"]
        assert "[Filtered]" in scrubbed["message"]

        headers = scrubbed["request"]["headers"]
        assert headers["Authorization"] == "[Filtered]"
        assert headers["Cookie"] == "[Filtered]"
        assert headers["X-Api-Key"] == "[Filtered]"
        assert headers["User-Agent"] == "quads-cli/3.0.6"
        assert scrubbed["request"]["cookies"] == "[Filtered]"

        data = scrubbed["request"]["data"]
        assert data["email"] == "alice@example.com"
        assert data["password"] == "[Filtered]"
        assert data["nested"]["ipmi_password"] == "[Filtered]"
        assert data["nested"]["quads_api_secret_key"] == "[Filtered]"
        assert data["nested"]["ssh_key"] == "[Filtered]"
        assert data["nested"]["host"] == "host01.example.com"

        assert scrubbed["extra"]["api_token"] == "[Filtered]"
        assert scrubbed["extra"]["safe_key"] == "Bearer [Filtered]"
        assert scrubbed["exception"]["values"][0]["value"] == "Failed with token [Filtered]"
        assert scrubbed["breadcrumbs"]["values"][0]["message"] == "Using Basic [Filtered]"
        assert scrubbed["breadcrumbs"]["values"][0]["data"]["password"] == "[Filtered]"

    def test_scrubs_sensitive_query_string(self):
        event = {
            "request": {
                "query_string": "api_key=SECRET&host=host01.example.com&token=qat_leak",
            }
        }
        scrubbed = quads_sentry.before_send(event, {})
        qs = scrubbed["request"]["query_string"]
        assert "SECRET" not in qs
        assert "qat_leak" not in qs
        assert "host=host01.example.com" in qs
        assert "[Filtered]" in qs

    def test_query_string_without_secrets_is_unchanged(self):
        event = {"request": {"query_string": "cloud=cloud01&host=host01.example.com"}}
        scrubbed = quads_sentry.before_send(event, {})
        assert scrubbed["request"]["query_string"] == "cloud=cloud01&host=host01.example.com"


class TestRuntimeHelpers:
    def test_helpers_noop_when_uninitialized(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        quads_sentry.capture_exception(RuntimeError("boom"))
        quads_sentry.set_user_context(SimpleNamespace(id=1, email="a@example.com"))
        fake_sdk.capture_exception.assert_not_called()
        fake_sdk.set_user.assert_not_called()

    def test_helpers_delegate_when_initialized(self, monkeypatch):
        fake_sdk, _, _, _ = _install_fake_sentry_sdk(monkeypatch)
        cfg = {"sentry": {"enabled": True, "dsn": "https://abc@sentry.example.com/2"}}
        assert quads_sentry.init_sentry(config=cfg) is True

        err = RuntimeError("boom")
        quads_sentry.capture_exception(err)
        fake_sdk.capture_exception.assert_called_once_with(err)

        user = SimpleNamespace(id=42, email="admin@example.com", password="hashed-password")
        quads_sentry.set_user_context(user)
        fake_sdk.set_user.assert_called_with({"id": "42", "email": "admin@example.com"})

        quads_sentry.set_user_context(None)
        fake_sdk.set_user.assert_called_with(None)


class TestServerAppWiring:
    def test_create_app_with_test_config_does_not_init_sentry(self):
        from quads.server.app import create_app
        from quads.server.config import TestingConfig

        with (
            patch("quads.server.app.init_sentry") as mock_init_sentry,
            patch("quads.server.app.start_foreman_rbac_thread"),
        ):
            app = create_app(test_config=TestingConfig)
            assert app.config["TESTING"] is True
            mock_init_sentry.assert_not_called()
