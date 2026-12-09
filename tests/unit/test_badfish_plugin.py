#!/usr/bin/env python3
"""Contract tests for the Badfish hardware plugin wrapper.

The wrapper is the seam between QUADS and the upstream badfish package. These
tests mock the badfish instance and pin the kwargs the wrapper passes and the
return values it propagates, so a signature drift in the package is caught here.
"""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from quads.plugins.builtin.hardware.badfish import BadfishHardwarePlugin, BadfishException

MODULE = "quads.plugins.builtin.hardware.badfish"


def _mock_badfish():
    bf = MagicMock()
    for method in (
        "init",
        "delete_session",
        "set_power_state",
        "get_power_state",
        "reboot_server",
        "boot_to_type",
        "change_boot",
        "unmount_virtual_media",
        "detach_remote_image",
        "check_remote_image",
        "get_bios_attribute",
        "set_bios_attribute",
        "get_pending_bios_attribute",
        "clear_job_queue",
        "clear_pending_bios",
        "set_next_boot_pxe",
    ):
        setattr(bf, method, AsyncMock())
    bf.get_power_state.return_value = "On"
    bf.check_remote_image.return_value = True
    bf.vendor = "Dell"
    return bf


@pytest.fixture
def plugin():
    p = BadfishHardwarePlugin({"ipmi_username": "admin", "ipmi_password": "secret"})
    p.initialize()
    p.logger = MagicMock(spec=logging.Logger)
    p.host = "host01"
    p.badfish = _mock_badfish()
    return p


class TestInit:
    @pytest.mark.asyncio
    async def test_builds_badfish_with_expected_kwargs(self):
        p = BadfishHardwarePlugin({"ipmi_username": "admin", "ipmi_password": "secret"})
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        instance = _mock_badfish()
        with patch(f"{MODULE}.Badfish", return_value=instance) as mock_cls, patch(f"{MODULE}.RETRIES", 15):
            await p.init("host01", "rack01", "u10", "blade1")

        mock_cls.assert_called_once_with(
            _host="mgmt-host01",
            _username="admin",
            _password="secret",
            _logger=p.logger,
            _retries=15,
            _insecure=True,
            _progress_disabled=True,
            _rack="rack01",
            _uloc="u10",
            _blade="blade1",
        )
        instance.init.assert_awaited_once()
        instance.delete_session.assert_not_called()
        assert p.badfish is instance

    @pytest.mark.asyncio
    async def test_releases_session_on_failure(self):
        p = BadfishHardwarePlugin({"ipmi_username": "admin", "ipmi_password": "secret"})
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        instance = _mock_badfish()
        instance.init.side_effect = BadfishException("boom")
        with patch(f"{MODULE}.Badfish", return_value=instance), patch(f"{MODULE}.RETRIES", 15):
            with pytest.raises(BadfishException):
                await p.init("host01", "rack01", "u10", "blade1")

        instance.delete_session.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_releases_session_on_unexpected_failure(self):
        p = BadfishHardwarePlugin({"ipmi_username": "admin", "ipmi_password": "secret"})
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        instance = _mock_badfish()
        instance.init.side_effect = RuntimeError("not a badfish error")
        with patch(f"{MODULE}.Badfish", return_value=instance), patch(f"{MODULE}.RETRIES", 15):
            with pytest.raises(RuntimeError):
                await p.init("host01", "rack01", "u10", "blade1")

        instance.delete_session.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_release_session_swallows_cleanup_error(self):
        p = BadfishHardwarePlugin({"ipmi_username": "admin", "ipmi_password": "secret"})
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        instance = _mock_badfish()
        instance.init.side_effect = BadfishException("boom")
        instance.delete_session.side_effect = RuntimeError("no session")
        with patch(f"{MODULE}.Badfish", return_value=instance), patch(f"{MODULE}.RETRIES", 15):
            with pytest.raises(BadfishException):
                await p.init("host01", "rack01", "u10", "blade1")

        p.logger.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_raises_when_package_missing(self):
        p = BadfishHardwarePlugin({})
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        with patch(f"{MODULE}.Badfish", None):
            with pytest.raises(BadfishException):
                await p.init("host01", "rack01", "u10", "blade1")


class TestSetPowerState:
    @pytest.mark.asyncio
    async def test_clears_caches_and_passes_through(self, plugin):
        plugin.badfish.set_power_state.return_value = "On"
        await plugin.set_power_state("on")
        plugin.badfish.set_power_state.assert_awaited_once_with("on")
        plugin.badfish.http_client.get_json.cache_clear.assert_called_once()
        plugin.badfish.http_client.get_request.cache_clear.assert_called_once()

    @pytest.mark.asyncio
    async def test_raises_when_badfish_returns_none(self, plugin):
        plugin.badfish.set_power_state.return_value = None
        with pytest.raises(BadfishException):
            await plugin.set_power_state("off")

    @pytest.mark.asyncio
    async def test_raises_when_not_initialized(self, plugin):
        plugin.badfish = None
        with pytest.raises(BadfishException):
            await plugin.set_power_state("off")


class TestRebootServer:
    @pytest.mark.asyncio
    async def test_returns_false_when_not_rebootable(self, plugin):
        plugin.badfish.get_power_state.return_value = "Unknown"
        result = await plugin.reboot_server(graceful=False)
        assert result is False
        plugin.badfish.reboot_server.assert_not_called()

    @pytest.mark.asyncio
    async def test_passes_through_when_powered_on(self, plugin):
        plugin.badfish.get_power_state.return_value = "On"
        plugin.badfish.reboot_server.return_value = True
        result = await plugin.reboot_server(graceful=True)
        assert result is True
        plugin.badfish.reboot_server.assert_awaited_once_with(graceful=True)

    @pytest.mark.asyncio
    async def test_propagates_false(self, plugin):
        plugin.badfish.get_power_state.return_value = "Off"
        plugin.badfish.reboot_server.return_value = False
        assert await plugin.reboot_server() is False

    @pytest.mark.asyncio
    async def test_handles_badfish_exception(self, plugin):
        plugin.badfish.get_power_state.return_value = "On"
        plugin.badfish.reboot_server.side_effect = BadfishException("nope")
        assert await plugin.reboot_server() is False

    @pytest.mark.asyncio
    async def test_returns_false_when_not_initialized(self, plugin):
        plugin.badfish = None
        assert await plugin.reboot_server() is False


class TestBootToType:
    @pytest.mark.asyncio
    async def test_propagates_false(self, plugin):
        plugin.badfish.boot_to_type.return_value = False
        assert await plugin.boot_to_type("foreman", "/p.yml") is False

    @pytest.mark.asyncio
    async def test_returns_true(self, plugin):
        plugin.badfish.boot_to_type.return_value = True
        assert await plugin.boot_to_type("foreman", "/p.yml") is True

    @pytest.mark.asyncio
    async def test_handles_exception(self, plugin):
        plugin.badfish.boot_to_type.side_effect = BadfishException("nope")
        assert await plugin.boot_to_type("foreman", "/p.yml") is False

    @pytest.mark.asyncio
    async def test_returns_false_when_not_initialized(self, plugin):
        plugin.badfish = None
        assert await plugin.boot_to_type("foreman", "/p.yml") is False


class TestGetPowerState:
    @pytest.mark.asyncio
    async def test_clears_caches_and_returns(self, plugin):
        plugin.badfish.get_power_state.return_value = "Off"
        assert await plugin.get_power_state() == "Off"
        plugin.badfish.http_client.get_json.cache_clear.assert_called_once()
        plugin.badfish.http_client.get_request.cache_clear.assert_called_once()

    @pytest.mark.asyncio
    async def test_returns_unknown_on_exception(self, plugin):
        plugin.badfish.get_power_state.side_effect = BadfishException("nope")
        assert await plugin.get_power_state() == "Unknown"

    @pytest.mark.asyncio
    async def test_returns_unknown_when_not_initialized(self, plugin):
        plugin.badfish = None
        assert await plugin.get_power_state() == "Unknown"

    @pytest.mark.asyncio
    async def test_cache_clear_degrades_to_noop_when_internals_missing(self, plugin):
        # badfish dropping http_client (or the cached methods) must not crash
        # the state read; _clear_get_caches degrades to a no-op.
        plugin.badfish.http_client = None
        plugin.badfish.get_power_state.return_value = "On"
        assert await plugin.get_power_state() == "On"


class TestBiosAttributeReads:
    @pytest.mark.asyncio
    async def test_get_bios_attribute_clears_caches(self, plugin):
        plugin.badfish.get_bios_attribute.return_value = "Uefi"
        assert await plugin.get_bios_attribute("BootMode") == "Uefi"
        plugin.badfish.http_client.get_json.cache_clear.assert_called_once()
        plugin.badfish.http_client.get_request.cache_clear.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_pending_bios_attribute_clears_caches(self, plugin):
        plugin.badfish.get_pending_bios_attribute.return_value = "Uefi"
        assert await plugin.get_pending_bios_attribute("BootMode") == "Uefi"
        plugin.badfish.http_client.get_json.cache_clear.assert_called_once()
        plugin.badfish.http_client.get_request.cache_clear.assert_called_once()


class TestTeardown:
    @pytest.mark.asyncio
    async def test_deletes_session(self, plugin):
        bf = plugin.badfish
        await plugin.teardown()
        bf.delete_session.assert_awaited_once()
        assert plugin.badfish is None

    @pytest.mark.asyncio
    async def test_noop_when_not_initialized(self, plugin):
        plugin.badfish = None
        await plugin.teardown()


class TestPassthrough:
    @pytest.mark.asyncio
    async def test_set_bios_attribute_suppresses_reboot(self, plugin):
        assert await plugin.set_bios_attribute({"BootMode": "Uefi"}) is True
        plugin.badfish.set_bios_attribute.assert_awaited_once_with({"BootMode": "Uefi"}, reboot=False)

    @pytest.mark.asyncio
    async def test_set_bios_attribute_handles_exception(self, plugin):
        plugin.badfish.set_bios_attribute.side_effect = BadfishException("nope")
        assert await plugin.set_bios_attribute({"BootMode": "Uefi"}) is False

    @pytest.mark.asyncio
    async def test_change_boot(self, plugin):
        plugin.badfish.change_boot.return_value = True
        assert await plugin.change_boot("foreman", "/p.yml") is True
        plugin.badfish.change_boot.assert_awaited_once_with("foreman", "/p.yml")

    @pytest.mark.asyncio
    async def test_change_boot_handles_exception(self, plugin):
        plugin.badfish.change_boot.side_effect = BadfishException("nope")
        assert await plugin.change_boot("foreman", "/p.yml") is False

    @pytest.mark.asyncio
    async def test_unmount_virtual_media(self, plugin):
        plugin.badfish.unmount_virtual_media.return_value = True
        assert await plugin.unmount_virtual_media() is True

    @pytest.mark.asyncio
    async def test_detach_remote_image(self, plugin):
        plugin.badfish.check_remote_image.return_value = True
        plugin.badfish.detach_remote_image.return_value = True
        assert await plugin.detach_remote_image() is True

    @pytest.mark.asyncio
    async def test_detach_remote_image_skips_when_not_attached(self, plugin):
        plugin.badfish.check_remote_image.return_value = False
        assert await plugin.detach_remote_image() is True
        plugin.badfish.detach_remote_image.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_bios_attribute(self, plugin):
        plugin.badfish.get_bios_attribute.return_value = "Uefi"
        assert await plugin.get_bios_attribute("BootMode") == "Uefi"

    @pytest.mark.asyncio
    async def test_get_bios_attribute_handles_exception(self, plugin):
        plugin.badfish.get_bios_attribute.side_effect = BadfishException("nope")
        assert await plugin.get_bios_attribute("BootMode") is None

    @pytest.mark.asyncio
    async def test_get_pending_bios_attribute(self, plugin):
        plugin.badfish.get_pending_bios_attribute.return_value = "Uefi"
        assert await plugin.get_pending_bios_attribute("BootMode") == "Uefi"

    @pytest.mark.asyncio
    async def test_get_pending_bios_attribute_raises_when_not_initialized(self, plugin):
        plugin.badfish = None
        with pytest.raises(BadfishException):
            await plugin.get_pending_bios_attribute("BootMode")

    @pytest.mark.asyncio
    async def test_clear_job_queue(self, plugin):
        assert await plugin.clear_job_queue() is True

    @pytest.mark.asyncio
    async def test_clear_pending_bios(self, plugin):
        assert await plugin.clear_pending_bios() is True

    @pytest.mark.asyncio
    async def test_clear_pending_bios_handles_exception(self, plugin):
        plugin.badfish.clear_pending_bios.side_effect = BadfishException("nope")
        assert await plugin.clear_pending_bios() is False

    @pytest.mark.asyncio
    async def test_set_next_boot_pxe(self, plugin):
        assert await plugin.set_next_boot_pxe() is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "call",
        [
            lambda p: p.change_boot("foreman", "/p.yml"),
            lambda p: p.unmount_virtual_media(),
            lambda p: p.detach_remote_image(),
            lambda p: p.set_bios_attribute({"BootMode": "Uefi"}),
            lambda p: p.clear_job_queue(),
            lambda p: p.clear_pending_bios(),
            lambda p: p.set_next_boot_pxe(),
        ],
    )
    async def test_bool_methods_false_when_not_initialized(self, plugin, call):
        plugin.badfish = None
        assert await call(plugin) is False

    @pytest.mark.asyncio
    async def test_get_bios_attribute_none_when_not_initialized(self, plugin):
        plugin.badfish = None
        assert await plugin.get_bios_attribute("BootMode") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method,call",
        [
            ("unmount_virtual_media", lambda p: p.unmount_virtual_media()),
            ("detach_remote_image", lambda p: p.detach_remote_image()),
            ("clear_job_queue", lambda p: p.clear_job_queue()),
            ("set_next_boot_pxe", lambda p: p.set_next_boot_pxe()),
        ],
    )
    async def test_bool_methods_handle_exception(self, plugin, method, call):
        getattr(plugin.badfish, method).side_effect = BadfishException("nope")
        assert await call(plugin) is False

    def test_get_vendor(self, plugin):
        assert plugin.get_vendor() == "Dell"

    def test_get_vendor_when_not_initialized(self, plugin):
        plugin.badfish = None
        assert plugin.get_vendor() is None
