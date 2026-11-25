import asyncio
import logging
import time
from typing import List, Optional

from quads.config import Config

logger = logging.getLogger(__name__)


class IPMI:
    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.host: str = host
        self.username: str = username
        self.password: str = password
        self.logger: Optional[logging.Logger] = logger
        self.semaphore: asyncio.Semaphore = asyncio.Semaphore(20)

    @classmethod
    async def create(cls, host: str, username: str, password: str) -> "IPMI":
        ipmi = cls(host, username, password)
        return ipmi

    async def execute(self, arguments: List[str]) -> str:  # pragma: no cover
        ipmi_cmd = [
            "/usr/bin/ipmitool",
            "-I",
            "lanplus",
            "-H",
            f"mgmt-{self.host}",
            "-U",
            self.username,
            "-P",
            self.password,
        ]
        self.logger.debug(f"Executing IPMI with arguments: {arguments}")
        cmd = ipmi_cmd + arguments
        async with self.semaphore:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
            stdout_str = stdout.decode().strip()
            stderr_str = stderr.decode().strip()
            self.logger.debug(stdout_str)
            if process.returncode != 0:
                error_detail = stderr_str or stdout_str
                raise RuntimeError(f"IPMI command failed for {self.host} (rc={process.returncode}): {error_detail}")
            return stdout_str

    async def reset(self) -> None:  # pragma: no cover
        ipmi_off = [
            "chassis",
            "power",
            "off",
        ]
        await self.execute(ipmi_off)
        await asyncio.sleep(Config["ipmi_reset_sleep"])
        ipmi_on = [
            "chassis",
            "power",
            "on",
        ]
        await self.execute(ipmi_on)

    async def verify_credentials(self) -> bool:
        try:
            await self.execute(["chassis", "power", "status"])
            return True
        except Exception as ex:
            self.logger.error(f"IPMI credential verification failed for {self.host}: {ex}")
            return False

    async def configure_user(self, user_id: int, password: str) -> bool:
        try:
            # Set password
            await self.execute(["user", "set", "password", str(user_id), password])

            # Set operator privileges
            await self.execute(["user", "priv", str(user_id), "0x4"])

            return True
        except Exception as ex:
            self.logger.error(f"Failed to configure IPMI user for {self.host}: {ex}")
            return False

    async def disable_user(self, user_id: int) -> bool:
        try:
            await self.execute(["user", "disable", str(user_id)])
            return True
        except Exception as ex:
            self.logger.error(f"Failed to disable IPMI user {user_id} for {self.host}: {ex}")
            return False

    async def enable_user(self, user_id: int) -> bool:
        try:
            await self.execute(["user", "enable", str(user_id)])
            return True
        except Exception as ex:
            self.logger.error(f"Failed to enable IPMI user {user_id} for {self.host}: {ex}")
            return False

    async def pxe_persistent(self) -> bool:
        try:
            await self.execute(["chassis", "bootdev", "pxe", "options=persistent"])
            await self.reset()
            return True
        except Exception as ex:
            self.logger.error(f"Failed to set PXE boot for {self.host}: {ex}")
            return False

    async def get_manufacturer(self) -> Optional[str]:
        """Return the BMC manufacturer name, or None if unavailable."""
        try:
            output = await self.execute(["mc", "info"])
        except Exception as ex:
            self.logger.error(f"Failed to get BMC info for {self.host}: {ex}")
            return None
        for line in output.splitlines():
            if "Manufacturer Name" in line:
                return line.split(":", 1)[1].strip()
        return None

    async def reset_mc(self) -> None:
        """Cold reset the BMC (mc reset cold) via async subprocess.

        Fire-and-report: a cold reset can drop the IPMI/LAN session before
        ipmitool returns the completion code, so a nonzero exit here does
        not mean the reset did not happen. wait_ready is the real gate.
        """
        try:
            await self.execute(["mc", "reset", "cold"])
        except Exception as ex:
            self.logger.warning(f"mc reset cold for {self.host} returned an error, continuing: {ex}")

    async def redfish_ready(self, timeout: int = 300) -> bool:
        """Wait until the Redfish web server answers HTTP on 443.

        On iDRAC the Redfish web server boots minutes after the IPMI stack
        answers, and badfish talks Redfish over HTTPS; an IPMI-only gate
        would let the mover proceed while the web server is still down. A
        TCP accept is not enough (the listener binds while the API still
        boots), so require an actual HTTP response, any status code.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            writer = None
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(f"mgmt-{self.host}", 443), timeout=10)
                writer.write(
                    b"GET /redfish/v1 HTTP/1.1\r\nHost: mgmt-%s\r\nConnection: close\r\n\r\n" % self.host.encode()
                )
                await writer.drain()
                data = await asyncio.wait_for(reader.read(64), timeout=10)
            except Exception:
                pass
            else:
                if data.startswith(b"HTTP/"):
                    return True
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
            await asyncio.sleep(10)
        self.logger.error(f"BMC Redfish web server for {self.host} did not answer within {timeout}s")
        return False

    async def wait_ready(self, timeout: int = 300, interval: int = 10) -> bool:
        """Wait until the BMC answers over IPMI, up to timeout seconds.

        mc reset cold is acknowledged before the BMC actually drops, so the
        first probes can succeed in that window; settle first, then require
        two consecutive successes to confirm the BMC is really back. On
        non-Supermicro BMCs the web server (Redfish) boots after the IPMI
        stack, so also wait for its TCP port before declaring the BMC ready.
        """
        deadline = time.monotonic() + timeout
        await asyncio.sleep(interval)
        successes = 0
        while time.monotonic() < deadline:
            try:
                await self.execute(["mc", "info"])
                successes += 1
                if successes >= 2:
                    if await self.redfish_ready(deadline - time.monotonic()):
                        return True
                    return False
            except Exception:
                successes = 0
            await asyncio.sleep(interval)
        self.logger.error(f"BMC for {self.host} did not come back within {timeout}s")
        return False
