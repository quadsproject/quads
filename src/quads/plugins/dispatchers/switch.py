import logging
from typing import Optional
from quads.plugins.dispatchers.base import BaseDispatcher
from quads.plugins.interfaces.switch import SwitchPlugin
from quads.plugins.manager import PluginManager, get_plugin_manager

logger = logging.getLogger(__name__)


class SwitchDiscoveryError(Exception):
    """No switch plugin could be selected to query a switch: none enabled, an
    unknown vendor, or an ambiguous multi-plugin set. Distinct from an SSH query
    failure so the CLI exits nonzero instead of reporting an empty switch."""


class SwitchDispatcher(BaseDispatcher[SwitchPlugin]):
    def __init__(self, plugin_manager: PluginManager):
        super().__init__(plugin_manager, SwitchPlugin, "Switch")

    async def configure(self, host: str, old_cloud: str, new_cloud: str) -> bool:
        plugins = self.get_all_plugins()
        if not plugins:
            logger.error("No switch plugin enabled")
            return False

        for plugin in plugins:
            logger.info(f"Configuring switch for {host} from {old_cloud} to {new_cloud} via {plugin.name}")
            try:
                result = await plugin.configure(host, old_cloud, new_cloud)
                if result is not True:
                    return False
            except Exception as e:
                logger.error(f"Failed to configure switch via {plugin.name}: {e}")
                return False

        return True

    async def modify(
        self,
        host: str,
        change: bool = False,
        overrides: Optional[dict] = None,
    ) -> bool:
        plugins = self.get_all_plugins()
        if not plugins:
            logger.error("No switch plugin enabled")
            return False

        for plugin in plugins:
            logger.info(f"Modifying switch for {host} via {plugin.name}")
            try:
                if await plugin.modify(host, change, overrides) is not True:
                    return False
            except Exception as e:
                logger.error(f"Failed to modify switch via {plugin.name}: {e}")
                return False

        return True

    async def verify(self, host: str = None, cloud: str = None, change: bool = False) -> bool:
        plugins = self.get_all_plugins()
        if not plugins:
            logger.error("No switch plugin enabled")
            return False

        component = host if host else cloud
        all_ok = True
        for plugin in plugins:
            logger.info(f"Verifying switch for {component} via {plugin.name}")
            try:
                if await plugin.verify(host, cloud, change) is not True:
                    all_ok = False
            except Exception as e:
                logger.error(f"Failed to verify switch via {plugin.name}: {e}")
                all_ok = False

        return all_ok

    async def discover(self, switch_ip: str, switch_vendor: Optional[str] = None) -> list:
        plugins = list(self.get_all_plugins())
        if not plugins:
            raise SwitchDiscoveryError("No switch plugin enabled; enable one to discover hosts")

        if switch_vendor:
            plugin = next((p for p in plugins if p.name == switch_vendor), None)
            if not plugin:
                raise SwitchDiscoveryError(f"No enabled switch plugin named '{switch_vendor}'")
        elif len(plugins) == 1:
            plugin = plugins[0]
        else:
            # Which plugin speaks to the switch at switch_ip can't be guessed from
            # plugin order or legacy-interface ownership, so make the caller name
            # the vendor rather than silently query the wrong one.
            names = ", ".join(sorted(p.name for p in plugins))
            raise SwitchDiscoveryError(
                f"Multiple switch plugins enabled ({names}); pass --interface-switch-vendor "
                "with the vendor of the switch you are querying"
            )

        logger.info("Discovering hosts on switch %s via %s", switch_ip, plugin.name)
        try:
            return await plugin.discover(switch_ip)
        except Exception as e:
            # Propagate so the CLI exits nonzero instead of reporting "no hosts".
            logger.error("Failed to discover hosts on %s via %s: %s", switch_ip, plugin.name, e)
            raise

    async def ls_config(self, cloud: str, all: bool = False) -> bool:
        plugins = self.get_all_plugins()
        if not plugins:
            logger.error("No switch plugin enabled")
            return False

        all_ok = True
        for plugin in plugins:
            logger.info(f"Listing switch configuration for {cloud} via {plugin.name}")
            try:
                if await plugin.ls_config(cloud, all) is not True:
                    all_ok = False
            except Exception as e:
                logger.error(f"Failed to list switch configuration via {plugin.name}: {e}")
                all_ok = False

        return all_ok


_dispatcher_instance: Optional[SwitchDispatcher] = None


def get_switch_dispatcher(plugin_manager: Optional[PluginManager] = None) -> SwitchDispatcher:
    global _dispatcher_instance

    if _dispatcher_instance is None:
        if plugin_manager is None:
            plugin_manager = get_plugin_manager()
        _dispatcher_instance = SwitchDispatcher(plugin_manager)

    return _dispatcher_instance


async def configure(host: str, old_cloud: str, new_cloud: str) -> bool:
    dispatcher = get_switch_dispatcher()
    return await dispatcher.configure(host, old_cloud, new_cloud)


async def modify(
    host: str,
    change: bool = False,
    overrides: Optional[dict] = None,
) -> bool:
    dispatcher = get_switch_dispatcher()
    return await dispatcher.modify(host, change, overrides)


async def verify(host: str = None, cloud: str = None, change: bool = False) -> bool:
    dispatcher = get_switch_dispatcher()
    return await dispatcher.verify(host, cloud, change)


async def ls_config(cloud: str, all: bool = False) -> bool:
    dispatcher = get_switch_dispatcher()
    return await dispatcher.ls_config(cloud, all)
