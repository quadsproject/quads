from quads.plugins.interfaces.hardware import HardwarePlugin
from badfish.main import Badfish, badfish_factory
from badfish.helpers.exceptions import BadfishException
from quads.plugins.manager import PluginManager
from typing import Optional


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
        try:
            self.badfish = await badfish_factory(
                f"mgmt-{host}",
                self.username,
                self.password,
                _logger=self.logger,
                _insecure=True,
                _progress_disabled=True,
                _rack=rack,
                _uloc=uloc,
                _blade=blade,
            )
        except BadfishException as e:
            self.logger.error(f"Failed to initialize Badfish for {self.host}: {e}")
            raise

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

        await self.badfish.set_power_state(state)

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
            await self.badfish.boot_to_type(host_type, interfaces_path)
            return True
        except BadfishException as e:
            self.logger.error(f"Failed to boot to type: {e}")
            return False

    async def reboot_server(self, graceful: bool = False) -> bool:
        """Reboot the server"""
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return False

        try:
            return await self.badfish.reboot_server(graceful=graceful)
        except BadfishException as e:
            self.logger.error(f"Failed to reboot server: {e}")
            return False

    async def get_bios_attribute(self, attribute: str) -> Optional[str]:
        if not self.badfish:
            self.logger.error("Badfish not initialized")
            return None

        try:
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
            return await self.badfish.get_power_state()
        except BadfishException as e:
            self.logger.error(f"Failed to get power state: {e}")
            return "Unknown"

    def get_vendor(self) -> Optional[str]:
        return self.badfish.vendor if self.badfish else None
