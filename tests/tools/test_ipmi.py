import asyncio
import logging
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from quads.tools.external.ipmi import IPMI
from quads.config import Config


@pytest.fixture
def ipmi_instance():
    with patch("quads.tools.external.ipmi.logger"):
        return IPMI(
            host="test-host", username="test-user", password="test-password", logger=MagicMock(spec=logging.Logger)
        )


class TestIPMI:
    @pytest.mark.asyncio
    async def test_init(self, ipmi_instance):
        assert ipmi_instance.host == "test-host"
        assert ipmi_instance.username == "test-user"
        assert ipmi_instance.password == "test-password"
        assert isinstance(ipmi_instance.semaphore, asyncio.Semaphore)
        assert ipmi_instance.semaphore._value == 20

    @pytest.mark.asyncio
    @patch("asyncio.create_subprocess_exec")
    async def test_execute(self, mock_subprocess, ipmi_instance):
        mock_process = AsyncMock()
        mock_process.communicate.return_value = (b"IPMI output", b"")
        mock_process.returncode = 0
        mock_subprocess.return_value = mock_process

        arguments = ["test", "arguments"]
        result = await ipmi_instance.execute(arguments)

        expected_cmd = [
            "/usr/bin/ipmitool",
            "-I",
            "lanplus",
            "-H",
            f"mgmt-{ipmi_instance.host}",
            "-U",
            ipmi_instance.username,
            "-P",
            ipmi_instance.password,
        ] + arguments
        mock_subprocess.assert_called_once_with(
            *expected_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert result == "IPMI output"
        ipmi_instance.logger.debug.assert_called()

    @pytest.mark.asyncio
    @patch("asyncio.create_subprocess_exec")
    async def test_execute_raises_on_nonzero_exit(self, mock_subprocess, ipmi_instance):
        mock_process = AsyncMock()
        mock_process.communicate.return_value = (b"", b"Unable to establish session")
        mock_process.returncode = 1
        mock_subprocess.return_value = mock_process

        with pytest.raises(RuntimeError, match="IPMI command failed.*rc=1.*Unable to establish session"):
            await ipmi_instance.execute(["chassis", "power", "status"])

    @pytest.mark.asyncio
    @patch("asyncio.create_subprocess_exec")
    async def test_execute_stderr_in_error(self, mock_subprocess, ipmi_instance):
        mock_process = AsyncMock()
        mock_process.communicate.return_value = (b"stdout info", b"stderr error detail")
        mock_process.returncode = 1
        mock_subprocess.return_value = mock_process

        with pytest.raises(RuntimeError, match="stderr error detail"):
            await ipmi_instance.execute(["user", "set", "password", "4", "pass"])

    @pytest.mark.asyncio
    @patch("asyncio.create_subprocess_exec")
    async def test_execute_falls_back_to_stdout_on_empty_stderr(self, mock_subprocess, ipmi_instance):
        mock_process = AsyncMock()
        mock_process.communicate.return_value = (b"Error: something wrong", b"")
        mock_process.returncode = 1
        mock_subprocess.return_value = mock_process

        with pytest.raises(RuntimeError, match="Error: something wrong"):
            await ipmi_instance.execute(["chassis", "power", "on"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep")
    async def test_reset(self, mock_sleep, mock_execute, ipmi_instance):
        await ipmi_instance.reset()

        mock_execute.assert_any_call(["chassis", "power", "off"])
        mock_sleep.assert_called_once_with(Config["ipmi_reset_sleep"])
        mock_execute.assert_any_call(["chassis", "power", "on"])
        assert mock_execute.call_count == 2

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_configure_user_success(self, mock_execute, ipmi_instance):
        result = await ipmi_instance.configure_user(3, "new-password")

        assert result is True
        mock_execute.assert_any_call(["user", "priv", "3", "0x4"])
        assert mock_execute.call_count == 2

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_configure_user_failure(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = Exception("IPMI error")

        result = await ipmi_instance.configure_user(3, "new-password")

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "reset")
    @patch.object(IPMI, "execute")
    async def test_pxe_persistent_success(self, mock_execute, mock_reset, ipmi_instance):
        result = await ipmi_instance.pxe_persistent()

        assert result is True
        mock_execute.assert_called_once_with(["chassis", "bootdev", "pxe", "options=persistent"])
        mock_reset.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_pxe_persistent_failure(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = Exception("IPMI error")

        result = await ipmi_instance.pxe_persistent()

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_disable_user_success(self, mock_execute, ipmi_instance):
        result = await ipmi_instance.disable_user(4)

        assert result is True
        mock_execute.assert_called_once_with(["user", "disable", "4"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_disable_user_failure(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = Exception("IPMI error")

        result = await ipmi_instance.disable_user(4)

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_enable_user_success(self, mock_execute, ipmi_instance):
        result = await ipmi_instance.enable_user(4)

        assert result is True
        mock_execute.assert_called_once_with(["user", "enable", "4"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_enable_user_failure(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = Exception("IPMI error")

        result = await ipmi_instance.enable_user(4)

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_verify_credentials_success(self, mock_execute, ipmi_instance):
        mock_execute.return_value = "Chassis Power is on"

        result = await ipmi_instance.verify_credentials()

        assert result is True
        mock_execute.assert_called_once_with(["chassis", "power", "status"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_verify_credentials_failure(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = RuntimeError("IPMI command failed (rc=1): Unable to establish session")

        result = await ipmi_instance.verify_credentials()

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_get_manufacturer_dell(self, mock_execute, ipmi_instance):
        mock_execute.return_value = (
            "Device ID                 : 32\n"
            "Manufacturer ID           : 674\n"
            "Manufacturer Name         : Dell Inc.\n"
        )

        result = await ipmi_instance.get_manufacturer()

        assert result == "Dell Inc."
        mock_execute.assert_called_once_with(["mc", "info"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_get_manufacturer_hpe(self, mock_execute, ipmi_instance):
        mock_execute.return_value = (
            "Device ID                 : 19\n"
            "Manufacturer ID           : 47196\n"
            "Manufacturer Name         : Hewlett Packard Enterprise\n"
        )

        result = await ipmi_instance.get_manufacturer()

        assert result == "Hewlett Packard Enterprise"

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_get_manufacturer_unreachable(self, mock_execute, ipmi_instance):
        mock_execute.side_effect = RuntimeError("IPMI command failed (rc=1): Unable to establish session")

        result = await ipmi_instance.get_manufacturer()

        assert result is None
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_reset_mc_success(self, mock_execute, ipmi_instance):
        result = await ipmi_instance.reset_mc()

        assert result is None
        mock_execute.assert_called_once_with(["mc", "reset", "cold"])

    @pytest.mark.asyncio
    @patch.object(IPMI, "execute")
    async def test_reset_mc_error_is_best_effort(self, mock_execute, ipmi_instance):
        """A dropped session on the completion code must not fail the move."""
        mock_execute.side_effect = RuntimeError("IPMI command failed (rc=1): Unable to establish session")

        result = await ipmi_instance.reset_mc()

        assert result is None
        ipmi_instance.logger.warning.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=True)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_wait_ready_settles_before_first_probe(self, mock_sleep, mock_execute, mock_redfish, ipmi_instance):
        mock_execute.side_effect = ["BMC info", "BMC info"]

        result = await ipmi_instance.wait_ready()

        assert result is True
        assert mock_execute.call_count == 2
        mock_sleep.assert_any_call(10)

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=True)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_wait_ready_success_after_retry(self, mock_sleep, mock_execute, mock_redfish, ipmi_instance):
        mock_execute.side_effect = [RuntimeError("BMC down"), "BMC info", "BMC info"]

        result = await ipmi_instance.wait_ready()

        assert result is True
        assert mock_execute.call_count == 3
        assert mock_sleep.call_count == 3

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=True)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    @patch("quads.tools.external.ipmi.time.monotonic", side_effect=[0, 0.5, 0.9, 1.0])
    async def test_wait_ready_timeout(self, mock_monotonic, mock_sleep, mock_execute, mock_redfish, ipmi_instance):
        mock_execute.side_effect = RuntimeError("BMC down")

        result = await ipmi_instance.wait_ready(timeout=1, interval=0.5)

        assert result is False
        assert mock_execute.call_count == 2
        assert mock_sleep.call_count == 3
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=True)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    @patch("quads.tools.external.ipmi.time.monotonic", side_effect=list(range(100)))
    async def test_wait_ready_requires_consecutive_probes(
        self, mock_monotonic, mock_sleep, mock_execute, mock_redfish, ipmi_instance
    ):
        mock_execute.side_effect = ["ok", RuntimeError("flap"), "ok", "ok"]

        result = await ipmi_instance.wait_ready(timeout=40, interval=10)

        assert result is True
        assert mock_execute.call_count == 4  # the success before the flap must not count

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=True)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_wait_ready_waits_for_redfish(self, mock_sleep, mock_execute, mock_redfish, ipmi_instance):
        mock_execute.side_effect = ["BMC info", "BMC info"]

        result = await ipmi_instance.wait_ready()

        assert result is True
        mock_redfish.assert_awaited_once()

    @pytest.mark.asyncio
    @patch.object(IPMI, "redfish_ready", new_callable=AsyncMock, return_value=False)
    @patch.object(IPMI, "execute")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_wait_ready_fails_when_redfish_never_ready(
        self, mock_sleep, mock_execute, mock_redfish, ipmi_instance
    ):
        mock_execute.side_effect = ["BMC info", "BMC info"]

        result = await ipmi_instance.wait_ready()

        assert result is False
        mock_redfish.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("quads.tools.external.ipmi.asyncio.open_connection")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_redfish_ready_requires_http_response(self, mock_sleep, mock_open, ipmi_instance):
        """TCP accept alone must not pass: the listener binds while the API boots."""
        reader = MagicMock()
        reader.read = AsyncMock(return_value=b"")  # connection accepted, no response
        writer = MagicMock()
        writer.write = MagicMock()
        writer.drain = AsyncMock()
        writer.close = MagicMock()
        writer.wait_closed = AsyncMock()
        mock_open.return_value = (reader, writer)
        with patch("quads.tools.external.ipmi.time.monotonic", side_effect=list(range(40))):
            result = await ipmi_instance.redfish_ready(timeout=8)

        assert result is False
        ipmi_instance.logger.error.assert_called_once()

    @pytest.mark.asyncio
    @patch("quads.tools.external.ipmi.asyncio.open_connection")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_redfish_ready_closes_writer_and_retries_on_error(self, mock_sleep, mock_open, ipmi_instance):
        reader = MagicMock()
        reader.read = AsyncMock(return_value=b"HTTP/1.1 503 Service Unavailable\r\n")
        writer = MagicMock()
        writer.write = MagicMock()
        writer.drain = AsyncMock(side_effect=RuntimeError("boom"))
        writer.close = MagicMock()
        writer.wait_closed = AsyncMock()
        mock_open.return_value = (reader, writer)
        with patch("quads.tools.external.ipmi.time.monotonic", side_effect=list(range(40))):
            result = await ipmi_instance.redfish_ready(timeout=8)

        assert result is False
        assert mock_open.call_count > 1
        assert writer.close.call_count == mock_open.call_count
        assert writer.wait_closed.await_count == writer.close.call_count

    @pytest.mark.asyncio
    @patch("quads.tools.external.ipmi.asyncio.open_connection")
    @patch("asyncio.sleep", new_callable=AsyncMock)
    async def test_redfish_ready_accepts_any_http_status(self, mock_sleep, mock_open, ipmi_instance):
        """401/503 included: any HTTP response means the API is answering."""
        reader = MagicMock()
        reader.read = AsyncMock(return_value=b"HTTP/1.1 503 Service Unavailable\r\n")
        writer = MagicMock()
        writer.write = MagicMock()
        writer.drain = AsyncMock()
        writer.close = MagicMock()
        writer.wait_closed = AsyncMock()
        mock_open.return_value = (reader, writer)
        result = await ipmi_instance.redfish_ready(timeout=8)

        assert result is True
        writer.write.assert_called_once()
        mock_open.assert_called_once_with("mgmt-test-host", 443)
