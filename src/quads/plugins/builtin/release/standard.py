"""
Standard Release Plugin - Default implementation for host release/rebuild
"""

import asyncio
import time
from datetime import datetime
from typing import Dict, Any, Optional

from quads.config import Config
from quads.helpers.utils import is_supermicro
from quads.plugins.interfaces.release import ReleasePlugin
from quads.plugins.dispatchers import (
    HardwareDispatcher,
    get_hardware_dispatcher,
    get_provisioner_dispatcher,
)
from quads.quads_api import QuadsApi
from quads.tools.external.ipmi import IPMI
from quads.plugins.manager import PluginManager, get_plugin_manager
from quads.server.models import Host


class StandardReleasePlugin(ReleasePlugin):
    """
    Standard release plugin implementing ReleasePlugin interface.

    Manages host release/rebuild orchestration.
    """

    name = "standard"
    version = "1.0.0"
    description = "Standard release plugin for moving and rebuilding hosts"
    author = "QUADS Team"
    bootmode_apply_timeout = 600
    bootmode_poll_interval = 10
    bootmode_clear_attempts = 2

    def initialize(self, plugin_manager: Optional[PluginManager] = None):
        self.quads = QuadsApi(Config)
        self._plugin_manager = plugin_manager
        # Hardware dispatchers are per host: a shared dispatcher rebinds to
        # the latest host on init, so parallel moves would send one host's
        # power and boot commands to another host's BMC.
        self.hardware_dispatchers: Dict[str, HardwareDispatcher] = {}
        self.provisioner_dispatcher = get_provisioner_dispatcher(plugin_manager)
        return True

    async def _init_hardware(self, host_obj: Host) -> Optional[HardwareDispatcher]:
        """Get or create this host's hardware dispatcher; None if init failed."""
        dispatcher = self.hardware_dispatchers.get(host_obj.name)
        if dispatcher is None:
            # Construct directly: get_hardware_dispatcher() returns a process-wide
            # singleton whose init() rebinds to the latest host.
            dispatcher = HardwareDispatcher(self._plugin_manager or get_plugin_manager())
            if not await dispatcher.init(host_obj.name, host_obj.rack, host_obj.uloc, host_obj.blade):
                return None
            self.hardware_dispatchers[host_obj.name] = dispatcher
        return dispatcher

    async def _report_progress(self, schedule_id, status, message="", error_message=""):
        if not schedule_id:
            return
        try:
            data = {"status": status, "message": message}
            if error_message:
                data["error_message"] = error_message
            await asyncio.to_thread(self.quads.update_move_status, schedule_id, data)
        except Exception as e:
            self.logger.warning(f"Failed to report progress: {e}")

    async def _configure_and_verify_ipmi(
        self,
        host: str,
        admin_username: str,
        admin_password: str,
        new_password: str,
        rebuild: bool = False,
    ) -> Optional[IPMI]:
        """Enable, set and verify IPMI credentials for the tenant user with retry.

        The tenant user is enabled first so moves retried after a gated
        (failed or cancelled) lifecycle can pass verify; this is a no-op when
        the user is already enabled. On failure, wipe moves re-disable it so a
        failed retry restores the gate instead of leaving it open.

        Returns the admin-credential IPMI instance on success, None on failure.
        """
        config_standard = Config.plugins.get("standard", {})
        max_retries = config_standard.get("ipmi_credential_retries", 3)
        retry_delay = config_standard.get("ipmi_credential_retry_delay", 10)

        for attempt in range(1, max_retries + 1):
            ipmi = IPMI(host, admin_username, admin_password, logger=self.logger)
            if not await ipmi.enable_user(Config["ipmi_cloud_username_id"]):
                self.logger.warning(f"IPMI user enable failed for {host} (attempt {attempt}/{max_retries})")
                if attempt < max_retries:
                    await asyncio.sleep(retry_delay)
                continue
            if not await ipmi.configure_user(Config["ipmi_cloud_username_id"], new_password):
                self.logger.warning(f"IPMI credential set failed for {host} (attempt {attempt}/{max_retries})")
                if attempt < max_retries:
                    await asyncio.sleep(retry_delay)
                continue

            verify_ipmi = IPMI(host, Config["ipmi_cloud_username"], new_password, logger=self.logger)
            if await verify_ipmi.verify_credentials():
                return ipmi

            self.logger.warning(f"IPMI credential verification failed for {host} (attempt {attempt}/{max_retries})")
            if attempt < max_retries:
                await asyncio.sleep(retry_delay)

        if rebuild:
            if not await ipmi.disable_user(Config["ipmi_cloud_username_id"]):
                self.logger.warning(f"Failed to re-gate IPMI user for {host} after credential failure")

        self.logger.error(f"Failed to set and verify IPMI credentials for {host} after {max_retries} attempts")
        return None

    async def move_and_rebuild(
        self,
        host: str,
        new_cloud: str,
        semaphore: asyncio.Semaphore,
        rebuild: bool = False,
        schedule_id: Optional[int] = None,
    ) -> bool:
        """Move a host to a new cloud and optionally rebuild it"""
        build_start = datetime.now()
        self.logger.debug(f"Moving and rebuilding host: {host}")

        # Check if host is untouchable
        untouchable_hosts = Config["untouchable_hosts"]
        if host in untouchable_hosts:
            self.logger.error(f"Host {host} is in untouchable hosts list")
            return False

        host_obj = self.quads.get_host(host)
        target_cloud = self.quads.get_cloud(new_cloud)

        # Get boot order and ticket info
        boot_order = Config.plugins["foreman"]["default_boot_order"]
        ticket = ""
        _assignment = self.quads.get_active_cloud_assignment(target_cloud.name)
        if _assignment:
            ticket = _assignment.ticket
            if _assignment.boot_order:
                boot_order = _assignment.boot_order

        _is_supermicro = is_supermicro(host)

        # Configure and verify IPMI credentials
        config_ipmi = Config["plugins"]["badfish"]
        ipmi_username = config_ipmi["ipmi_username"]
        ipmi_password = config_ipmi["ipmi_password"]
        ipmi_new_pass = f"{Config['infra_location']}@{ticket}" if ticket else ipmi_password

        # Cold-reset the iDRAC first: a stale BMC makes the Foreman boot fail
        # until the iDRAC is rebooted, so no IPMI work before it answers.
        # Only rebuild (wipe) moves boot via Foreman, so only they reset; a
        # no-wipe move or a schedule-less reclaim to the default cloud never
        # boots the host and must not restart its BMC every cron tick. The
        # vendor is probed from the BMC itself because badfish's runtime
        # vendor is only known after the serialized hardware init below.
        # Reset at most twice per move, counted in schedule.move_message: on
        # the first attempt, and once on a retry while the move has not yet
        # seen a ready BMC (badfish init fails while the iDRAC web server
        # boots). After that keep the BMC up so Redfish can finish booting
        # and the next retry succeeds without another reset.
        try:
            _schedule = self.quads.get_schedule(schedule_id) if schedule_id else None
        except Exception as ex:
            # a deleted schedule is not a reason to reset an uncounted BMC
            self.logger.warning(f"Failed to get schedule {schedule_id} for {host}: {ex}")
            _schedule = None
        # rebuild moves always carry a schedule (an active wipe assignment),
        # so every reset is strike-counted; "iDRAC cold reset exhausted" and
        # any later progress message are outside the tuple and never re-reset
        _reset_allowed = (
            rebuild
            and _schedule is not None
            and _schedule.move_message
            in (
                None,
                "Configuring switch",
                "iDRAC cold reset issued",
            )
        )
        if _reset_allowed and not _is_supermicro:
            bmc_ipmi = IPMI(host, ipmi_username, ipmi_password, logger=self.logger)
            manufacturer = await bmc_ipmi.get_manufacturer()
            # ipmitool <= 1.8.18 spells PEN 674 "DELL Inc" without the period
            if manufacturer and manufacturer.lower().startswith("dell"):
                await bmc_ipmi.reset_mc()
                self.logger.info(f"iDRAC cold reset issued for {host}")
                await self._report_progress(schedule_id, "ipmi_config", "iDRAC cold reset issued")
                if _schedule.move_message == "iDRAC cold reset issued":
                    # second reset consumed the allowance; retries keep the BMC up
                    await self._report_progress(schedule_id, "ipmi_config", "iDRAC cold reset exhausted")
                if not await bmc_ipmi.wait_ready():
                    self._update_host_on_failure(
                        host_obj,
                        schedule_id=schedule_id,
                        error_message="Failed at bmc_wait",
                    )
                    return False
                self.logger.info(f"iDRAC BMC ready (ipmi + redfish) for {host}")
                await self._report_progress(schedule_id, "ipmi_config", "iDRAC BMC ready")

        ipmi = await self._configure_and_verify_ipmi(host, ipmi_username, ipmi_password, ipmi_new_pass, rebuild)
        if ipmi is None:
            self._update_host_on_failure(
                host_obj,
                schedule_id=schedule_id,
                error_message="Failed at ipmi_config",
            )
            return False

        await self._report_progress(schedule_id, "ipmi_config", "IPMI credentials configured and verified")

        if rebuild:
            if not await ipmi.disable_user(Config["ipmi_cloud_username_id"]):
                self.logger.warning(f"Failed to gate IPMI user for {host}, continuing")
            else:
                self.logger.info(f"IPMI user gated for {host} until validation completes")

        if rebuild and target_cloud.name != host_obj.default_cloud.name:
            # Handle PDU management if configured
            if Config.pdu_management:
                # TODO: pdu management
                pass

            if _is_supermicro:
                # No Badfish for Supermicro -- use raw ipmitool
                os_type = Config.plugins["foreman"]["default_os"]
                if _assignment and _assignment.ostype:
                    os_type = _assignment.ostype

                await self._report_progress(schedule_id, "provisioning", "Preparing provisioner")
                if not await self.provisioner_dispatcher.prepare_host_provisioning(host, new_cloud, os_type):
                    self._update_host_on_failure(
                        host_obj, schedule_id=schedule_id, error_message="Failed at provisioning"
                    )
                    return False

                await self._report_progress(schedule_id, "reboot", "PXE boot and power cycle")
                if not await ipmi.pxe_persistent():
                    self.logger.error(f"There was something wrong setting PXE flag or resetting IPMI on {host}.")
                    self._update_host_on_failure(host_obj, schedule_id=schedule_id, error_message="Failed at power_on")
                    return False
            else:
                # Dell/HPE: the semaphore bounds concurrency; per-host
                # dispatchers keep parallel moves from interleaving on one
                # hardware binding.
                async with semaphore:
                    self.hardware_dispatchers.pop(host_obj.name, None)
                    ok, vendor = await self.prepare_host_hardware(
                        host_obj, boot_order, Config.get("badfish_interfaces_path")
                    )
                    if not ok:
                        self._update_host_on_failure(
                            host_obj, schedule_id=schedule_id, error_message="Failed at hardware_prep"
                        )
                        return False
                    await self._report_progress(schedule_id, "hardware_prep", "Hardware prepared")

                    if not await self.power_on_host(host_obj):
                        self.logger.error(f"Failed to power on {host}")
                        self._update_host_on_failure(
                            host_obj, schedule_id=schedule_id, error_message="Failed at power_on"
                        )
                        return False
                    await self._report_progress(schedule_id, "power_on", "Host powered on")

                    os_type = Config.plugins["foreman"]["default_os"]
                    if _assignment and _assignment.ostype:
                        os_type = _assignment.ostype

                    if not await self.provisioner_dispatcher.prepare_host_provisioning(host, new_cloud, os_type):
                        self._update_host_on_failure(
                            host_obj, schedule_id=schedule_id, error_message="Failed at provisioning"
                        )
                        return False
                    await self._report_progress(schedule_id, "provisioning", "Provisioner ready")

                    await self.cleanup_virtual_media(host_obj)
                    await self._report_progress(schedule_id, "cleanup", "Virtual media cleaned")

                    if vendor == "Dell":
                        if not await self.reboot_for_rebuild(host_obj, Config.get("badfish_interfaces_path")):
                            self._update_host_on_failure(
                                host_obj, schedule_id=schedule_id, error_message="Failed at reboot"
                            )
                            return False
                    else:
                        if not await ipmi.pxe_persistent():
                            self.logger.error(
                                f"There was something wrong setting PXE flag or resetting IPMI on {host}."
                            )
                            self._update_host_on_failure(
                                host_obj, schedule_id=schedule_id, error_message="Failed at reboot"
                            )
                            return False
                    await self._report_progress(schedule_id, "reboot", "Rebooting for rebuild")

        # Power off if moving back to default cloud
        if target_cloud.name == host_obj.default_cloud.name:
            if _is_supermicro:
                try:
                    await ipmi.execute(["chassis", "power", "off"])
                except Exception as e:
                    self.logger.error(f"Failed to power off {host}: {e}")
                    self._update_host_on_failure(host_obj, schedule_id=schedule_id, error_message="Failed at power_on")
                    return False
            else:
                async with semaphore:
                    self.hardware_dispatchers.pop(host_obj.name, None)
                    if not await self.power_off_host(host_obj):
                        self.logger.error(f"Failed to power off {host}")
                        self._update_host_on_failure(
                            host_obj, schedule_id=schedule_id, error_message="Failed at power_on"
                        )
                        return False

        # Update schedule
        data = {"host": host_obj.name, "cloud": target_cloud.name}
        schedule = self.quads.get_current_schedules(data)
        if schedule:
            schedule_update_data = {
                "build_start": build_start.strftime("%Y-%m-%dT%H:%M"),
                "build_end": datetime.now().strftime("%Y-%m-%dT%H:%M"),
            }
            self.quads.update_schedule(schedule[0].id, schedule_update_data)

        # Update host
        success_data = {
            "cloud": target_cloud.name,
            "build": True,
            "overcloud": True,
            "last_build": datetime.now().strftime("%Y-%m-%dT%H:%M"),
            "validated": False,
        }
        self.quads.update_host(host_obj.name, success_data)
        await self._report_progress(schedule_id, "post_install", "Records updated")

        # The move is done; release the per-host dispatcher and its BMC session.
        self.hardware_dispatchers.pop(host_obj.name, None)
        return True

    async def prepare_host_hardware(
        self, host_obj: Host, boot_order: str, interfaces_path: str
    ) -> tuple[bool, Optional[str]]:
        """Prepare host hardware for rebuild. Returns (success, vendor)."""
        try:
            dispatcher = await self._init_hardware(host_obj)
            if dispatcher is None:
                return False, None
            vendor = dispatcher.get_vendor()

            # Reconcile BootMode before boot order selection. UEFI exposes
            # different boot device names than the BIOS mappings in
            # idrac_interfaces.yml, so boot_to_type() must run after the
            # desired mode has been applied.
            if vendor == "Dell" and not await self._ensure_bootmode(host_obj):
                return False, vendor

            if boot_order != Config.plugins["foreman"]["default_boot_order"]:
                if vendor == "Dell":
                    if not await dispatcher.change_boot(boot_order, interfaces_path):
                        self.logger.error(f"Could not set boot order for {host_obj.name}.")
                        return False, vendor

            return True, vendor
        except Exception as e:
            self.logger.error(f"Could not initialize hardware for {host_obj.name}: {e}")
            return False, None

    async def power_on_host(self, host_obj: Host) -> bool:
        """Power on a host"""
        dispatcher = await self._init_hardware(host_obj)
        if dispatcher is None:
            return False
        return await dispatcher.set_power_state("on")

    async def power_off_host(self, host_obj: Host) -> bool:
        """Power off a host"""
        dispatcher = await self._init_hardware(host_obj)
        if dispatcher is None:
            return False
        return await dispatcher.set_power_state("off")

    async def cleanup_virtual_media(self, host_obj) -> bool:
        """Cleanup virtual media and remote images"""

        success = True
        dispatcher = await self._init_hardware(host_obj)
        if dispatcher is None:
            return False
        if not await dispatcher.unmount_virtual_media():
            self.logger.warning(f"Could not unmount virtual media for {host_obj.name}.")
            success = False

        if not await dispatcher.detach_remote_image():
            self.logger.warning(f"Could not detach remote image for {host_obj.name}.")
            success = False

        return success

    def get_release_info(self) -> Dict[str, Any]:
        """Get release plugin information"""
        return {
            "name": "standard",
            "description": "Standard release plugin with hardware and provisioner support",
            "supports_hardware": True,
            "supports_provisioner": True,
            "supports_pdu": Config.pdu_management,
        }

    async def _is_one_time_boot_set(self, host_obj: Host) -> bool:
        try:
            dispatcher = self.hardware_dispatchers[host_obj.name]
            boot_mode = await dispatcher.get_bios_attribute("BootMode")
            boot_seq = "UefiBootSeq" if boot_mode == "Uefi" else "BootSeq"

            current_mode = await dispatcher.get_bios_attribute("OneTimeBootMode")
            current_device = await dispatcher.get_bios_attribute(f"OneTime{boot_seq}Dev")

            if current_mode == f"OneTime{boot_seq}" and current_device:
                self.logger.info("One-time boot already set to %s on %s, skipping." % (current_device, host_obj.name))
                return True
        except Exception as exc:
            self.logger.warning(
                "Could not determine one-time boot state for %s, proceeding with set: %s" % (host_obj.name, exc)
            )
        return False

    async def _read_bootmode(self, host_obj: Host) -> Optional[str]:
        """Read BootMode, retrying transient BMC failures before giving up."""
        dispatcher = self.hardware_dispatchers[host_obj.name]
        for attempt in range(3):
            current = await dispatcher.get_bios_attribute("BootMode")
            if current is not None:
                return current
            if attempt < 2:
                await asyncio.sleep(self.bootmode_poll_interval)
        return None

    async def _pending_bootmode(self, host_obj: Host) -> Optional[str]:
        return await self.hardware_dispatchers[host_obj.name].get_pending_bios_attribute("BootMode")

    async def _clear_bootmode_jobs(self, host_obj: Host) -> bool:
        self.logger.warning(f"Clearing iDRAC job queue on {host_obj.name} before retrying BootMode.")
        if not await self.hardware_dispatchers[host_obj.name].clear_job_queue():
            self.logger.error(f"Could not clear job queue on {host_obj.name}, aborting rebuild.")
            return False
        await asyncio.sleep(self.bootmode_poll_interval)
        if not await self.hardware_dispatchers[host_obj.name].clear_pending_bios():
            self.logger.error(f"Could not clear pending BIOS configuration on {host_obj.name}, aborting rebuild.")
            return False
        await asyncio.sleep(self.bootmode_poll_interval)
        return True

    async def _apply_bootmode_with_retry(self, host_obj: Host) -> bool:
        """Set host_obj.bootmode, clearing a blocking pending config once."""
        dispatcher = self.hardware_dispatchers[host_obj.name]
        attributes = {"BootMode": host_obj.bootmode}
        if await dispatcher.set_bios_attribute(attributes):
            return True

        self.logger.error(f"Failed to set boot mode on {host_obj.name}.")
        if not await self._clear_bootmode_jobs(host_obj):
            return False
        if not await dispatcher.set_bios_attribute(attributes):
            self.logger.error(f"Failed to set boot mode on {host_obj.name}.")
            return False
        return True

    async def _ensure_bootmode(self, host_obj: Host) -> bool:
        """Set and apply host_obj.bootmode before boot device selection."""
        desired = host_obj.bootmode
        if not desired:
            return True

        current = await self._read_bootmode(host_obj)
        if current is None:
            self.logger.error(f"Could not read BootMode on {host_obj.name}, aborting rebuild.")
            return False

        try:
            pending = await self._pending_bootmode(host_obj)
        except Exception as e:
            self.logger.error(f"Could not read pending BootMode on {host_obj.name}: {e}")
            return False
        if pending is not None and desired.lower() != pending.lower():
            self.logger.warning(
                f"Pending BootMode {pending} on {host_obj.name} does not match "
                f"desired {desired}; clearing job queue and retrying."
            )
            if not await self._clear_bootmode_jobs(host_obj):
                return False
            if not await self._settle_pending_bootmode(host_obj, desired):
                return False

        if desired.lower() == current.lower():
            return True

        self.logger.warning(
            "BootMode %s does not match desired %s for %s, setting it." % (current, desired, host_obj.name)
        )
        if not await self._apply_bootmode_with_retry(host_obj):
            return False

        self.logger.info(f"Rebooting {host_obj.name} to apply BootMode {desired}.")
        if not await self.hardware_dispatchers[host_obj.name].reboot_server(graceful=False):
            self.logger.error(f"Failed to reboot {host_obj.name} to apply BootMode {desired}.")
            return False

        return await self._wait_for_bootmode(host_obj, desired)

    async def _wait_for_bootmode(self, host_obj: Host, desired: str) -> bool:
        """Wait for a pending BootMode change to be reported by the BMC."""
        deadline = time.monotonic() + self.bootmode_apply_timeout
        dispatcher = self.hardware_dispatchers[host_obj.name]
        while time.monotonic() < deadline:
            current = await dispatcher.get_bios_attribute("BootMode")
            if current and current.lower() == desired.lower():
                self.logger.info(f"BootMode {current} applied on {host_obj.name}.")
                return True
            await asyncio.sleep(self.bootmode_poll_interval)

        self.logger.error(
            f"BootMode {desired} was not applied on {host_obj.name} within {self.bootmode_apply_timeout}s."
        )
        # boot_to_type() is the next queue-clearing path and never runs after this
        # abort, so drop the stale BIOS job rather than leave it for a manual retry.
        if not await dispatcher.clear_job_queue():
            self.logger.warning(f"Could not clear job queue on {host_obj.name} after BootMode timeout.")
        return False

    async def _settle_pending_bootmode(self, host_obj: Host, desired: str) -> bool:
        """Poll for a conflicting pending BootMode to clear, re-clearing once.

        A completed BIOS job can re-stage the pending value right after a
        clear, so a single re-read can disagree on a host that is otherwise
        converging.
        """
        pending = None
        for attempt in range(self.bootmode_clear_attempts):
            try:
                pending = await self._pending_bootmode(host_obj)
            except Exception as e:
                self.logger.error(f"Could not read pending BootMode on {host_obj.name}: {e}")
                return False
            if pending is None or desired.lower() == pending.lower():
                return True
            if attempt + 1 == self.bootmode_clear_attempts:
                break
            self.logger.warning(
                f"Pending BootMode {pending} on {host_obj.name} was re-staged after the clear; clearing again."
            )
            if not await self._clear_bootmode_jobs(host_obj):
                return False

        self.logger.error(
            f"Pending BootMode {pending} on {host_obj.name} still does not match "
            f"desired {desired}, aborting rebuild."
        )
        return False

    async def reboot_for_rebuild(self, host_obj: Host, interfaces_path: str) -> bool:
        """Reboot host for rebuild"""
        dispatcher = await self._init_hardware(host_obj)
        if dispatcher is None:
            self.logger.error(f"Hardware not initialized for {host_obj.name}")
            return False

        # prepare_host_hardware() has already reconciled BootMode. boot_to_type()
        # clears the pending job queue, so do not queue another BootMode change here.
        if not await self._is_one_time_boot_set(host_obj):
            if not await dispatcher.boot_to_type(
                Config.plugins["foreman"]["default_boot_order"],
                interfaces_path,
            ):
                self.logger.error(f"Error setting PXE boot on {host_obj.name}.")
                return False

        if not await dispatcher.reboot_server(graceful=False):
            self.logger.error(f"Error rebooting server: {host_obj.name}")
            return False

        return True

    def _update_host_on_failure(self, host_obj, schedule_id=None, error_message="Move failed") -> None:
        """Update host with failure data"""
        self.hardware_dispatchers.pop(host_obj.name, None)
        update_data = {
            "build": False,
            "validated": False,
            "switch_config_applied": False,
        }
        self.quads.update_host(host_obj.name, update_data)
        if schedule_id:
            try:
                self.quads.update_move_status(
                    schedule_id,
                    {"status": "failed", "error_message": error_message},
                )
            except Exception:
                pass
