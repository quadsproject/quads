"""Tests for StandardReleasePlugin IPMI credential verification"""

import asyncio
import logging
import pytest
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock, call

from quads.plugins.builtin.release.standard import StandardReleasePlugin


@pytest.fixture
def plugin():
    config = {"enabled": True}
    with (
        patch("quads.plugins.builtin.release.standard.QuadsApi"),
        patch("quads.plugins.builtin.release.standard.get_hardware_dispatcher"),
        patch("quads.plugins.builtin.release.standard.get_provisioner_dispatcher"),
    ):
        p = StandardReleasePlugin(config)
        p.initialize()
        p.logger = MagicMock(spec=logging.Logger)
        return p


class TestConfigureAndVerifyIpmi:
    """Tests for _configure_and_verify_ipmi()"""

    @pytest.mark.asyncio
    async def test_success_first_attempt(self, plugin):
        """Configure and verify succeed on first attempt"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 3, "ipmi_credential_retry_delay": 1}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            admin_ipmi = AsyncMock()
            admin_ipmi.configure_user = AsyncMock(return_value=True)
            verify_ipmi = AsyncMock()
            verify_ipmi.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [admin_ipmi, verify_ipmi]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is admin_ipmi
            admin_ipmi.configure_user.assert_called_once_with(4, "newpass")
            verify_ipmi.verify_credentials.assert_called_once()

    @pytest.mark.asyncio
    async def test_configure_fails_then_succeeds(self, plugin):
        """configure_user fails first attempt, succeeds on retry"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 3, "ipmi_credential_retry_delay": 5}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            fail_ipmi = AsyncMock()
            fail_ipmi.configure_user = AsyncMock(return_value=False)
            ok_ipmi = AsyncMock()
            ok_ipmi.configure_user = AsyncMock(return_value=True)
            verify_ipmi = AsyncMock()
            verify_ipmi.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [fail_ipmi, ok_ipmi, verify_ipmi]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is ok_ipmi
            mock_sleep.assert_called_once_with(5)

    @pytest.mark.asyncio
    async def test_verify_fails_then_succeeds(self, plugin):
        """configure_user succeeds but verify fails, then both succeed on retry"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 3, "ipmi_credential_retry_delay": 10}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            ipmi1 = AsyncMock()
            ipmi1.configure_user = AsyncMock(return_value=True)
            verify1 = AsyncMock()
            verify1.verify_credentials = AsyncMock(return_value=False)
            ipmi2 = AsyncMock()
            ipmi2.configure_user = AsyncMock(return_value=True)
            verify2 = AsyncMock()
            verify2.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [ipmi1, verify1, ipmi2, verify2]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is ipmi2
            mock_sleep.assert_called_once_with(10)

    @pytest.mark.asyncio
    async def test_all_retries_exhausted(self, plugin):
        """All retries fail, returns None"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 2, "ipmi_credential_retry_delay": 1}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            fail_ipmi = AsyncMock()
            fail_ipmi.configure_user = AsyncMock(return_value=False)
            mock_ipmi_class.return_value = fail_ipmi

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is None
            assert fail_ipmi.configure_user.call_count == 2
            mock_sleep.assert_called_once_with(1)
            plugin.logger.error.assert_called_once()
            assert "after 2 attempts" in plugin.logger.error.call_args[0][0]

    @pytest.mark.asyncio
    async def test_no_sleep_after_last_attempt(self, plugin):
        """No sleep after the final failed attempt"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 1, "ipmi_credential_retry_delay": 10}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            fail_ipmi = AsyncMock()
            fail_ipmi.configure_user = AsyncMock(return_value=False)
            mock_ipmi_class.return_value = fail_ipmi

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is None
            mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_enable_user_before_configure(self, plugin):
        """Tenant user is enabled before the password is set"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 1, "ipmi_credential_retry_delay": 1}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            admin_ipmi = AsyncMock()
            admin_ipmi.enable_user = AsyncMock(return_value=True)
            admin_ipmi.configure_user = AsyncMock(return_value=True)
            verify_ipmi = AsyncMock()
            verify_ipmi.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [admin_ipmi, verify_ipmi]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is admin_ipmi
            admin_ipmi.enable_user.assert_awaited_once_with(4)
            assert admin_ipmi.mock_calls[0] == call.enable_user(4)
            assert admin_ipmi.mock_calls[1] == call.configure_user(4, "newpass")

    @pytest.mark.asyncio
    async def test_enable_fails_then_succeeds(self, plugin):
        """enable_user fails first attempt, succeeds on retry"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 2, "ipmi_credential_retry_delay": 5}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            fail_ipmi = AsyncMock()
            fail_ipmi.enable_user = AsyncMock(return_value=False)
            ok_ipmi = AsyncMock()
            ok_ipmi.enable_user = AsyncMock(return_value=True)
            ok_ipmi.configure_user = AsyncMock(return_value=True)
            verify_ipmi = AsyncMock()
            verify_ipmi.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [fail_ipmi, ok_ipmi, verify_ipmi]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is ok_ipmi
            mock_sleep.assert_called_once_with(5)

    @pytest.mark.asyncio
    async def test_failure_regates_when_rebuild(self, plugin):
        """Failed credential attempt re-disables the user when rebuild=True"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 1, "ipmi_credential_retry_delay": 1}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            admin_ipmi = AsyncMock()
            admin_ipmi.enable_user = AsyncMock(return_value=True)
            admin_ipmi.configure_user = AsyncMock(return_value=False)
            mock_ipmi_class.return_value = admin_ipmi

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass", rebuild=True)

            assert result is None
            admin_ipmi.disable_user.assert_awaited_once_with(4)
            mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_failure_no_regate_when_no_rebuild(self, plugin):
        """Failed credential attempt leaves user untouched when rebuild=False"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            mock_cfg.plugins = {"standard": {"ipmi_credential_retries": 1, "ipmi_credential_retry_delay": 1}}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            admin_ipmi = AsyncMock()
            admin_ipmi.enable_user = AsyncMock(return_value=True)
            admin_ipmi.configure_user = AsyncMock(return_value=False)
            mock_ipmi_class.return_value = admin_ipmi

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass", rebuild=False)

            assert result is None
            admin_ipmi.disable_user.assert_not_awaited()
            mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_config_defaults_when_standard_absent(self, plugin):
        """Falls back to defaults when standard plugin config is missing"""
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
        ):
            mock_cfg.plugins = {}
            mock_cfg.__getitem__ = lambda self, key: {"ipmi_cloud_username_id": 4, "ipmi_cloud_username": "quads"}[key]

            admin_ipmi = AsyncMock()
            admin_ipmi.configure_user = AsyncMock(return_value=True)
            verify_ipmi = AsyncMock()
            verify_ipmi.verify_credentials = AsyncMock(return_value=True)
            mock_ipmi_class.side_effect = [admin_ipmi, verify_ipmi]

            result = await plugin._configure_and_verify_ipmi("host1", "root", "adminpass", "newpass")

            assert result is admin_ipmi


class TestMoveAndRebuildBmcReset:
    """Tests for the iDRAC cold reset step at the start of move_and_rebuild."""

    async def _run_move(
        self,
        plugin,
        manufacturer="Dell Inc.",
        ready_ok=True,
        supermicro=False,
        schedule_id=None,
        schedule_move_message=None,
        rebuild=True,
    ):
        """Run move_and_rebuild up to the ipmi_config failure with the reset mocked."""
        order = []
        with (
            patch("quads.plugins.builtin.release.standard.Config") as mock_cfg,
            patch("quads.plugins.builtin.release.standard.IPMI") as mock_ipmi_class,
            patch(
                "quads.plugins.builtin.release.standard.is_supermicro",
                return_value=supermicro,
            ),
            patch.object(
                plugin,
                "_configure_and_verify_ipmi",
                AsyncMock(return_value=None, side_effect=lambda *a, **k: order.append("configure")),
            ),
        ):
            mock_cfg.__getitem__ = lambda self, key: {
                "untouchable_hosts": [],
                "plugins": {"badfish": {"ipmi_username": "root", "ipmi_password": "password"}},
                "infra_location": "lab",
            }[key]
            mock_cfg.plugins = {"foreman": {"default_boot_order": "foreman"}}

            bmc = AsyncMock()
            bmc.get_manufacturer = AsyncMock(return_value=manufacturer)
            bmc.reset_mc = AsyncMock(side_effect=lambda *a, **k: order.append("reset"))
            bmc.wait_ready = AsyncMock(return_value=ready_ok)
            mock_ipmi_class.return_value = bmc
            if schedule_id is not None:
                schedule = MagicMock()
                schedule.move_message = schedule_move_message
                plugin.quads.get_schedule = MagicMock(return_value=schedule)
            else:
                plugin.quads.get_schedule = MagicMock(return_value=None)

            result = await plugin.move_and_rebuild(
                "host1", "cloud1", asyncio.Semaphore(1), rebuild=rebuild, schedule_id=schedule_id
            )
            return result, bmc, mock_ipmi_class, plugin._configure_and_verify_ipmi, order

    @pytest.mark.asyncio
    async def test_bmc_cold_reset_before_ipmi_config(self, plugin):
        result, bmc, _, configure, order = await self._run_move(plugin, schedule_id=42)

        assert result is False  # ipmi_config failure, reached after the reset
        bmc.reset_mc.assert_awaited_once()
        bmc.wait_ready.assert_awaited_once()
        configure.assert_awaited_once()
        assert call(42, {"status": "ipmi_config", "message": "iDRAC cold reset issued"}) in (
            plugin.quads.update_move_status.call_args_list
        )
        assert call(42, {"status": "ipmi_config", "message": "iDRAC BMC ready"}) in (
            plugin.quads.update_move_status.call_args_list
        )
        # the reset must run before the credential config
        assert order == ["reset", "configure"]

    @pytest.mark.asyncio
    async def test_supermicro_skips_manufacturer_probe(self, plugin):
        result, bmc, mock_ipmi_class, configure, order = await self._run_move(plugin, supermicro=True, schedule_id=42)

        assert result is False
        bmc.get_manufacturer.assert_not_awaited()
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_ready_timeout_aborts_before_ipmi_config(self, plugin):
        result, bmc, _, configure, _ = await self._run_move(plugin, ready_ok=False, schedule_id=42)

        assert result is False
        bmc.reset_mc.assert_awaited_once()
        bmc.wait_ready.assert_awaited_once()
        configure.assert_not_awaited()
        assert call(42, {"status": "failed", "error_message": "Failed at bmc_wait"}) in (
            plugin.quads.update_move_status.call_args_list
        )

    @pytest.mark.asyncio
    async def test_non_dell_skips_bmc_reset(self, plugin):
        result, bmc, _, configure, order = await self._run_move(
            plugin, manufacturer="Hewlett Packard Enterprise", schedule_id=42
        )

        assert result is False
        bmc.get_manufacturer.assert_awaited_once()
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_unreachable_bmc_skips_reset(self, plugin):
        result, bmc, _, configure, order = await self._run_move(plugin, manufacturer=None, schedule_id=42)

        assert result is False
        bmc.get_manufacturer.assert_awaited_once()
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_reset_on_cli_configuring_switch_message(self, plugin):
        """The CLI writes 'Configuring switch' before every move task; the first
        attempt of a normal SSM move must still reset."""
        result, bmc, _, configure, order = await self._run_move(
            plugin, schedule_id=42, schedule_move_message="Configuring switch"
        )

        assert result is False
        bmc.reset_mc.assert_awaited_once()
        bmc.wait_ready.assert_awaited_once()
        configure.assert_awaited_once()
        assert order == ["reset", "configure"]

    @pytest.mark.asyncio
    async def test_reset_repeat_allowed_once_after_reset_issued(self, plugin):
        """Retry after a run that reset but never reached a ready BMC: one more reset."""
        result, bmc, _, configure, order = await self._run_move(
            plugin, schedule_id=42, schedule_move_message="iDRAC cold reset issued"
        )

        assert result is False
        bmc.reset_mc.assert_awaited_once()
        bmc.wait_ready.assert_awaited_once()
        configure.assert_awaited_once()
        assert order == ["reset", "configure"]
        # the second reset must consume the allowance so a third never fires
        assert call(42, {"status": "ipmi_config", "message": "iDRAC cold reset exhausted"}) in (
            plugin.quads.update_move_status.call_args_list
        )

    @pytest.mark.asyncio
    async def test_no_reset_after_bmc_ready(self, plugin):
        """Retries after the BMC reached ready keep the BMC up for Redfish to boot."""
        for message in ("iDRAC BMC ready", "IPMI credentials configured and verified", "Hardware prepared"):
            result, bmc, _, configure, order = await self._run_move(
                plugin, schedule_id=42, schedule_move_message=message
            )

            assert result is False, message
            bmc.reset_mc.assert_not_awaited()
            bmc.wait_ready.assert_not_awaited()
            configure.assert_awaited_once()
            assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_no_reset_after_exhausted(self, plugin):
        """After the second reset's wait failed, retries keep the BMC up."""
        result, bmc, _, configure, order = await self._run_move(
            plugin, schedule_id=42, schedule_move_message="iDRAC cold reset exhausted"
        )

        assert result is False
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_no_schedule_never_resets(self, plugin):
        """A schedule-less move is a reclaim to the default cloud (never wiped,
        never booted); resetting its BMC every cron tick livelocks it."""
        result, bmc, _, configure, order = await self._run_move(plugin, schedule_id=None)

        assert result is False
        bmc.get_manufacturer.assert_not_awaited()
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]

    @pytest.mark.asyncio
    async def test_no_wipe_move_never_resets(self, plugin):
        """A no-wipe move changes IPMI credentials and switch ports only; it never
        boots the host, so it must not restart its BMC."""
        result, bmc, _, configure, order = await self._run_move(plugin, schedule_id=42, rebuild=False)

        assert result is False
        bmc.get_manufacturer.assert_not_awaited()
        bmc.reset_mc.assert_not_awaited()
        bmc.wait_ready.assert_not_awaited()
        configure.assert_awaited_once()
        assert order == ["configure"]


class TestPerHostHardwareDispatchers:
    def _host(self, name):
        host = MagicMock()
        host.name = name
        host.rack = "rack01"
        host.uloc = "u10"
        host.blade = "blade1"
        return host

    def _dispatcher(self, vendor="Dell"):
        dispatcher = MagicMock()
        dispatcher.init = AsyncMock(return_value=True)
        dispatcher.get_vendor = MagicMock(return_value=vendor)
        dispatcher.set_power_state = AsyncMock(return_value=True)
        return dispatcher

    @pytest.mark.asyncio
    async def test_two_hosts_get_distinct_dispatchers(self, plugin):
        host_a = self._host("host-a.example.com")
        host_b = self._host("host-b.example.com")
        dispatchers = [self._dispatcher(), self._dispatcher()]

        with patch(
            "quads.plugins.builtin.release.standard.get_hardware_dispatcher",
            side_effect=dispatchers,
        ):
            first = await plugin._init_hardware(host_a)
            second = await plugin._init_hardware(host_b)

        assert first is dispatchers[0]
        assert second is dispatchers[1]
        assert plugin.hardware_dispatchers["host-a.example.com"] is dispatchers[0]
        assert plugin.hardware_dispatchers["host-b.example.com"] is dispatchers[1]
        dispatchers[0].init.assert_awaited_once_with("host-a.example.com", "rack01", "u10", "blade1")
        dispatchers[1].init.assert_awaited_once_with("host-b.example.com", "rack01", "u10", "blade1")

    @pytest.mark.asyncio
    async def test_dispatcher_reused_within_same_host(self, plugin):
        host = self._host("host-a.example.com")
        dispatcher = self._dispatcher()

        with patch(
            "quads.plugins.builtin.release.standard.get_hardware_dispatcher",
            return_value=dispatcher,
        ):
            first = await plugin._init_hardware(host)
            second = await plugin._init_hardware(host)

        assert first is second is dispatcher
        dispatcher.init.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failed_init_not_cached(self, plugin):
        host = self._host("host-a.example.com")
        dispatcher = self._dispatcher()
        dispatcher.init = AsyncMock(return_value=False)

        with patch(
            "quads.plugins.builtin.release.standard.get_hardware_dispatcher",
            return_value=dispatcher,
        ):
            assert await plugin._init_hardware(host) is None

        assert "host-a.example.com" not in plugin.hardware_dispatchers

    @pytest.mark.asyncio
    async def test_power_on_uses_own_host_dispatcher(self, plugin):
        host_a = self._host("host-a.example.com")
        host_b = self._host("host-b.example.com")
        dispatcher_a = self._dispatcher()
        dispatcher_b = self._dispatcher()

        with patch(
            "quads.plugins.builtin.release.standard.get_hardware_dispatcher",
            side_effect=[dispatcher_a, dispatcher_b],
        ):
            assert await plugin.power_on_host(host_a) is True
            assert await plugin.power_on_host(host_b) is True

        dispatcher_a.set_power_state.assert_awaited_once_with("on")
        dispatcher_b.set_power_state.assert_awaited_once_with("on")

    @pytest.mark.asyncio
    async def test_power_on_fails_when_init_fails(self, plugin):
        host = self._host("host-a.example.com")
        dispatcher = self._dispatcher()
        dispatcher.init = AsyncMock(return_value=False)

        with patch(
            "quads.plugins.builtin.release.standard.get_hardware_dispatcher",
            return_value=dispatcher,
        ):
            assert await plugin.power_on_host(host) is False

        dispatcher.set_power_state.assert_not_awaited()
