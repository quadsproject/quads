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

    async def reset_mc(self) -> bool:
        """Cold reset the BMC (mc reset cold) via async subprocess."""
        try:
            await self.execute(["mc", "reset", "cold"])
            return True
        except Exception as ex:
            self.logger.error(f"Failed to cold-reset BMC for {self.host}: {ex}")
            return False

    async def wait_ready(self, timeout: int = 240, interval: int = 10) -> bool:
        """Wait until the BMC answers over IPMI, up to timeout seconds.

        mc reset cold is acknowledged before the BMC actually drops, so the
        first probe can succeed in that window; require two consecutive
        successes to confirm the BMC is really back.
        """
        deadline = time.monotonic() + timeout
        successes = 0
        while time.monotonic() < deadline:
            try:
                await self.execute(["mc", "info"])
                successes += 1
                if successes >= 2:
                    return True
            except Exception:
                successes = 0
            await asyncio.sleep(interval)
        self.logger.error(f"BMC for {self.host} did not come back within {timeout}s")
        return False
