#!/usr/bin/env python3
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from quads.tools.external.badfish import Badfish, BadfishException

HOST_URI = "https://mgmt-host.example.com"
SYSTEM_RESOURCE = "/redfish/v1/Systems/System.Embedded.1"
SYSTEM_URI = "%s%s" % (HOST_URI, SYSTEM_RESOURCE)
RESET_URI = "%s/Actions/ComputerSystem.Reset" % SYSTEM_URI


def make_response(status=200, payload=None):
    response = MagicMock()
    response.status = status
    response.headers = {}
    response.text = AsyncMock(return_value=json.dumps(payload if payload is not None else {}))
    return response


@pytest.fixture
def badfish_instance():
    with patch("quads.tools.external.badfish.logger"):
        badfish = Badfish("mgmt-host.example.com", "r1", "u1", "b1", "user", "pass", loop=MagicMock())
    badfish.system_resource = SYSTEM_RESOURCE
    badfish.manager_resource = "/redfish/v1/Managers/iDRAC.Embedded.1"
    badfish.vendor = "Dell"
    badfish.retries = 2
    badfish.sleep_reset_delay = 0
    return badfish


def power_on_response():
    return {SYSTEM_URI: make_response(200, {"PowerState": "On"})}


def power_off_response():
    return {SYSTEM_URI: make_response(200, {"PowerState": "Off"})}


class TestSendResetAcceptance:
    @pytest.mark.asyncio
    async def test_accepted_returns_true(self, badfish_instance):
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.send_reset("On", "power on") is True

    @pytest.mark.asyncio
    async def test_conflict_returns_false(self, badfish_instance):
        badfish_instance.post_request = AsyncMock(return_value=make_response(409))
        assert await badfish_instance.send_reset("On", "power on") is False

    @pytest.mark.asyncio
    async def test_bad_request_returns_false(self, badfish_instance):
        badfish_instance.post_request = AsyncMock(return_value=make_response(400))
        assert await badfish_instance.send_reset("ForceOff", "forced shutdown") is False

    @pytest.mark.asyncio
    async def test_server_error_raises(self, badfish_instance):
        badfish_instance.post_request = AsyncMock(return_value=make_response(500))
        with pytest.raises(BadfishException):
            await badfish_instance.send_reset("On", "power on")


class TestRebootServerForcedOffOnHost:
    """Truth table for reboot_server(graceful=False) on an ON host."""

    @pytest.mark.asyncio
    async def test_healthy_cycle_returns_true(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=False) is True
        badfish_instance.polling_host_state.assert_awaited_with("Off")
        assert badfish_instance.post_request.await_count == 2
        posted = [c.args[1] for c in badfish_instance.post_request.await_args_list]
        assert [p["ResetType"] for p in posted] == ["ForceOff", "On"]

    @pytest.mark.asyncio
    async def test_forceoff_refused_returns_false(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        # ForceOff refused, On accepted: only the ForceOff guard fails here
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(409), make_response(204)])
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=False) is False

    @pytest.mark.asyncio
    async def test_on_refused_after_forceoff_returns_false(self, badfish_instance):
        # ForceOff accepted, On refused, host reads Off: left off, must be False
        badfish_instance.get_request = AsyncMock(
            side_effect=[
                make_response(200, {"PowerState": "On"}),
                make_response(200, {"PowerState": "Off"}),
            ]
        )
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(204), make_response(409)])
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=False) is False

    @pytest.mark.asyncio
    async def test_on_refused_but_host_reads_on_returns_true(self, badfish_instance):
        # On 409 (iDRAC10 transient) while the host is up: success
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(204), make_response(409)])
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=False) is True

    @pytest.mark.asyncio
    async def test_host_never_powers_off_returns_false(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        # ForceOff accepted but the host never leaves On
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        badfish_instance.polling_host_state = AsyncMock(return_value=False)
        assert await badfish_instance.reboot_server(graceful=False) is False

    @pytest.mark.asyncio
    async def test_graceful_restart_accepted_sends_no_forceoff(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        # GracefulRestart accepted, then On accepted: exactly two resets
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(204), make_response(204)])
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=True) is True

    @pytest.mark.asyncio
    async def test_graceful_fast_restart_returns_true(self, badfish_instance):
        # Accepted GracefulRestart powers the host back on itself; a fast
        # BMC reads On again before the re-poll, which must stay True
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(204), make_response(409)])
        badfish_instance.polling_host_state = AsyncMock(side_effect=[True, False])
        assert await badfish_instance.reboot_server(graceful=True) is True
        badfish_instance.polling_host_state.assert_awaited_once()
        assert badfish_instance.post_request.await_count == 2
        posted = [c.args[1] for c in badfish_instance.post_request.await_args_list]
        assert [p["ResetType"] for p in posted] == ["GracefulRestart", "On"]

    @pytest.mark.asyncio
    async def test_graceful_never_off_falls_back_and_recovers(self, badfish_instance):
        # GracefulRestart no-op, host never Off, fallback ForceOff, then On
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(
            side_effect=[make_response(204), make_response(204), make_response(204)]
        )
        # poll 1: never reached Off; re-poll: host off after the fallback ForceOff
        badfish_instance.polling_host_state = AsyncMock(side_effect=[False, True])
        assert await badfish_instance.reboot_server(graceful=True) is True
        posted = [c.args[1] for c in badfish_instance.post_request.await_args_list]
        badfish_instance.polling_host_state.assert_awaited_with("Off")
        assert badfish_instance.polling_host_state.await_count == 2
        assert [p["ResetType"] for p in posted] == ["GracefulRestart", "ForceOff", "On"]

    @pytest.mark.asyncio
    async def test_graceful_never_off_forceoff_refused_returns_false(self, badfish_instance):
        # GracefulRestart no-op, host never Off, fallback ForceOff refused
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(204), make_response(409)])
        # poll 1: never Off; re-poll: host off, so only the refused ForceOff fails
        badfish_instance.polling_host_state = AsyncMock(side_effect=[False, True])
        assert await badfish_instance.reboot_server(graceful=True) is False

    @pytest.mark.asyncio
    async def test_graceful_refused_falls_back_to_forceoff(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        # GracefulRestart refused, ForceOff accepted, On accepted
        badfish_instance.post_request = AsyncMock(
            side_effect=[make_response(409), make_response(204), make_response(204)]
        )
        badfish_instance.polling_host_state = AsyncMock(return_value=True)
        assert await badfish_instance.reboot_server(graceful=True) is True

    @pytest.mark.asyncio
    async def test_graceful_forceoff_refused_returns_false(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        # GracefulRestart refused, ForceOff refused
        badfish_instance.post_request = AsyncMock(side_effect=[make_response(409), make_response(409)])
        assert await badfish_instance.reboot_server(graceful=True) is False


class TestRebootServerOffHost:
    @pytest.mark.asyncio
    async def test_power_on_accepted_returns_true(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_off_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.reboot_server(graceful=False) is True

    @pytest.mark.asyncio
    async def test_power_on_refused_returns_false(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_off_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(409))
        assert await badfish_instance.reboot_server(graceful=False) is False


class TestRebootServerUnreachableAndTransitioning:
    @pytest.mark.asyncio
    async def test_bmc_unreachable_returns_false(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(return_value=None)
        assert await badfish_instance.reboot_server(graceful=False) is False

    @pytest.mark.parametrize("state", ["PoweringOn", "PoweringOff", "Unknown"])
    @pytest.mark.asyncio
    async def test_transitioning_state_returns_false(self, badfish_instance, state):
        badfish_instance.get_request = AsyncMock(
            side_effect=lambda uri, *a, **k: make_response(200, {"PowerState": state})
        )
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.reboot_server(graceful=False) is False
        badfish_instance.post_request.assert_not_awaited()


class TestSetPowerStateVerification:
    @pytest.mark.asyncio
    async def test_off_on_off_host_is_idempotent(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_off_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.set_power_state("off") == "Off"
        badfish_instance.post_request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_on_on_host_is_idempotent(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.set_power_state("on") == "On"
        badfish_instance.post_request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_off_requested_on_on_host_sends_forceoff(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))
        assert await badfish_instance.set_power_state("off") == "On"
        badfish_instance.post_request.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unreachable_bmc_raises(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(return_value=None)
        with pytest.raises(BadfishException):
            await badfish_instance.set_power_state("off")

    @pytest.mark.asyncio
    async def test_unreachable_bmc_raises_for_on(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(return_value=None)
        with pytest.raises(BadfishException):
            await badfish_instance.set_power_state("on")

    @pytest.mark.asyncio
    async def test_refused_off_raises(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_on_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(409))
        with pytest.raises(BadfishException):
            await badfish_instance.set_power_state("off")

    @pytest.mark.asyncio
    async def test_refused_on_raises(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=lambda uri, *a, **k: power_off_response()[uri])
        badfish_instance.post_request = AsyncMock(return_value=make_response(409))
        with pytest.raises(BadfishException):
            await badfish_instance.set_power_state("on")
