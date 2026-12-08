"""Tests for switch-side host discovery (RFE #231)."""

import asyncio
import logging
import os
import socket

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from paramiko import SSHException

# QuadsCli import instantiates QuadsApi(Config) at import time, so config must
# resolve (conftest sets this under pytest; set it here too for standalone runs).
os.environ.setdefault("QUADS_CONF_DIR", str(Path(__file__).resolve().parents[2] / "conf"))

from quads.cli.cli import QuadsCli  # noqa: E402
from quads.exceptions import CliException  # noqa: E402
from quads.plugins.builtin.switches.arista import AristaSwitchPlugin  # noqa: E402
from quads.plugins.builtin.switches.juniper import JuniperSwitchPlugin  # noqa: E402
from quads.plugins.dispatchers.switch import SwitchDiscoveryError, SwitchDispatcher  # noqa: E402
from quads.tools.external.ssh_helper import SSHHelperException  # noqa: E402

# discover() routes through the shared base helper, so SSHHelper is patched there.
SSH_HELPER = "quads.plugins.interfaces.switch.SSHHelper"


LLDP_OUT = [
    "Local Interface    Parent Interface    Chassis Id          Port info     System Name\n",
    "xe-0/0/1           -                   00:11:22:33:44:55   em1           host01.example.com\n",
    "xe-0/0/2           -                   00:11:22:33:44:66   520           host02\n",
    "et-0/0/48          -                   aa:bb:cc:00:00:01   et-0/0/47     spine1\n",
]

FDB_OUT = [
    "Vlan name   MAC address        MAC flags   Logical interface\n",
    "default     00:aa:bb:cc:dd:01  D           xe-0/0/1.0\n",
    "default     00:aa:bb:cc:dd:02  D           xe-0/0/2.0\n",
    "trunkvl     00:aa:bb:cc:dd:03  D           et-0/0/48.0\n",
    "trunkvl     00:aa:bb:cc:dd:04  D           et-0/0/48.0\n",
]


def test_parse_lldp_neighbors():
    neighbors = JuniperSwitchPlugin._parse_lldp_neighbors(LLDP_OUT)
    assert set(neighbors) == {"xe-0/0/1", "xe-0/0/2", "et-0/0/48"}
    assert neighbors["xe-0/0/1"] == {"port_info": "em1", "system_name": "host01.example.com"}
    assert neighbors["et-0/0/48"]["system_name"] == "spine1"


def test_parse_fdb_strips_unit_and_groups_trunk():
    fdb = JuniperSwitchPlugin._parse_fdb(FDB_OUT)
    assert fdb["xe-0/0/1"] == ["00:aa:bb:cc:dd:01"]
    # logical unit (.0) stripped to the physical port QUADS stores
    assert "xe-0/0/1.0" not in fdb
    # a port with >1 learned MAC is an uplink/trunk
    assert fdb["et-0/0/48"] == ["00:aa:bb:cc:dd:03", "00:aa:bb:cc:dd:04"]


def test_parse_fdb_ignores_non_port_rows():
    assert JuniperSwitchPlugin._parse_fdb(["VLAN  MAC address  Type", "flood  -  all"]) == {}


def test_parse_lldp_strips_logical_unit():
    # Some Junos print the logical unit in `show lldp neighbors`; the key must be
    # the physical port so it matches the unit-stripped FDB key.
    neighbors = JuniperSwitchPlugin._parse_lldp_neighbors(
        ["ge-0/0/0.0    -    00:11:22:33:44:55    em1    host01.example.com\n"]
    )
    assert "ge-0/0/0" in neighbors
    assert "ge-0/0/0.0" not in neighbors


def test_discover_matches_unit_suffixed_lldp():
    # LLDP prints the logical unit, FDB does too; both strip to the same physical
    # port so the row keeps its neighbor/name instead of coming back unmatched.
    plugin = _plugin()
    lldp = ["ge-0/0/0.0    -    00:11:22:33:44:55    em1    host01.example.com\n"]
    fdb = ["default    00:aa:bb:cc:dd:01    D    ge-0/0/0.0\n"]
    ssh = MagicMock()
    ssh.run_cmd.side_effect = [(True, lldp), (True, fdb)]
    with patch(SSH_HELPER, return_value=ssh):
        rows = asyncio.run(plugin.discover("10.0.0.1"))

    assert len(rows) == 1
    assert rows[0]["switch_port"] == "ge-0/0/0"
    assert rows[0]["neighbor"] == "host01.example.com"
    assert rows[0]["name"] == "em1"


def _plugin():
    with (
        patch("quads.plugins.builtin.switches.juniper.QuadsApi"),
        patch("quads.plugins.builtin.switches.juniper.Config"),
    ):
        plugin = JuniperSwitchPlugin(config={"enabled": True, "username": "admin"})
        plugin.logger = MagicMock()
        plugin.initialize()
        return plugin


def test_discover_joins_lldp_and_fdb():
    plugin = _plugin()
    ssh = MagicMock()
    ssh.run_cmd.side_effect = [(True, LLDP_OUT), (True, FDB_OUT)]
    with patch(SSH_HELPER, return_value=ssh):
        rows = asyncio.run(plugin.discover("10.0.0.1"))

    by_port = {row["switch_port"]: row for row in rows}
    assert len(rows) == 4  # one per learned MAC, trunk port contributes two
    assert by_port["xe-0/0/1"] == {
        "switch_ip": "10.0.0.1",
        "switch_port": "xe-0/0/1",
        "switch_vendor": "juniper",
        "mac_address": "00:aa:bb:cc:dd:01",
        "name": "em1",
        "neighbor": "host01.example.com",
        "trunk": False,
    }
    assert all(row["trunk"] for row in rows if row["switch_port"] == "et-0/0/48")
    ssh.disconnect.assert_called_once()
    # Pin the commands so a typo'd query string is caught in CI, not only live.
    assert [call.args[0] for call in ssh.run_cmd.call_args_list] == [
        "show lldp neighbors",
        "show ethernet-switching table",
    ]


def test_discover_raises_when_command_fails():
    # run_cmd returns (False, stderr) on a nonzero exit or any stderr. A command
    # that ran but failed must not be parsed as an empty table (which reads as a
    # switch with no hosts and no-ops --apply); it raises so the CLI exits nonzero.
    plugin = _plugin()
    ssh = MagicMock()
    ssh.run_cmd.side_effect = [(True, LLDP_OUT), (False, ["syntax error\n"])]
    with patch(SSH_HELPER, return_value=ssh):
        with pytest.raises(SSHHelperException):
            asyncio.run(plugin.discover("10.0.0.1"))
    ssh.disconnect.assert_called_once()


def test_discover_normalizes_unresolvable_ip():
    # An unresolvable switch_ip raises socket.gaierror from ssh.connect, which
    # SSHHelper.connect does not wrap (it catches only SSHException/TimeoutError).
    # Discovery must surface it as SSHHelperException (clean nonzero exit), not a
    # raw traceback.
    plugin = _plugin()
    with patch(SSH_HELPER, side_effect=socket.gaierror("Name or service not known")):
        with pytest.raises(SSHHelperException):
            asyncio.run(plugin.discover("nope.invalid"))


def test_discover_normalizes_dead_session():
    # exec_command on a dead session raises SSHException and run_cmd has no handler;
    # discovery normalizes it to SSHHelperException and still disconnects.
    plugin = _plugin()
    ssh = MagicMock()
    ssh.run_cmd.side_effect = SSHException("Session is closed")
    with patch(SSH_HELPER, return_value=ssh):
        with pytest.raises(SSHHelperException):
            asyncio.run(plugin.discover("10.0.0.1"))
    ssh.disconnect.assert_called_once()


# ---- Arista (dotted MACs, Et ports, LLDP columns: Port | Device ID | Port ID | TTL)

ARISTA_LLDP_OUT = [
    "Last table change time   : 0:00:05 ago\n",
    "Number of table inserts  : 3\n",
    "\n",
    "Port       Neighbor Device ID      Neighbor Port ID    TTL\n",
    "Et1        host01.example.com      em1                 120\n",
    "Et2        host02                  520                 120\n",
    "Et48       spine1.example.com      Ethernet47          120\n",
]

ARISTA_FDB_OUT = [
    "          Mac Address Table\n",
    "----------------------------------------------------------\n",
    "Vlan    Mac Address       Type        Ports      Moves   Last Move\n",
    "----    -----------       ----        -----      -----   ---------\n",
    " 100    0011.2233.4401    DYNAMIC     Et1        1       0:00:05 ago\n",
    " 100    0011.2233.4402    DYNAMIC     Et2        1       0:00:05 ago\n",
    " 200    aabb.cc00.0001    DYNAMIC     Et48       1       0:00:05 ago\n",
    " 200    aabb.cc00.0002    DYNAMIC     Et48       1       0:00:05 ago\n",
    "Total Mac Addresses for this criterion: 4\n",
]


def test_arista_parse_lldp_neighbors_skips_summary_and_header():
    neighbors = AristaSwitchPlugin._parse_lldp_neighbors(ARISTA_LLDP_OUT)
    assert set(neighbors) == {"Et1", "Et2", "Et48"}
    assert neighbors["Et1"] == {"system_name": "host01.example.com", "port_info": "em1"}
    assert neighbors["Et48"]["port_info"] == "Ethernet47"


def test_arista_parse_fdb_normalizes_dotted_macs():
    fdb = AristaSwitchPlugin._parse_fdb(ARISTA_FDB_OUT)
    assert fdb["Et1"] == ["00:11:22:33:44:01"]
    # dotted -> colon, grouped; port with >1 MAC is a trunk/uplink
    assert fdb["Et48"] == ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"]


def _arista_plugin():
    with (
        patch("quads.plugins.builtin.switches.arista.QuadsApi"),
        patch("quads.plugins.builtin.switches.arista.Config"),
    ):
        plugin = AristaSwitchPlugin(config={"enabled": True, "username": "admin"})
        plugin.logger = MagicMock()
        plugin.initialize()
        return plugin


def test_arista_discover_joins_lldp_and_fdb():
    plugin = _arista_plugin()
    ssh = MagicMock()
    ssh.run_cmd.side_effect = [(True, ARISTA_LLDP_OUT), (True, ARISTA_FDB_OUT)]
    with patch(SSH_HELPER, return_value=ssh):
        rows = asyncio.run(plugin.discover("10.0.0.2"))

    by_port = {row["switch_port"]: row for row in rows}
    assert len(rows) == 4
    assert by_port["Et1"] == {
        "switch_ip": "10.0.0.2",
        "switch_port": "Et1",
        "switch_vendor": "arista",
        "mac_address": "00:11:22:33:44:01",
        "name": "em1",
        "neighbor": "host01.example.com",
        "trunk": False,
    }
    assert all(row["trunk"] for row in rows if row["switch_port"] == "Et48")
    # Pin the commands so a typo'd query string is caught in CI, not only live.
    assert [call.args[0] for call in ssh.run_cmd.call_args_list] == [
        "show lldp neighbors",
        "show mac address-table",
    ]


def test_arista_parse_fdb_skips_multicast_and_broadcast():
    # Real-shaped EOS output: a unicast host MAC on Et3, plus inline IPv4/IPv6
    # multicast and a trailing Multicast table. Only the host MAC should remain,
    # so Et3 is not wrongly flagged as a trunk.
    lines = [
        "Vlan    Mac Address       Type        Ports      Moves   Last Move\n",
        " 100    0c74.3988.0001    DYNAMIC     Et3        1       0:00:05 ago\n",
        " 100    0100.5e00.0001    STATIC      Et3\n",
        " 100    3333.0000.0001    STATIC      Et3\n",
        "          Multicast Mac Address Table\n",
        " 100    0100.5e7f.0002    STATIC      Et3 Et4\n",
    ]
    fdb = AristaSwitchPlugin._parse_fdb(lines)
    assert fdb == {"Et3": ["0c:74:39:88:00:01"]}


def _cli_with_existing(interfaces):
    quads = MagicMock()
    quads.get_host.return_value = SimpleNamespace(name="host01", interfaces=interfaces)
    cli = QuadsCli(quads=quads, logger=logging.getLogger("test-discovery"))
    return cli, quads


def test_apply_updates_matching_mac_and_creates_new():
    existing = [
        # same MAC (case-insensitive), switch_port moved -> update by id
        SimpleNamespace(
            id=11,
            name="em1",
            mac_address="00:AA:BB:CC:DD:01",
            switch_ip="10.0.0.1",
            switch_port="old-port",
            switch_vendor="juniper",
        ),
        # same MAC, identical location -> no write
        SimpleNamespace(
            id=12,
            name="em2",
            mac_address="00:aa:bb:cc:dd:02",
            switch_ip="10.0.0.1",
            switch_port="xe-0/0/2",
            switch_vendor="juniper",
        ),
    ]
    cli, quads = _cli_with_existing(existing)
    rows = [
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/1",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:01",
            "name": "em1",
            "neighbor": "host01",
            "trunk": False,
        },
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/2",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:02",
            "name": "em2",
            "neighbor": "host01",
            "trunk": False,
        },
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/3",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:03",
            "name": "em3",
            "neighbor": "host01",
            "trunk": False,
        },
    ]

    cli._apply_discovered("host01", rows)

    # existing MAC with a moved port -> update by id, only the changed field
    quads.update_interface.assert_called_once_with("host01", {"id": 11, "switch_port": "xe-0/0/1"})
    # new MAC -> create, stamped with the discovering plugin's vendor
    assert quads.create_interface.call_count == 1
    created = quads.create_interface.call_args.args[1]
    assert created["mac_address"] == "00:aa:bb:cc:dd:03"
    assert created["switch_port"] == "xe-0/0/3"
    assert created["switch_vendor"] == "juniper"


def test_apply_is_a_noop_when_nothing_changed():
    existing = [
        SimpleNamespace(
            id=1,
            name="em1",
            mac_address="00:aa:bb:cc:dd:01",
            switch_ip="10.0.0.1",
            switch_port="xe-0/0/1",
            switch_vendor="juniper",
        )
    ]
    cli, quads = _cli_with_existing(existing)
    rows = [
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/1",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:01",
            "name": "em1",
            "neighbor": "host01",
            "trunk": False,
        }
    ]

    cli._apply_discovered("host01", rows)

    quads.update_interface.assert_not_called()
    quads.create_interface.assert_not_called()


def test_apply_falls_back_to_nicn_when_lldp_port_id_is_a_mac():
    # A host without lldpd advertises a dotted MAC as its port-id; it must not
    # become the interface name.
    cli, quads = _cli_with_existing([])
    rows = [
        {
            "switch_ip": "10.0.0.2",
            "switch_port": "Et1",
            "switch_vendor": "arista",
            "mac_address": "70:72:cf:b7:68:72",
            "name": "7072.cfb7.6872",
            "neighbor": "host01",
            "trunk": False,
        }
    ]

    cli._apply_discovered("host01", rows)

    created = quads.create_interface.call_args.args[1]
    assert created["name"] == "nic1"
    assert created["switch_vendor"] == "arista"


def test_apply_skips_duplicate_mac_on_multiple_ports():
    # The same MAC learned on two ports must create a single interface, not two
    # rows carrying the same MAC (the server enforces no uniqueness).
    cli, quads = _cli_with_existing([])
    rows = [
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/1",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:01",
            "name": "em1",
            "neighbor": "host01",
            "trunk": False,
        },
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/9",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:01",
            "name": "em9",
            "neighbor": "host01",
            "trunk": False,
        },
    ]

    cli._apply_discovered("host01", rows)

    assert quads.create_interface.call_count == 1
    assert quads.create_interface.call_args.args[1]["mac_address"] == "00:aa:bb:cc:dd:01"


def test_apply_skips_name_collision_after_nic_swap():
    # A replacement NIC (new MAC) still advertises the old interface name over
    # LLDP; it must not create a second interface with that name.
    existing = [
        SimpleNamespace(
            id=1,
            name="em1",
            mac_address="00:aa:bb:cc:dd:01",
            switch_ip="10.0.0.1",
            switch_port="xe-0/0/1",
            switch_vendor="juniper",
        )
    ]
    cli, quads = _cli_with_existing(existing)
    rows = [
        {
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/2",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:99",
            "name": "em1",
            "neighbor": "host01",
            "trunk": False,
        }
    ]

    cli._apply_discovered("host01", rows)

    quads.create_interface.assert_not_called()


def test_apply_picks_next_free_nicn_when_fallback_name_is_taken():
    # A MAC-shaped LLDP port-id falls back to nicN; a pre-existing nic1 must not
    # make a real NIC be skipped, the next free nicN is used instead.
    existing = [
        SimpleNamespace(
            id=1,
            name="nic1",
            mac_address="00:aa:bb:cc:dd:01",
            switch_ip="10.0.0.1",
            switch_port="xe-0/0/1",
            switch_vendor="arista",
        )
    ]
    cli, quads = _cli_with_existing(existing)
    rows = [
        {
            "switch_ip": "10.0.0.2",
            "switch_port": "Et1",
            "switch_vendor": "arista",
            "mac_address": "70:72:cf:b7:68:72",
            "name": "7072.cfb7.6872",
            "neighbor": "host01",
            "trunk": False,
        }
    ]

    cli._apply_discovered("host01", rows)

    assert quads.create_interface.call_count == 1
    assert quads.create_interface.call_args.args[1]["name"] == "nic2"


def test_apply_does_not_count_writes_that_fail_authorization():
    # post/patch raise only on 400/500; a 401/403 (bad/rotated credentials, a
    # non-admin or disabled account) comes back as a plain Response. A write that
    # silently failed must not be counted as applied.
    existing = [
        SimpleNamespace(
            id=1,
            name="em1",
            mac_address="00:aa:bb:cc:dd:01",
            switch_ip="10.0.0.1",
            switch_port="old-port",
            switch_vendor="juniper",
        )
    ]
    cli, quads = _cli_with_existing(existing)
    cli.logger = MagicMock()
    quads.update_interface.return_value = SimpleNamespace(ok=False, status_code=403)
    quads.create_interface.return_value = SimpleNamespace(ok=False, status_code=401)
    rows = [
        {  # existing MAC, moved port -> update, which the server rejects (403)
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/1",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:01",
            "name": "em1",
            "neighbor": "host01",
            "trunk": False,
        },
        {  # new MAC -> create, which the server rejects (401)
            "switch_ip": "10.0.0.1",
            "switch_port": "xe-0/0/2",
            "switch_vendor": "juniper",
            "mac_address": "00:aa:bb:cc:dd:02",
            "name": "em2",
            "neighbor": "host01",
            "trunk": False,
        },
    ]

    cli._apply_discovered("host01", rows)

    quads.update_interface.assert_called_once()
    quads.create_interface.assert_called_once()
    # Nothing was written, so the summary must report zero applied.
    cli.logger.info.assert_any_call("Applied to %s: %d created, %d updated, %d unchanged", "host01", 0, 0, 0)


# ---- SwitchDispatcher.discover vendor selection


def _fake_plugin(name, legacy=False, rows=None, error=None):
    discover = AsyncMock(side_effect=error) if error else AsyncMock(return_value=rows or [])
    return SimpleNamespace(name=name, _owns_legacy_interfaces=legacy, discover=discover)


def _dispatcher(plugins):
    plugin_manager = MagicMock()
    plugin_manager.get_plugins_by_type.return_value = plugins
    return SwitchDispatcher(plugin_manager)


def test_dispatcher_no_plugins_raises():
    # No plugin to query must not read as an empty switch (exit 0); it raises so
    # the CLI exits nonzero.
    with pytest.raises(SwitchDiscoveryError):
        asyncio.run(_dispatcher([]).discover("10.0.0.1"))


def test_dispatcher_routes_to_named_vendor():
    jun = _fake_plugin("juniper", legacy=True, rows=[{"switch_port": "j"}])
    ari = _fake_plugin("arista", rows=[{"switch_port": "a"}])
    assert asyncio.run(_dispatcher([jun, ari]).discover("10.0.0.1", "arista")) == [{"switch_port": "a"}]
    jun.discover.assert_not_called()


def test_dispatcher_unknown_vendor_raises():
    jun = _fake_plugin("juniper", legacy=True, rows=[{"switch_port": "j"}])
    with pytest.raises(SwitchDiscoveryError):
        asyncio.run(_dispatcher([jun]).discover("10.0.0.1", "nope"))
    jun.discover.assert_not_called()


def test_dispatcher_single_plugin_auto_selected():
    ari = _fake_plugin("arista", rows=[{"switch_port": "a"}])
    assert asyncio.run(_dispatcher([ari]).discover("10.0.0.1")) == [{"switch_port": "a"}]


def test_dispatcher_multiple_requires_vendor():
    # The legacy-owning plugin (juniper) must not be auto-picked for an Arista
    # switch; with >1 plugin the vendor is required, so this raises instead of
    # querying the wrong one.
    ari = _fake_plugin("arista", rows=[{"switch_port": "a"}])
    jun = _fake_plugin("juniper", legacy=True, rows=[{"switch_port": "j"}])
    with pytest.raises(SwitchDiscoveryError):
        asyncio.run(_dispatcher([ari, jun]).discover("10.0.0.1"))
    ari.discover.assert_not_called()
    jun.discover.assert_not_called()


def test_dispatcher_propagates_query_failure():
    boom = _fake_plugin("juniper", legacy=True, error=SSHHelperException("unreachable"))
    with pytest.raises(SSHHelperException):
        asyncio.run(_dispatcher([boom]).discover("10.0.0.1"))


# ---- action_discover_hosts() guards


def test_action_requires_switch_ip():
    cli, _ = _cli_with_existing([])
    cli.cli_args = {"switch_ip": None, "ifswitchvendor": None, "apply": False, "host": None}
    with pytest.raises(CliException):
        cli.action_discover_hosts()


def test_action_apply_requires_host():
    cli, _ = _cli_with_existing([])
    cli.cli_args = {"switch_ip": "10.0.0.1", "ifswitchvendor": None, "apply": True, "host": None}
    disp = MagicMock()
    disp.discover = AsyncMock(
        return_value=[
            {
                "switch_port": "Et1",
                "mac_address": "00:11:22:33:44:55",
                "neighbor": "host01",
                "name": "em1",
                "trunk": False,
            }
        ]
    )
    with patch("quads.cli.cli.get_switch_dispatcher", return_value=disp):
        with pytest.raises(CliException):
            cli.action_discover_hosts()


def test_action_failed_query_raises_clean_error():
    cli, _ = _cli_with_existing([])
    cli.cli_args = {"switch_ip": "10.0.0.1", "ifswitchvendor": None, "apply": False, "host": None}
    disp = MagicMock()
    disp.discover = AsyncMock(side_effect=SSHHelperException("unreachable"))
    with patch("quads.cli.cli.get_switch_dispatcher", return_value=disp):
        with pytest.raises(CliException):
            cli.action_discover_hosts()


def test_action_selection_error_raises_clean_error():
    # A dispatcher selection failure (no/unknown/ambiguous plugin) must surface as
    # a clean CliException (nonzero exit), not escape as a raw SwitchDiscoveryError.
    cli, _ = _cli_with_existing([])
    cli.cli_args = {"switch_ip": "10.0.0.1", "ifswitchvendor": "nope", "apply": False, "host": None}
    disp = MagicMock()
    disp.discover = AsyncMock(side_effect=SwitchDiscoveryError("no enabled switch plugin named 'nope'"))
    with patch("quads.cli.cli.get_switch_dispatcher", return_value=disp):
        with pytest.raises(CliException):
            cli.action_discover_hosts()


def test_action_empty_switch_exits_zero():
    cli, _ = _cli_with_existing([])
    cli.cli_args = {"switch_ip": "10.0.0.1", "ifswitchvendor": None, "apply": False, "host": None}
    disp = MagicMock()
    disp.discover = AsyncMock(return_value=[])
    with patch("quads.cli.cli.get_switch_dispatcher", return_value=disp):
        assert cli.action_discover_hosts() == 0


if __name__ == "__main__":
    test_parse_lldp_neighbors()
    test_parse_fdb_strips_unit_and_groups_trunk()
    test_parse_fdb_ignores_non_port_rows()
    test_parse_lldp_strips_logical_unit()
    test_discover_matches_unit_suffixed_lldp()
    test_discover_joins_lldp_and_fdb()
    test_discover_raises_when_command_fails()
    test_discover_normalizes_unresolvable_ip()
    test_discover_normalizes_dead_session()
    test_arista_parse_lldp_neighbors_skips_summary_and_header()
    test_arista_parse_fdb_normalizes_dotted_macs()
    test_arista_parse_fdb_skips_multicast_and_broadcast()
    test_arista_discover_joins_lldp_and_fdb()
    test_apply_updates_matching_mac_and_creates_new()
    test_apply_is_a_noop_when_nothing_changed()
    test_apply_falls_back_to_nicn_when_lldp_port_id_is_a_mac()
    test_apply_skips_duplicate_mac_on_multiple_ports()
    test_apply_skips_name_collision_after_nic_swap()
    test_apply_picks_next_free_nicn_when_fallback_name_is_taken()
    test_apply_does_not_count_writes_that_fail_authorization()
    test_dispatcher_no_plugins_raises()
    test_dispatcher_routes_to_named_vendor()
    test_dispatcher_unknown_vendor_raises()
    test_dispatcher_single_plugin_auto_selected()
    test_dispatcher_multiple_requires_vendor()
    test_dispatcher_propagates_query_failure()
    test_action_requires_switch_ip()
    test_action_apply_requires_host()
    test_action_failed_query_raises_clean_error()
    test_action_selection_error_raises_clean_error()
    test_action_empty_switch_exits_zero()
    print("ok")
