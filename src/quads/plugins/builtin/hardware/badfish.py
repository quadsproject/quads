from quads.plugins.interfaces.hardware import HardwarePlugin
from quads.plugins.manager import PluginManager
from typing import Optional

try:
    from badfish.main import Badfish, RETRIES
    from badfish.helpers.exceptions import BadfishException
except ImportError:
    # badfish is an optional runtime dependency; keep the plugin importable so
    # discovery does not drop the whole hardware category when it is absent.
    Badfish = None
    RETRIES = None

    class BadfishException(Exception):
        pass


class BadfishHardwarePlugin(HardwarePlugin):
    """
    Badfish hardware plugin for Redfish-based hardware management

    Manages hardware operations using Redfish API.
    """

    name = "badfish"
    version = "1.0.0"
    description = "Badfish hardware plugin for Redfish-based hardware management"
    author = "QUADS Team"

    def initialize(self, plugin_manager: Optional[PluginManager] = None):
        """
        Initialize Badfish plugin.
        """
        self.username = self.config.get("ipmi_username", "")
        self.password = self.config.get("ipmi_password", "")
        self.badfish: Optional[Badfish] = None
        return True

    async def init(self, host: str, rack: str, uloc: str, blade: str) -> None:
        """Initialize the Badfish connection"""
        self.host = host
        self.rack = rack
        self.uloc = uloc
        self.blade = blade
        if Badfish is None:
            raise BadfishException("badfish package is not installed")
        # badfish opens the iDRAC session in init() before it resolves the
        # managers resource, so a failure there has to release the session.
        self.badfish = Badfish(
            _host=f"mgmt-{host}",
            _username=self.username,
            _password=self.password,
            _logger=self.logger,
            _retries=RETRIES,
            _insecure=True,
            _progress_disabled=True,
            _rack=rack,
            _uloc=uloc,
            _blade=blade,
        )
        try:
            await self.badfish.init()
        except Exception as e:
            # Any failure after the session was opened has to release it, not
            # just the ones the package raises as BadfishException.
            self.logger.error(f"Failed to initialize Badfish for {self.host}: {e}")
            await self._release_session()
            raise

    async def _release_session(self) -> None:
        """Close a session opened before init failed, so it does not leak."""
        try:
            await self.badfish.delete_session()
        except Exception as e:
            self.logger.warning(f"Failed to release Badfish session for {self.host}: {e}")

    def _clear_get_caches(self) -> None:
        """Drop cached GET bodies before reading or writing host state.

        shortcut: badfish caches GET bodies per instance, so a read can
        return a stale payload; upstream invalidates them on a BIOS patch
        only, so drop them before every read. Remove once upstream stops
        caching GET bodies. Reaches into badfish internals, so guard the
        attributes and degrade to a no-op if the package drops them.
        """
        client = getattr(self.badfish, "http_client", None)
        for name in ("get_json", "get_request"):
            cache_clear = getattr(getattr(client, name, None), "cache_clear", None)
            if callable(cache_clear):
                cache_clear()

    async def teardown(self) -> None:
        """Release the iDRAC Redfish session held by this plugin, if any."""
        if self.badfish:
            await self.badfish.delete_session()
            self.badfish = None

    async def change_boot(self, boot_order: str, interfaces_path: str) -> bool:
        """Change the boot order configuration"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            return await self.badfish.change_boot(boot_order, interfaces_path)
        except BadfishException as e:
            self.logger.error(f"Failed to change boot order: {e}")
            return False

    async def set_power_state(self, state: str) -> None:
        """Set the power state of the hardware"""
        if not self.badfish:
            raise BadfishException("Badfish not initialized")

        self._clear_get_caches()
        result = await self.badfish.set_power_state(state)
        if result is None:
            # badfish returns None for an unanswered BMC on the power-off path
            # (the power-on path raises instead); either way the dispatcher would
            # report success unless we fail the unconfirmed change here.
            raise BadfishException(f"Could not confirm power state '{state}' for {self.host}")

    async def unmount_virtual_media(self) -> bool:
        """Unmount any mounted virtual media"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            return await self.badfish.unmount_virtual_media()
        except BadfishException as e:
            self.logger.error(f"Failed to unmount virtual media: {e}")
            return False

    async def detach_remote_image(self) -> bool:
        """Detach remote ISO image"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            # Upstream POSTs DetachISOImage unconditionally and returns False on
            # any non-200, so a host with nothing attached logs a spurious error
            # on every move; skip the detach when no image is mounted.
            if not await self.badfish.check_remote_image():
                return True
            return await self.badfish.detach_remote_image()
        except BadfishException as e:
            self.logger.error(f"Failed to detach remote image: {e}")
            return False

    async def boot_to_type(self, host_type: str, interfaces_path: str) -> bool:
        """Boot to a specific host type configuration"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            return bool(await self.badfish.boot_to_type(host_type, interfaces_path))
        except BadfishException as e:
            self.logger.error(f"Failed to boot to type: {e}")
            return False

    async def reboot_server(self, graceful: bool = False) -> bool:
        """Reboot the server"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            power_state = await self.get_power_state()
            if power_state.lower() not in ("on", "off"):
                # badfish reboots unconditionally and reports success, so a host
                # whose BMC is unreachable would look like a completed reboot.
                self.logger.error(f"Host {self.host} power state {power_state} is not rebootable")
                return False
            return bool(await self.badfish.reboot_server(graceful=graceful))
        except BadfishException as e:
            self.logger.error(f"Failed to reboot server: {e}")
            return False

    async def get_bios_attribute(self, attribute: str) -> Optional[str]:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return None

        try:
            self._clear_get_caches()
            return await self.badfish.get_bios_attribute(attribute)
        except BadfishException as e:
            self.logger.error(f"Failed to get BIOS attribute {attribute}: {e}")
            return None

    async def set_bios_attribute(self, attributes: dict) -> bool:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            # QUADS sequences its own reboots during rebuild; don't let the
            # library reboot as a side effect of applying BIOS attributes.
            await self.badfish.set_bios_attribute(attributes, reboot=False)
            return True
        except BadfishException as e:
            self.logger.error(f"Failed to set BIOS attributes {attributes}: {e}")
            return False

    async def get_pending_bios_attribute(self, attribute: str) -> Optional[str]:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            raise BadfishException("Badfish not initialized")

        self._clear_get_caches()
        return await self.badfish.get_pending_bios_attribute(attribute)

    async def clear_job_queue(self) -> bool:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            await self.badfish.clear_job_queue()
            return True
        except BadfishException as e:
            self.logger.error(f"Failed to clear job queue: {e}")
            return False

    async def clear_pending_bios(self) -> bool:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            await self.badfish.clear_pending_bios()
            return True
        except BadfishException as e:
            self.logger.error(f"Failed to clear pending BIOS configuration: {e}")
            return False

    async def set_next_boot_pxe(self) -> bool:
        """Set the next boot to PXE"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            await self.badfish.set_next_boot_pxe()
            return True
        except BadfishException as e:
            self.logger.error(f"Failed to set next boot to PXE: {e}")
            return False

    async def get_power_state(self) -> str:
        """Get the current power state of the hardware"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return "Unknown"

        try:
            self._clear_get_caches()
            return await self.badfish.get_power_state()
        except BadfishException as e:
            self.logger.error(f"Failed to get power state: {e}")
            return "Unknown"

    def get_vendor(self) -> Optional[str]:
        return self.badfish.vendor if self.badfish else None
