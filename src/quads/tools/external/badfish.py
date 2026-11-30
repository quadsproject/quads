#!/usr/bin/env python3
import asyncio
from urllib.parse import urlparse

import aiohttp
from aiohttp import BasicAuth

import json
import logging
import os
import re
import sys
import warnings
import yaml
from quads.tools.helpers import get_or_create_event_loop

warnings.filterwarnings("ignore")

RETRIES = 15

logger = logging.getLogger(__name__)


async def badfish_factory(
    _host, _rack, _uloc, _blade, _username, _password, loop=None, _retries=RETRIES, propagate=False
):
    logger.propagate = propagate
    badfish = Badfish(_host, _rack, _uloc, _blade, _username, _password, loop, _retries)
    await badfish.init()
    return badfish


class BadfishException(Exception):
    pass


class ResourceNotFound(BadfishException):
    """Raised when a Redfish resource is not present on the host.

    Callers that treat "endpoint not present" as a graceful, degradable
    condition should catch this, while auth/transport/server errors (which also
    raise BadfishException) propagate and stay distinguishable.
    """


class Badfish:
    clear_pending_retry_delay = 10
    bios_job_poll_delay = 40  # 40s x default retries (15) = the former 600s sleep ceiling
    sleep_reset_delay = 10  # BMC settle time after an accepted power action

    def __init__(self, _host, _rack, _uloc, _blade, _username, _password, loop=None, _retries=RETRIES):
        self.host = _host
        self.rack = _rack
        self.uloc = _uloc
        self.blade = _blade
        self.username = _username
        self.password = _password
        self.retries = _retries
        self.host_uri = "https://%s" % _host
        self.redfish_uri = "/redfish/v1"
        self.root_uri = "%s%s" % (self.host_uri, self.redfish_uri)
        self.semaphore = asyncio.Semaphore(50)
        if not loop:
            self.loop = get_or_create_event_loop()
        else:
            self.loop = loop

        self.system_resource = None
        self.manager_resource = None
        self.bios_uri = None
        self.boot_devices = None
        self.boot_sources_resource = None
        self.vendor = None
        self.virtual_media_resource = None
        self.os_deployment_resource = None
        self.jobs_resource = None
        self.dell_job_service_resource = None
        self.network_adapters_resource = None
        self.boot_seq_attr = None
        self.boot_mode_readable = True

    async def init(self):
        await self.validate_credentials()
        self.system_resource = await self.find_systems_resource()
        self.manager_resource = await self.find_managers_resource()
        self.bios_uri = "%s/Bios/Settings" % self.system_resource[len(self.redfish_uri) :]

    @staticmethod
    def progress_bar(value, end_value, state, bar_length=20):
        ratio = float(value) / end_value
        arrow = "-" * int(round(ratio * bar_length) - 1) + ">"
        spaces = " " * (bar_length - len(arrow))
        percent = int(round(ratio * 100))

        if state.lower() == "on":
            state = "On  "
        ret = "\r" if percent != 100 else "\n"
        sys.stdout.write("\r- POLLING: [{0}] {1}% - Host state: {2}{3}".format(arrow + spaces, percent, state, ret))
        sys.stdout.flush()

    @staticmethod
    async def error_handler(_response):
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except Exception:
            logger.error("Error reading response from host.")
            raise BadfishException

        if "error" in data:
            message = data["error"]["@Message.ExtendedInfo"][0].get("Message")
            if not message:
                message = data["error"]["@Message.ExtendedInfo"][0].get("MessageArgs")
            detail_message = str(message)
            logger.warning(detail_message)

        raise BadfishException

    async def get_request(self, uri, _continue=False):
        try:
            async with self.semaphore:
                async with aiohttp.ClientSession(loop=self.loop) as session:
                    async with session.get(
                        uri,
                        auth=BasicAuth(self.username, self.password),
                        verify_ssl=False,
                        timeout=120,
                    ) as _response:
                        await _response.text("utf-8", "ignore")
        except Exception as ex:
            if _continue:
                return
            else:
                logger.debug(str(ex))
                raise BadfishException("Failed to communicate with server.")
        return _response

    async def post_request(self, uri, payload, headers):
        try:
            async with self.semaphore:
                async with aiohttp.ClientSession(loop=self.loop) as session:
                    async with session.post(
                        uri,
                        data=json.dumps(payload),
                        headers=headers,
                        auth=BasicAuth(self.username, self.password),
                        verify_ssl=False,
                        timeout=120,
                    ) as _response:
                        if _response.status != 204:
                            await _response.text("utf-8", "ignore")
                        else:
                            return _response
        except (Exception, TimeoutError):
            logger.exception("Failed to communicate with server.")
            raise BadfishException
        return _response

    async def patch_request(self, uri, payload, headers, _continue=False):
        try:
            async with self.semaphore:
                async with aiohttp.ClientSession(loop=self.loop) as session:
                    async with session.patch(
                        uri,
                        data=json.dumps(payload),
                        headers=headers,
                        auth=BasicAuth(self.username, self.password),
                        verify_ssl=False,
                        timeout=120,
                    ) as _response:
                        await _response.text("utf-8", "ignore")
        except Exception as ex:
            if _continue:
                return
            else:
                logger.debug(ex)
                logger.error("Failed to communicate with server.")
                raise BadfishException
        return _response

    async def delete_request(self, uri, headers):
        try:
            async with self.semaphore:
                async with aiohttp.ClientSession(loop=self.loop) as session:
                    async with session.delete(
                        uri,
                        headers=headers,
                        auth=BasicAuth(self.username, self.password),
                        ssl=False,
                    ) as _response:
                        await _response.read()
        except (Exception, TimeoutError):
            logger.exception("Failed to communicate with server.")
            raise BadfishException
        return _response

    async def get_interfaces_by_type(self, host_type, _interfaces_path):
        definitions = await self.read_yaml(_interfaces_path)

        host_name_split = self.host.split(".")[0].split("-")
        host_model = host_name_split[-1]
        host_blade = host_name_split[-2]
        uloc = host_name_split[-3]
        rack = host_name_split[-4]

        prefix = [host_type, rack, uloc]

        b_pattern = re.compile("b0[0-9]")
        if b_pattern.match(host_blade):
            host_model = "%s_%s" % (host_model, host_blade)

        len_prefix = len(prefix)
        for _ in range(len_prefix):
            prefix_string = "_".join(prefix)
            key = "%s_%s_interfaces" % (prefix_string, host_model)
            interfaces_string = definitions.get(key)
            if interfaces_string:
                return interfaces_string.split(",")
            else:
                prefix.pop()

        logger.error(f"Couldn't find a valid key defined on the interfaces yaml: {key}")
        raise BadfishException

    async def get_boot_seq(self):
        bios_boot_mode = await self.get_bios_boot_mode()
        if bios_boot_mode == "Uefi":
            return "UefiBootSeq"
        else:
            return "BootSeq"

    async def get_bios_boot_mode(self):
        logger.debug("Getting bios boot mode.")
        _uri = "%s%s/Bios" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_uri)

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except ValueError:
            logger.error("Could not retrieve Bios Boot mode.")
            raise BadfishException

        try:
            bios_boot_mode = data["Attributes"]["BootMode"]
            self.boot_mode_readable = True
            return bios_boot_mode
        except KeyError:
            self.boot_mode_readable = False
            logger.warning("Could not retrieve Bios Attributes. Assuming Bios.")
            return "Bios"

    async def get_bios_attributes_registry(self):
        logger.debug("Getting BIOS attribute registry.")
        _uri = "%s%s/Bios/BiosRegistry" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_uri)
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except Exception as ex:
            logger.error(f"Failed to parse JSON response: {ex}")
            raise BadfishException

        if not data:
            logger.error("Operation not supported by vendor.")
            return False

        return data

    async def get_bios_attribute_registry(self, attribute):
        data = await self.get_bios_attributes_registry()
        attribute_value = await self.get_bios_attribute(attribute)
        for entry in data["RegistryEntries"]["Attributes"]:
            entries = [low_entry.lower() for low_entry in entry.values() if isinstance(low_entry, str)]
            if attribute.lower() in entries:
                for values in entry.items():
                    if values[0] == "CurrentValue":
                        logger.info(f"{values[0]}: {attribute_value}")
                    else:
                        logger.info(f"{values[0]}: {values[1]}")
                return True
        raise BadfishException(f"Unable to locate the Bios attribute: {attribute}")

    async def get_bios_attributes(self):
        logger.debug("Getting BIOS attributes.")
        _uri = "%s%s/Bios" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_uri)
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except Exception as ex:
            logger.error(f"Failed to parse JSON response: {ex}")
            raise BadfishException

        if not data:
            logger.error("Operation not supported by vendor.")
            return False

        return data

    async def get_bios_settings_attributes(self):
        logger.debug("Getting pending BIOS attributes.")
        _uri = "%s%s" % (self.root_uri, self.bios_uri)
        _response = await self.get_request(_uri)
        if _response is None or getattr(_response, "status", None) != 200:
            status = getattr(_response, "status", "unknown")
            logger.error("Failed to read pending BIOS attributes, status code is: %s." % status)
            raise BadfishException
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except Exception as ex:
            logger.error(f"Failed to parse JSON response: {ex}")
            raise BadfishException

        if not isinstance(data, dict) or "Attributes" not in data:
            logger.error("Could not retrieve pending Bios Attributes.")
            raise BadfishException

        return data

    async def get_pending_bios_attribute(self, attribute):
        data = await self.get_bios_settings_attributes()
        return data["Attributes"].get(attribute)

    async def get_bios_attribute(self, attribute):
        data = await self.get_bios_attributes()
        try:
            bios_attribute = data["Attributes"][attribute]
            return bios_attribute
        except (KeyError, TypeError):
            logger.warning("Could not retrieve Bios Attributes.")
            return None

    async def set_bios_attribute(self, attributes):
        """
        Validates and sets BIOS attributes based on the BIOS Registry.
        """
        registry_data = await self.get_bios_attributes_registry()
        current_data = await self.get_bios_attributes()
        current_attributes = current_data.get("Attributes", {})

        registry_map = {}
        if registry_data and "RegistryEntries" in registry_data:
            for entry in registry_data["RegistryEntries"]["Attributes"]:
                attr_name = entry.get("AttributeName")
                if attr_name:
                    registry_map[attr_name.lower()] = entry
                else:
                    names = [v for v in entry.values() if isinstance(v, str)]
                    for n in names:
                        registry_map[n.lower()] = entry

        _warnings = []
        _not_found = []
        payload_attributes = {}

        for attr_name, target_value in attributes.items():
            entry = registry_map.get(attr_name.lower())

            if not entry:
                _not_found.append(f"Attribute '{attr_name}' not found in BIOS Registry.")
                continue

            canonical_name = entry.get("AttributeName", attr_name)

            accepted_values = []
            if "Value" in entry:
                accepted_values = [v.get("ValueName") for v in entry["Value"] if "ValueName" in v]

            final_value = target_value
            if accepted_values:

                match = next((v for v in accepted_values if v.lower() == target_value.lower()), None)
                if match:
                    final_value = match
                else:
                    _warnings.append(
                        f"Value '{target_value}' not accepted for '{canonical_name}'. Allowed: {accepted_values}"
                    )
                    continue

            current_val = current_attributes.get(canonical_name)
            if current_val and str(current_val).lower() == str(final_value).lower():
                logger.info(f"Attribute '{canonical_name}' is already set to '{final_value}'. Ignoring.")
                continue

            payload_attributes[canonical_name] = final_value

        if _not_found:
            for msg in _not_found:
                logger.error(msg)
            raise BadfishException("One or more attributes not found in registry.")

        if _warnings:
            for msg in _warnings:
                logger.warning(msg)
            raise BadfishException("One or more values not accepted.")

        if payload_attributes:
            _payload = {"Attributes": payload_attributes}
            await self.patch_bios(_payload, insist=False)
        else:
            logger.info("No BIOS changes required.")

    async def find_boot_sources_resource(self):
        """Resolve the boot sources resource path.

        iDRAC9 serves the boot order at ``{system}/BootSources``. iDRAC10
        (Dell 17G hosts, e.g. R670) dropped that collection and serves it
        under the OEM ``{system}/Oem/Dell/DellBootSources`` resource. Return
        whichever the host exposes, caching the result.
        """
        return await self._find_resource(
            [
                "%s/BootSources" % self.system_resource,
                "%s/Oem/Dell/DellBootSources" % self.system_resource,
            ],
            "boot_sources_resource",
            "Boot order modification is not supported by this host.",
        )

    async def _find_resource(self, candidates, cache_attr, error_message):
        """Return the first candidate that responds 200, caching it in ``cache_attr``.

        Shared by the resolvers that handle iDRAC9/iDRAC10 endpoint moves.
        """
        if getattr(self, cache_attr):
            return getattr(self, cache_attr)

        for candidate in candidates:
            _response = await self.get_request("%s%s" % (self.host_uri, candidate))
            if _response and _response.status == 200:
                setattr(self, cache_attr, candidate)
                return candidate
            if _response and _response.status in (401, 403):
                message = f"Authorization error probing {candidate} (status {_response.status})."
                logger.error(message)
                raise BadfishException(message)
            if _response and _response.status >= 500:
                message = f"Server error probing {candidate} (status {_response.status})."
                logger.error(message)
                raise BadfishException(message)
            if _response:
                logger.debug("Probing %s returned status %s.", candidate, _response.status)

        logger.error(error_message)
        raise ResourceNotFound

    async def find_jobs_resource(self):
        """Resolve the Dell job collection path.

        iDRAC9 serves it at ``{manager}/Jobs``; iDRAC10 (Dell 17G hosts,
        e.g. R670) moved it to ``{manager}/Oem/Dell/Jobs``. Cache the result.
        """
        return await self._find_resource(
            ["%s/Jobs" % self.manager_resource, "%s/Oem/Dell/Jobs" % self.manager_resource],
            "jobs_resource",
            "Job collection not supported by this host.",
        )

    async def find_dell_job_service_resource(self):
        """Resolve the DellJobService path.

        iDRAC9 serves it under the legacy ``/redfish/v1/Dell/...`` namespace;
        iDRAC10 serves it under ``{manager}/Oem/Dell/DellJobService``. Cache the
        result.
        """
        return await self._find_resource(
            [
                "%s/Dell/Managers/iDRAC.Embedded.1/DellJobService" % self.redfish_uri,
                "%s/Oem/Dell/DellJobService" % self.manager_resource,
            ],
            "dell_job_service_resource",
            "DellJobService not supported by this host.",
        )

    async def find_network_adapters_resource(self):
        """Resolve the network adapters collection path.

        iDRAC9 serves it at ``{system}/NetworkAdapters``; iDRAC10 moved it to
        ``{chassis}/NetworkAdapters``. Cache the result.
        """
        _system_id = self.system_resource.split("/")[-1]
        return await self._find_resource(
            [
                "%s/NetworkAdapters" % self.system_resource,
                "%s/Chassis/%s/NetworkAdapters" % (self.redfish_uri, _system_id),
            ],
            "network_adapters_resource",
            "Network adapters not supported by this host.",
        )

    async def get_boot_devices(self):
        if not self.boot_devices:
            _boot_seq = await self.get_boot_seq()
            _uri = "%s%s" % (self.host_uri, await self.find_boot_sources_resource())
            _response = await self.get_request(_uri)

            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            if "Attributes" in data:
                boot_seq = data["Attributes"].get(_boot_seq)
                if not boot_seq and not self.boot_mode_readable:
                    # The BIOS BootMode read failed, so get_boot_seq() assumed
                    # the legacy Bios BootSeq, which is empty on a UEFI host.
                    # Only in that case fall back to the populated sequence; a
                    # genuine Bios host must not be retargeted to UefiBootSeq.
                    fallback = "UefiBootSeq" if _boot_seq == "BootSeq" else "BootSeq"
                    boot_seq = data["Attributes"].get(fallback)
                    _boot_seq = fallback
                if boot_seq:
                    self.boot_devices = boot_seq
                    self.boot_seq_attr = _boot_seq
                else:
                    logger.error("No boot devices found")
                    raise BadfishException
            else:
                logger.debug(data)
                logger.error("Boot order modification is not supported by this host.")
                raise BadfishException

    async def get_job_queue(self):
        logger.debug("Getting job queue.")
        try:
            _url = "%s%s" % (self.host_uri, await self.find_jobs_resource())
        except ResourceNotFound:
            logger.debug("Job collection not supported by this host.")
            return []
        _response = await self.get_request(_url)

        data = await _response.text("utf-8", "ignore")
        job_queue = re.findall(r"[JR]ID_.+?\d+", data)
        jobs = [job.strip("}").strip('"').strip("'") for job in job_queue]
        return jobs

    async def get_job_status(self, _job_id):
        logger.debug("Getting job status.")
        _uri = "%s%s/%s" % (self.host_uri, await self.find_jobs_resource(), _job_id)

        for _ in range(self.retries):
            _response = await self.get_request(_uri, _continue=True)
            if not _response:
                continue

            status_code = _response.status
            if status_code == 200:
                logger.info(f"Command passed to check job status {_job_id}")
                await asyncio.sleep(10)
            else:
                logger.error(f"Command failed to check job status {_job_id}, return code is %s." % status_code)

                await self.error_handler(_response)

            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            if data["Message"] == "Task successfully scheduled.":
                logger.info("Job id %s successfully scheduled." % _job_id)
                return
            else:
                logger.warning("JobStatus not scheduled, current status is: %s." % data["Message"])

        logger.error("Not able to successfully schedule the job.")
        raise BadfishException

    async def get_reset_types(self):
        logger.debug("Getting allowable reset types.")
        _url = "%s%s" % (self.host_uri, self.manager_resource)
        _response = await self.get_request(_url)
        reset_types = []
        if _response:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            if "Actions" not in data:
                logger.warning("Actions resource not found")
            else:
                manager_reset = data["Actions"].get("#Manager.Reset")
                if manager_reset:
                    reset_types = manager_reset.get("ResetType@Redfish.AllowableValues", [])
                    if not reset_types:
                        logger.warning("Could not get allowable reset types")
        return reset_types

    @staticmethod
    async def read_yaml(_yaml_file):
        with open(_yaml_file, "r") as f:
            try:
                definitions = yaml.safe_load(f)
            except yaml.YAMLError as ex:
                logger.error("Couldn't read file: %s" % _yaml_file)
                logger.debug(ex)
                raise BadfishException
        return definitions

    @staticmethod
    async def get_host_types_from_yaml(_interfaces_path):
        definitions = await Badfish.read_yaml(_interfaces_path)
        host_types = set()
        for line in definitions:
            _split = line.split("_")
            host_types.add(_split[0])

        ordered_types = sorted(list(host_types))
        return ordered_types

    async def get_host_type(self, _interfaces_path):
        await self.get_boot_devices()

        if _interfaces_path and self.boot_devices:
            host_types = await self.get_host_types_from_yaml(_interfaces_path)
            for host_type in host_types:
                match = True
                interfaces = await self.get_interfaces_by_type(host_type, _interfaces_path)
                for device in sorted(self.boot_devices[: len(interfaces)], key=lambda x: x["Index"]):
                    if device["Name"] == interfaces[device["Index"]]:
                        continue
                    else:
                        match = False
                        break
                if match:
                    return host_type

        return None

    async def validate_credentials(self):
        response = await self.get_request(self.root_uri + "/Systems")

        if response.status == 401:
            logger.error(f"Failed to authenticate. Verify your credentials for {self.host}")
            raise BadfishException

        if response.status not in [200, 201]:
            logger.error(f"Failed to communicate with {self.host}")
            raise BadfishException

    async def get_interfaces_endpoints(self):
        _uri = "%s%s/EthernetInterfaces" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_uri)

        raw = await _response.text("utf-8", "ignore")
        data = json.loads(raw.strip())

        if _response.status == 404:
            logger.debug(raw)
            logger.error("EthernetInterfaces entry point not supported by this host.")
            raise BadfishException

        endpoints = []
        if data.get("Members"):
            for member in data["Members"]:
                endpoints.append(member["@odata.id"])
        else:
            logger.error("EthernetInterfaces's Members array is either empty or missing")
            raise BadfishException

        return endpoints

    async def get_interface(self, endpoint):
        _uri = "%s%s" % (self.host_uri, endpoint)
        _response = await self.get_request(_uri)

        raw = await _response.text("utf-8", "ignore")

        if _response.status == 404:
            logger.debug(raw)
            logger.error("EthernetInterface entry point not supported by this host.")
            raise BadfishException

        data = json.loads(raw.strip())

        return data

    async def find_systems_resource(self):
        response = await self.get_request(self.root_uri)

        if response:
            raw = await response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            if "Systems" not in data:
                logger.error("Systems resource not found")
                raise BadfishException
            else:
                systems = data["Systems"]["@odata.id"]
                _response = await self.get_request(self.host_uri + systems)
                if _response:
                    raw = await _response.text("utf-8", "ignore")
                    data = json.loads(raw.strip())
                    if data.get("Members"):
                        for member in data["Members"]:
                            systems_service = member["@odata.id"]
                            logger.info("Systems service: %s." % systems_service)
                            return systems_service
                    else:
                        try:
                            msg = data.get("error").get("@Message.ExtendedInfo")[0].get("Message")
                            resolution = data.get("error").get("@Message.ExtendedInfo")[0].get("Resolution")
                            logger.error(msg)
                            logger.info(resolution)
                        except (IndexError, TypeError, AttributeError):
                            pass
                        else:
                            logger.error("ComputerSystem's Members array is either empty or missing")
                        raise BadfishException

    async def find_managers_resource(self):
        response = await self.get_request(self.root_uri)
        if response:
            raw = await response.text("utf-8", "ignore")
            data = json.loads(raw.strip())

            self.vendor = "Dell" if "Dell" in data["Oem"] else "Supermicro"

            if "Managers" not in data:
                logger.error("Managers resource not found")
                raise BadfishException
            else:
                managers = data["Managers"]["@odata.id"]
                response = await self.get_request(self.host_uri + managers)
                if response:
                    raw = await response.text("utf-8", "ignore")
                    data = json.loads(raw.strip())
                    if data.get("Members"):
                        for member in data["Members"]:
                            managers_service = member["@odata.id"]
                            logger.info("Managers service: %s." % managers_service)
                            return managers_service
                    else:
                        logger.error("Manager's Members array is either empty or missing")
                        raise BadfishException

    async def get_power_state(self):
        _uri = "%s%s" % (self.host_uri, self.system_resource)
        logger.debug("url: %s" % _uri)

        _response = await self.get_request(_uri, _continue=True)
        if not _response:
            return "Down"

        if _response.status == 200:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        else:
            logger.debug("Couldn't get power state. Retrying.")
            return "Down"

        if not data.get("PowerState"):
            raise BadfishException("Power state not found. Try to racreset.")
        else:
            logger.debug("Current server power state is: %s." % data["PowerState"])

        return data["PowerState"]

    async def set_power_state(self, state):
        if state.lower() not in ["on", "off"]:
            raise BadfishException("Power state not valid. 'on' or 'off' only accepted.")

        _uri = "%s%s" % (self.host_uri, self.system_resource)
        logger.debug("url: %s" % _uri)

        _response = await self.get_request(_uri, _continue=True)
        if not _response:
            raise BadfishException("Couldn't get power state.")

        if _response.status == 200:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        else:
            raise BadfishException("Couldn't get power state.")

        if not data.get("PowerState"):
            raise BadfishException("Couldn't get power state.")
        else:
            logger.debug("Current server power state is: %s." % data["PowerState"])

        if state.lower() == "off":
            if data["PowerState"].lower() == "off":
                logger.info("Power state appears to be already set to 'off'.")
                return data["PowerState"]
            if not await self.send_reset("ForceOff", "power off"):
                raise BadfishException("Couldn't set power state to 'off'.")
        elif state.lower() == "on":
            if data["PowerState"].lower() == "on":
                logger.info("Power state appears to be already set to 'on'.")
                return data["PowerState"]
            if not await self.send_reset("On", "power on"):
                raise BadfishException("Couldn't set power state to 'on'.")

        return data["PowerState"]

    async def change_boot(self, host_type, interfaces_path, pxe=False):
        if interfaces_path:
            host_types = await self.get_host_types_from_yaml(interfaces_path)
            if host_type.lower() not in host_types:
                logger.error(f"Expected values for -t argument are: {host_types}")
                raise BadfishException
            if not os.path.exists(interfaces_path):
                logger.error("No such file or directory: %s." % interfaces_path)
                raise BadfishException
        else:
            logger.error("You must provide a path to the interfaces yaml via `-i` optional argument.")
            raise BadfishException

        _type = await self.get_host_type(interfaces_path)
        if (_type and _type.lower() != host_type.lower()) or not _type:
            await self.clear_job_queue()
            await self.change_boot_order(host_type, interfaces_path)

            if pxe:
                await self.set_next_boot_pxe()

            job_id = await self.create_bios_config_job(self.bios_uri)
            if job_id:
                await self.get_job_status(job_id)

            if not await self.reboot_server():
                logger.error("Reboot refused for %s; BIOS config job left scheduled for the next retry." % self.host)
                return False

            # Wait for the queued BIOS config job to clear instead of a fixed sleep;
            # a no-op leaves an empty queue and never reaches this branch. A transient
            # job-queue read error means "unknown", so keep waiting rather than abort.
            for _ in range(self.retries):
                try:
                    if not await self.has_pending_bios_job():
                        break
                except BadfishException:
                    logger.warning("Could not read job queue on %s; will keep waiting." % self.host)
                await asyncio.sleep(self.bios_job_poll_delay)
            else:
                logger.warning(
                    "BIOS config job on %s did not clear after %s polls; proceeding." % (self.host, self.retries)
                )

        else:
            # Already on the requested boot order: a no-op is success, not failure.
            # Callers (prepare_host_hardware) abort the rebuild on a False return.
            logger.info("No changes were made since the boot order already matches the requested.")
        return True

    async def change_boot_order(self, _host_type, _interfaces_path):
        interfaces = await self.get_interfaces_by_type(_host_type, _interfaces_path)

        await self.get_boot_devices()
        devices = [device["Name"] for device in self.boot_devices]
        valid_devices = [device for device in interfaces if device in devices]
        if len(valid_devices) < len(interfaces):
            diff = [device for device in interfaces if device not in valid_devices]
            logger.warning("Some interfaces are not valid boot devices. Ignoring: %s" % ", ".join(diff))
        change = False
        for i, interface in enumerate(valid_devices):
            for device in self.boot_devices:
                if interface == device["Name"]:
                    if device["Index"] != i:
                        device["Index"] = i
                        change = True
                    break

        if change:
            await self.patch_boot_seq()

        else:
            logger.warning("No changes were made since the boot order already matches the requested.")

    async def patch_boot_seq(self):
        _boot_seq = self.boot_seq_attr or await self.get_boot_seq()
        boot_sources_resource = await self.find_boot_sources_resource()
        url = "%s%s/Settings" % (self.host_uri, boot_sources_resource)
        payload = {"Attributes": {_boot_seq: self.boot_devices}}
        headers = {"content-type": "application/json"}
        response = None
        _status_code = 400

        for _ in range(self.retries):
            if _status_code not in (200, 202, 204):
                response = await self.patch_request(url, payload, headers, True)
                if response:
                    raw = await response.text("utf-8", "ignore")
                    logger.debug(raw)
                    _status_code = response.status
            else:
                break

        if _status_code in (200, 202, 204):
            logger.info("PATCH command passed to update boot order.")
        else:
            logger.error("There was something wrong with your request.")

            if response:
                await self.error_handler(response)

    async def set_next_boot_pxe(self):
        _url = "%s%s" % (self.host_uri, self.system_resource)
        _payload = {
            "Boot": {
                "BootSourceOverrideTarget": "Pxe",
                "BootSourceOverrideEnabled": "Once",
            }
        }
        _headers = {"content-type": "application/json"}
        _response = await self.patch_request(_url, _payload, _headers)

        await asyncio.sleep(5)

        if _response.status == 200:
            logger.info('PATCH command passed to set next boot onetime boot device to: "%s".' % "Pxe")
        else:
            logger.error("Command failed, error code is %s." % _response.status)

            await self.error_handler(_response)

    async def check_supported_idrac_version(self):
        try:
            _url = "%s%s" % (self.host_uri, await self.find_dell_job_service_resource())
        except ResourceNotFound:
            logger.warning("iDRAC version installed does not support DellJobService")
            return False
        _response = await self.get_request(_url)
        if _response.status != 200:
            logger.warning("iDRAC version installed does not support DellJobService")
            return False

        return True

    async def check_supported_network_interfaces(self, endpoint):
        _url = "%s%s/%s" % (self.host_uri, self.system_resource, endpoint)
        _response = await self.get_request(_url)
        if _response.status != 200:
            return False

        return True

    async def delete_job_queue_dell(self):
        _url = "%s%s/Actions/DellJobService.DeleteJobQueue" % (
            self.host_uri,
            await self.find_dell_job_service_resource(),
        )
        _payload = {"JobID": "JID_CLEARALL"}
        _headers = {"content-type": "application/json"}
        response = await self.post_request(_url, _payload, _headers)
        if response.status == 200:
            logger.info("Job queue for iDRAC %s successfully cleared." % self.host)
        else:
            raw = await response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            if data.get("error"):
                if data["error"].get("@Message.ExtendedInfo"):
                    logger.debug(data["error"].get("@Message.ExtendedInfo"))
            logger.error("Job queue not cleared, there was something wrong with your request.")
            raise BadfishException

    async def delete_job_queue_force(self):
        _url = "%s%s" % (self.host_uri, await self.find_jobs_resource())
        _headers = {"content-type": "application/json"}
        url = "%s/JID_CLEARALL_FORCE" % _url
        try:
            _response = await self.delete_request(url, _headers)
        except BadfishException:
            logger.warning("There was something wrong clearing the job queue.")
            raise
        return _response

    async def clear_job_list(self, _job_queue):
        _url = "%s%s" % (self.host_uri, await self.find_jobs_resource())
        _headers = {"content-type": "application/json"}
        logger.warning("Clearing job queue for job IDs: %s." % _job_queue)
        failed = False
        for _job in _job_queue:
            job = _job.strip("'")
            url = "%s/%s" % (_url, job)
            response = await self.delete_request(url, _headers)
            if response.status != 200:
                failed = True

        if not failed:
            logger.info("Job queue for iDRAC %s successfully cleared." % self.host)
        else:
            logger.error("Job queue not cleared, there was something wrong with your request.")
            raise BadfishException

    async def clear_job_queue(self):
        _job_queue = await self.get_job_queue()
        if _job_queue:
            supported = await self.check_supported_idrac_version()
            if supported:
                await self.delete_job_queue_dell()
            else:
                try:
                    _response = await self.delete_job_queue_force()
                    if _response.status == 400:
                        await self.clear_job_list(_job_queue)
                except BadfishException:
                    logger.info("Attempting to clear job list instead.")
                    await self.clear_job_list(_job_queue)
        else:
            logger.warning("Job queue already cleared for iDRAC %s, DELETE command will not execute." % self.host)

    async def clear_pending_bios(self):
        _url = "%s%s/Actions/Oem/DellManager.ClearPending" % (self.root_uri, self.bios_uri)
        _headers = {"content-type": "application/json"}
        for attempt in range(2):
            _response = await self.post_request(_url, {}, _headers)
            if _response.status in [200, 202, 204]:
                logger.info("Command passed to clear pending BIOS configuration.")
                return
            body = await _response.text("utf-8", "ignore")
            if _response.status == 400 and "RAC1035" in body:
                logger.info("No pending BIOS values to clear.")
                return
            if _response.status == 400 and "SYS011" in body and attempt == 0:
                logger.warning("Pending BIOS configuration is busy; retrying ClearPending after settle.")
                await asyncio.sleep(self.clear_pending_retry_delay)
                continue
            logger.error("Command failed to clear pending BIOS configuration, status code is %s." % _response.status)
            await self.error_handler(_response)
            return

    async def has_pending_bios_job(self):
        jobs_resource = await self.find_jobs_resource()
        for job_id in await self.get_job_queue():
            _url = "%s%s/%s" % (self.host_uri, jobs_resource, job_id)
            _response = await self.get_request(_url, _continue=True)
            if _response is None or _response.status != 200:
                status = getattr(_response, "status", "unreachable")
                logger.warning("Could not read job %s on %s, status is %s; skipping." % (job_id, self.host, status))
                continue
            try:
                data = json.loads((await _response.text("utf-8", "ignore")).strip())
            except ValueError:
                logger.warning("Could not parse job %s on %s; skipping." % (job_id, self.host))
                continue
            if data.get("JobState") in ("New", "Scheduled", "Running") and data.get("JobType") == "BIOSConfiguration":
                return True
        return False

    async def list_job_queue(self):
        _job_queue = await self.get_job_queue()
        if _job_queue:
            logger.info("Found active jobs:")
            for job in _job_queue:
                logger.info(job)
        else:
            logger.info("No active jobs found.")

    async def create_job(self, _url, _payload, _headers, expected=None):
        if not expected:
            # Dell Redfish returns 201 Created when a config job is accepted.
            expected = [200, 201, 204]
        _response = await self.post_request(_url, _payload, _headers)

        status_code = _response.status

        if status_code in expected:
            logger.info("POST command passed to create target config job.")
        elif status_code == 400 and "already committed" in (await _response.text("utf-8", "ignore")).lower():
            # On Dell iDRAC9 the Bios/Settings PATCH with SettingsApplyTime
            # (OnReset) already schedules the BIOS configuration job, so the
            # explicit create job request is refused as "already committed".
            logger.info("BIOS config job already scheduled by settings patch; continuing.")
        else:
            logger.error("POST command failed to create BIOS config job, status code is %s." % status_code)

            await self.error_handler(_response)

    async def create_bios_config_job(self, uri):
        _url = "%s%s" % (self.host_uri, await self.find_jobs_resource())
        _payload = {"TargetSettingsURI": "%s%s" % (self.redfish_uri, uri)}
        _headers = {"content-type": "application/json"}
        await self.create_job(_url, _payload, _headers)

    async def send_reset(self, reset_type, action="reset"):
        _url = "%s%s/Actions/ComputerSystem.Reset" % (
            self.host_uri,
            self.system_resource,
        )
        _payload = {"ResetType": reset_type}
        _headers = {"content-type": "application/json"}
        _response = await self.post_request(_url, _payload, _headers)

        status_code = _response.status
        if status_code in [200, 204]:
            logger.info("Command passed to %s server (%s), code return is %s." % (reset_type, action, status_code))
            await asyncio.sleep(self.sleep_reset_delay)
            return True
        elif status_code in [409, 400]:
            logger.warning(
                "Command failed to %s server (%s), host appears to be already in that state." % (reset_type, action)
            )
            return False
        else:
            logger.error("Command failed to %s server (%s), status code is: %s." % (reset_type, action, status_code))
            await self.error_handler(_response)

    async def reboot_server(self, graceful=False):
        logger.debug("Rebooting server: %s." % self.host)
        power_state = await self.get_power_state()
        if power_state.lower() == "down":
            logger.error("BMC unreachable for %s, cannot reboot." % self.host)
            return False
        if power_state.lower() == "on":
            graceful_off = True
            host_down = True
            if graceful:
                graceful_off = await self.send_reset("GracefulRestart", "graceful restart")
                if not graceful_off:
                    if not await self.send_reset("ForceOff", "forced shutdown"):
                        logger.error("Forced shutdown refused for %s, cannot reboot." % self.host)
                        return False

                host_down = await self.polling_host_state("Off")

                if not host_down:
                    logger.warning("Unable to graceful shutdown the server, will perform forced shutdown now.")
                    if not await self.send_reset("ForceOff", "forced shutdown"):
                        logger.error("Forced shutdown refused for %s, cannot reboot." % self.host)
                        return False
            else:
                if not await self.send_reset("ForceOff", "forced shutdown"):
                    logger.error("Forced shutdown refused for %s, cannot reboot." % self.host)
                    return False

            # the Down poll only proves the BMC answers; verify the host is
            # off before powering on so a dropped ForceOff cannot end in a
            # never-cycled True. An accepted GracefulRestart powers the host
            # back on itself and already verified Off, so do not re-poll it.
            force_off_sent = not graceful or not graceful_off or not host_down
            if force_off_sent and not await self.polling_host_state("Off"):
                logger.error("Host %s never powered off after ForceOff." % self.host)
                return False

            if not await self._power_on_verified():
                logger.error("Power on refused for %s after forced shutdown." % self.host)
                return False

        elif power_state.lower() == "off":
            if not await self._power_on_verified():
                logger.error("Power on refused for %s, cannot reboot." % self.host)
                return False
        else:
            logger.error(
                "Power state %s for %s is not actionable for reboot (on/off/down expected)." % (power_state, self.host)
            )
            return False
        return True

    async def reset_idrac(self):
        logger.debug("Running reset iDRAC.")
        _reset_types = await self.get_reset_types()
        reset_type = "ForceRestart"
        if reset_type not in _reset_types:
            for rt in _reset_types:
                if "restart" in rt.lower():
                    reset_type = rt
        _url = "%s%s/Actions/Manager.Reset/" % (self.host_uri, self.manager_resource)
        _payload = {"ResetType": reset_type}
        _headers = {"content-type": "application/json"}
        logger.debug("url: %s" % _url)
        logger.debug("payload: %s" % _payload)
        logger.debug("headers: %s" % _headers)
        _response = await self.post_request(_url, _payload, _headers)

        status_code = _response.status
        if status_code == 204:
            logger.info("Status code %s returned for POST command to reset iDRAC." % status_code)
        else:
            data = await _response.text("utf-8", "ignore")
            logger.error("Status code %s returned, error is: \n%s." % (status_code, data))
            raise BadfishException
        await asyncio.sleep(15)

        logger.info("iDRAC will now reset and be back online within a few minutes.")
        return True

    async def reset_bios(self):
        logger.debug("Running BIOS reset.")
        _url = "%s%s/Bios/Actions/Bios.ResetBios/" % (
            self.host_uri,
            self.system_resource,
        )
        _payload = {}
        _headers = {"content-type": "application/json"}
        logger.debug("url: %s" % _url)
        logger.debug("payload: %s" % _payload)
        logger.debug("headers: %s" % _headers)
        _response = await self.post_request(_url, _payload, _headers)

        status_code = _response.status
        if status_code in [200, 204]:
            logger.info("Status code %s returned for POST command to reset BIOS." % status_code)
        else:
            data = await _response.text("utf-8", "ignore")
            logger.error("Status code %s returned, error is: \n%s." % (status_code, data))
            raise BadfishException

        logger.info("BIOS will now reset and be back online within a few minutes.")
        return True

    async def boot_to(self, device, skip_job=False):
        device_check = await self.check_device(device)
        if device_check:
            await self.clear_job_queue()
            await self.send_one_time_boot(device)
            if not skip_job:
                await self.create_bios_config_job(self.bios_uri)
        else:
            raise BadfishException
        return True

    async def boot_to_type(self, host_type, _interfaces_path):
        if _interfaces_path:
            if not os.path.exists(_interfaces_path):
                logger.error("No such file or directory: %s." % _interfaces_path)
                raise BadfishException
        else:
            logger.error("You must provide a path to the interfaces yaml via `-i` optional argument.")
            raise BadfishException
        host_types = await self.get_host_types_from_yaml(_interfaces_path)
        if host_type.lower() not in host_types:
            logger.error(f"Expected values for -t argument are: {host_types}")
            raise BadfishException

        device = await self.get_host_type_boot_device(host_type, _interfaces_path)

        await self.boot_to(device)

    async def boot_to_mac(self, mac_address):
        interfaces_endpoints = await self.get_interfaces_endpoints()

        device = None
        for endpoint in interfaces_endpoints:
            interface = await self.get_interface(endpoint)
            if interface.get("MACAddress", "").upper() == mac_address.upper():
                device = interface.get("Id")
                break

        if device:
            await self.boot_to(device)
        else:
            logger.error("MAC Address does not match any of the existing")
            raise BadfishException

    async def send_one_time_boot(self, device):
        boot_seq = await self.get_boot_seq()
        _payload = {
            "Attributes": {
                "OneTimeBootMode": f"OneTime{boot_seq}",
                f"OneTime{boot_seq}Dev": device,
            }
        }
        await self.patch_bios(_payload)

    async def patch_bios(self, payload, insist=True):
        _url = "%s%s" % (self.root_uri, self.bios_uri)
        _headers = {"content-type": "application/json"}
        _first_reset = False
        payload_patch = {"@Redfish.SettingsApplyTime": {"ApplyTime": "OnReset"}}
        payload_patch.update(payload)
        for i in range(self.retries):
            _response = await self.patch_request(_url, payload_patch, _headers)
            status_code = _response.status
            if status_code in [200, 202]:
                logger.info("Command passed to set BIOS attribute pending values.")
                break
            else:
                if status_code == 400 and not insist:
                    body = (await _response.text("utf-8", "ignore")).lower()
                    if "already committed" in body:
                        pending = await self.get_bios_settings_attributes()
                        requested = payload.get("Attributes", {}) if isinstance(payload, dict) else {}
                        pending_attributes = pending.get("Attributes", {}) if isinstance(pending, dict) else {}
                        if requested and all(
                            str(pending_attributes.get(name, "")).lower() == str(value).lower()
                            for name, value in requested.items()
                        ):
                            if await self.has_pending_bios_job():
                                logger.info("BIOS pending configuration contains requested values; reboot required.")
                                break
                            logger.error("BIOS pending configuration has no scheduled config job.")
                        else:
                            logger.error("BIOS pending configuration does not match requested values.")
                logger.error("Command failed, error code is: %s." % status_code)
                if status_code == 503 and i + 1 != self.retries:
                    logger.info("Retrying to send one time boot.")
                    continue
                elif status_code == 400 and insist and i + 1 != self.retries:
                    await self.clear_job_queue()
                    if not _first_reset:
                        await self.reset_idrac()
                        await asyncio.sleep(10)
                        _first_reset = True
                        await self.polling_host_state("On")
                    continue
                await self.error_handler(_response)

    async def check_boot(self, _interfaces_path):
        if _interfaces_path:

            _host_type = await self.get_host_type(_interfaces_path)

            if _host_type:
                logger.warning("Current boot order is set to: %s." % _host_type)
            else:
                await self.get_boot_devices()

                logger.warning("Current boot order does not match any of the given.")
                logger.info("Current boot order:")
                for device in sorted(self.boot_devices, key=lambda x: x["Index"]):
                    logger.info("%s: %s" % (int(device["Index"]) + 1, device["Name"]))

        else:

            await self.get_boot_devices()
            logger.info("Current boot order:")
            for device in sorted(self.boot_devices, key=lambda x: x["Index"]):
                logger.info("%s: %s" % (int(device["Index"]) + 1, device["Name"]))
        return True

    async def check_device(self, device):
        logger.debug("Checking device %s." % device)
        await self.get_boot_devices()
        logger.debug(self.boot_devices)
        if self.boot_devices:
            boot_devices = [_device["Name"].lower() for _device in self.boot_devices]
            if device.lower() in boot_devices:
                return True
            else:
                logger.error("Device %s does not match any of the existing for host %s" % (device, self.host))
                return False
        else:
            logger.error(f"No boot devices found for {self.host}")
            return False

    async def polling_host_state(self, state, equals=True):
        state_str = "Not %s" % state if not equals else state
        logger.info("Polling for host state: %s" % state_str)
        desired_state = False
        for count in range(self.retries):
            current_state = await self.get_power_state()
            if equals:
                desired_state = current_state.lower() == state.lower()
            else:
                desired_state = current_state.lower() != state.lower()
            await asyncio.sleep(5)
            if desired_state:
                self.progress_bar(self.retries, self.retries, current_state)
                break
            self.progress_bar(count, self.retries, current_state)

        return desired_state

    async def _power_on_verified(self):
        accepted = await self.send_reset("On", "power on")
        if not accepted:
            # an iDRAC can 409 an On for a host that is already up or still
            # powering on; a readable On/PoweringOn state is success
            power_state = await self.get_power_state()
            if power_state.lower() not in ("on", "poweringon"):
                return False
        return True

    async def get_firmware_inventory(self):
        logger.debug("Getting firmware inventory for all devices supported by iDRAC.")

        _url = "%s/UpdateService/FirmwareInventory/" % self.root_uri
        _response = await self.get_request(_url)

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except ValueError:
            logger.error("Not able to access Firmware inventory.")
            raise BadfishException
        installed_devices = []
        if "error" in data:
            logger.debug(data["error"])
            logger.error("Not able to access Firmware inventory.")
            raise BadfishException
        for device in data["Members"]:
            a = device["@odata.id"]
            a = a.replace("/redfish/v1/UpdateService/FirmwareInventory/", "")
            if "Installed" in a:
                installed_devices.append(a)

        for device in installed_devices:
            logger.debug("Getting device info for %s" % device)
            _uri = "%s/UpdateService/FirmwareInventory/%s" % (self.root_uri, device)

            _response = await self.get_request(_uri, _continue=True)
            if not _response:
                continue

            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            for info in data.items():
                if "odata" not in info[0] and "Description" not in info[0]:
                    logger.info("%s: %s" % (info[0], info[1]))

            logger.info("*" * 48)

    async def get_host_type_boot_device(self, host_type, _interfaces_path):
        if _interfaces_path:
            interfaces = await self.get_interfaces_by_type(host_type, _interfaces_path)
        else:
            logger.error("You must provide a path to the interfaces yaml via `-i` optional argument.")
            raise BadfishException

        return interfaces[0]

    @staticmethod
    def is_optical_media(_id, media_types=None):
        """Whether a VirtualMedia member is the virtual optical drive."""
        if "CD" in str(_id):
            return True
        return bool(set(media_types or []) & {"CD", "DVD"})

    async def find_virtual_media_resource(self):
        """Resolve the virtual media collection.

        iDRAC10 dropped the collection under the manager resource and only
        serves it under the system resource.
        """
        if self.virtual_media_resource:
            return self.virtual_media_resource

        if self.vendor == "Supermicro":
            candidates = ["%s/VM1" % self.manager_resource]
        else:
            candidates = [
                "%s/VirtualMedia" % self.manager_resource,
                "%s/VirtualMedia" % self.system_resource,
            ]

        for candidate in candidates:
            _response = await self.get_request("%s%s" % (self.host_uri, candidate))
            if _response.status == 200:
                self.virtual_media_resource = candidate
                return candidate

        raise BadfishException("Not able to access virtual media resource.")

    async def get_virtual_media_device(self, vm_config, prefer_inserted=False):
        """Resolve the virtual optical media device from a media collection.

        iDRAC10 exposes two optical-capable instances ("1" and "2"), so member
        order is not enough: with prefer_inserted the member actually holding
        media wins, falling back to the first optical member.
        """
        if prefer_inserted:
            fallback = None
            for member in vm_config:
                try:
                    _response = await self.get_request("%s%s" % (self.host_uri, member))
                    raw = await _response.text("utf-8", "ignore")
                    data = json.loads(raw.strip())
                    if not isinstance(data, dict):
                        raise ValueError
                    if not self.is_optical_media(data.get("Id"), data.get("MediaTypes")):
                        continue
                    if str(data.get("Inserted")).lower() == "true":
                        return member
                    if fallback is None:
                        fallback = member
                except (ValueError, AttributeError, BadfishException):
                    logger.warning("Could not parse virtual media member %s; skipping." % member)
                    continue
            if fallback is not None:
                return fallback
            # Nothing queryable: fall back to the name match so a
            # single-member iDRAC9 eject still works when its GET fails.
            for member in vm_config:
                if self.is_optical_media(member.split("/")[-1]):
                    return member
            raise BadfishException("No virtual optical media device found.")

        for member in vm_config:
            if self.is_optical_media(member.split("/")[-1]):
                return member

        for member in vm_config:
            _response = await self.get_request("%s%s" % (self.host_uri, member))
            try:
                raw = await _response.text("utf-8", "ignore")
                data = json.loads(raw.strip())
            except ValueError:
                raise BadfishException("There was something wrong getting values for VirtualMedia")
            if self.is_optical_media(data.get("Id"), data.get("MediaTypes")):
                return member

        raise BadfishException("No virtual optical media device found.")

    async def get_virtual_media_config(self):
        vm_resource = await self.find_virtual_media_resource()

        _uri = "%s%s" % (self.host_uri, vm_resource)
        _response = await self.get_request(_uri)
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
        except ValueError:
            raise BadfishException("Not able to access virtual media resource.")

        if self.vendor == "Supermicro":
            try:
                vm_path = {
                    "config": "",
                    "count": data["Members@odata.count"],
                    "members": [],
                }
                if data["Oem"].get("Supermicro"):
                    vm_path.update(
                        {"config": data["Oem"].get("Supermicro").get("VirtualMediaConfig").get("@odata.id")}
                    )
                else:
                    vm_path.update({"config": data["Oem"].get("VirtualMediaConfig").get("@odata.id")})
                if vm_path["count"] > 0:
                    for m in data["Members"]:
                        vm_path["members"].append(m.get("@odata.id"))
            except (ValueError, KeyError, TypeError):
                raise BadfishException("Not able to access virtual media config.")
        else:
            try:
                vm_path = []
                for m in data["Members"]:
                    vm_path.append(m.get("@odata.id"))
            except (ValueError, KeyError):
                raise BadfishException("Not able to access virtual media config.")
        return vm_path

    async def check_virtual_media(self):
        vm_config = await self.get_virtual_media_config()
        if self.vendor == "Supermicro":
            if vm_config.get("count") == 0:
                logger.info("No virtual media mounted.")
                return False
            else:
                vm_config = vm_config["members"]

        inserted = False
        for vm in vm_config:
            _uri = "%s%s" % (self.host_uri, vm)
            _response = await self.get_request(_uri)
            try:
                raw = await _response.text("utf-8", "ignore")
                _data = json.loads(raw.strip())
                logger.info(f"{_data.get('Id')}:")
                logger.info(f"    Name: {_data.get('Name')}")
                logger.info(f"    ImageName: {_data.get('ImageName')}")
                logger.info(f"    Inserted: {_data.get('Inserted')}")
                if str(_data.get("Inserted")).lower() == "true" and self.is_optical_media(
                    _data.get("Id"), _data.get("MediaTypes")
                ):
                    inserted = True
            except ValueError:
                raise BadfishException("There was something wrong getting values for VirtualMedia")
        return inserted

    async def mount_virtual_media(self, path):
        vm_config = await self.get_virtual_media_config()
        _headers = {"Content-Type": "application/json"}
        if self.vendor == "Supermicro":
            parsed_path = urlparse(path)
            _payload = {
                "Host": f"{parsed_path.scheme}://{parsed_path.netloc}",
                "Path": parsed_path.path,
                "Username": "",
                "Password": "",
            }
            _uri = "%s%s" % (self.host_uri, vm_config["config"])
            _response = await self.patch_request(_uri, payload=_payload, headers=_headers)

            _uri = "%s%s/Actions/IsoConfig.Mount" % (self.host_uri, vm_config["config"])
            _response = await self.post_request(_uri, payload={}, headers=_headers)
            if _response.status in [200, 202]:
                logger.info("Image mounting operation was successful.")
            else:
                raise BadfishException("There was something wrong trying to mount virtual media.")
        else:
            vcd = await self.get_virtual_media_device(vm_config)
            _uri = "%s%s/Actions/VirtualMedia.InsertMedia" % (self.host_uri, vcd)
            _payload = {"Image": path}
            _response = await self.post_request(_uri, payload=_payload, headers=_headers)
            status = _response.status
            if status == 204:
                logger.info("Image mounting operation was successful.")
            elif status == 405:
                logger.error("Virtual media mounting is not allowed on this server.")
                return False
            elif status == 500:
                logger.error("Couldn't mount virtual media, because there is virtual media mounted already.")
                return False
            else:
                raise BadfishException("There was something wrong trying to mount virtual media.")
        return True

    async def unmount_virtual_media(self):
        vm_config = await self.get_virtual_media_config()
        _headers = {"Content-Type": "application/json"}
        if self.vendor == "Supermicro":
            _uri = "%s%s/Actions/IsoConfig.UnMount" % (
                self.host_uri,
                vm_config["config"],
            )
            _response = await self.post_request(_uri, payload="{}", headers=_headers)
            if _response.status in [200, 202]:
                logger.info("Image unmount operation was successful.")
            else:
                raise BadfishException("There was something wrong trying to unmount virtual media.")
            _payload = {"Host": "", "Path": "", "Username": "", "Password": ""}
            _uri = "%s%s" % (self.host_uri, vm_config["config"])
            _response = await self.patch_request(_uri, payload=_payload, headers=_headers)
        else:
            vcd = await self.get_virtual_media_device(vm_config, prefer_inserted=True)
            _uri = "%s%s/Actions/VirtualMedia.EjectMedia" % (self.host_uri, vcd)
            _response = await self.post_request(_uri, payload={}, headers=_headers)
            status = _response.status
            if status == 204:
                logger.info("Image unmount operation was successful.")
            elif status == 405:
                logger.error("Virtual media unmounting is not allowed on this server.")
                return False
            elif status == 500:
                logger.error("Couldn't unmount virtual media, because there isn't any virtual media mounted.")
                return False
            else:
                raise BadfishException("There was something wrong trying to unmount virtual media.")
        return True

    async def boot_to_virtual_media(self):
        inserted = await self.check_virtual_media()
        if not inserted:
            logger.error("No virtual CD is inserted.")
            return False

        _uri = "%s%s" % (self.host_uri, self.system_resource)
        _headers = {"Content-Type": "application/json"}
        if self.vendor == "Supermicro":
            _payload = {"Boot": {"BootSourceOverrideEnabled": "Once"}}

            _response = await self.get_request(_uri)
            try:
                raw = await _response.text("utf-8", "ignore")
                _data = json.loads(raw.strip())
                allowable_boot_targets = _data.get("Boot").get("BootSourceOverrideTarget@Redfish.AllowableValues")
            except ValueError:
                raise BadfishException("There was something wrong trying to boot to virtual media.")
            if "UsbCd" in allowable_boot_targets:
                _payload.get("Boot").update({"BootSourceOverrideTarget": "UsbCd"})
            else:
                _payload.get("Boot").update({"BootSourceOverrideTarget": "Cd"})

            _response = await self.patch_request(_uri, headers=_headers, payload=_payload)
            if _response.status == 200:
                logger.info("Command passed to set next onetime boot device to virtual media.")
            else:
                logger.error("Command failed to set next onetime boot device to virtual media.")
                return False
        else:
            vcd_check = await self.check_device("Optical.iDRACVirtual.1-1")
            if vcd_check:
                await self.boot_to("Optical.iDRACVirtual.1-1", True)
            else:
                logger.error(
                    "Command failed to set next onetime boot to virtual media. "
                    "No virtual optical media boot device."
                )
                return False
        return True

    async def find_os_deployment_resource(self):
        """Resolve the Dell OS deployment service.

        iDRAC10 dropped the legacy /redfish/v1/Dell OEM namespace and serves
        the service under the system resource instead.
        """
        if self.os_deployment_resource:
            return self.os_deployment_resource

        system_id = self.system_resource.split("/")[-1]
        candidates = [
            "%s/Oem/Dell/DellOSDeploymentService" % self.system_resource,
            "%s/Dell/Systems/%s/DellOSDeploymentService" % (self.redfish_uri, system_id),
        ]

        for candidate in candidates:
            _response = await self.get_request("%s%s" % (self.host_uri, candidate))
            if _response.status == 200:
                self.os_deployment_resource = candidate
                return candidate

        return None

    async def check_os_deployment_support(self):
        if not await self.find_os_deployment_resource():
            logger.error("iDRAC version installed doesn't support DellOSDeploymentService needed for this feature.")
            return False
        return True

    async def check_remote_image(self):
        if not await self.check_os_deployment_support():
            return False
        _uri = "%s%s/Actions/DellOSDeploymentService.GetAttachStatus" % (self.host_uri, self.os_deployment_resource)
        _headers = {"Content-Type": "application/json"}
        _response = await self.post_request(_uri, payload={}, headers=_headers)
        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())
            status = data.get("ISOAttachStatus")
        except (ValueError, AttributeError):
            raise BadfishException("There was something wrong trying to check remote image attach status.")
        if _response.status == 200 and status == "Attached":
            logger.info("Current ISO attach status: %s" % status)
            return True
        if _response.status == 200 and status == "NotAttached":
            logger.info("Current ISO attach status: %s" % status)
            return False
        if _response.status == 200:
            logger.error("Unexpected remote image attach status: %s" % status)
        else:
            logger.error("Command failed to get attach status of the remote mounted ISO.")
        raise BadfishException("Could not determine remote image attach status.")

    async def boot_remote_image(self, nfs_path):
        if not await self.check_os_deployment_support():
            return False
        _uri = "%s%s/Actions/DellOSDeploymentService.BootToNetworkISO" % (self.host_uri, self.os_deployment_resource)
        _headers = {"Content-Type": "application/json"}
        try:
            split_path = str(nfs_path).split(":")
            last_slash_pos = split_path[1].rindex("/") + 1
            _payload = {
                "ShareType": "NFS",
                "IPAddress": split_path[0],
                "ShareName": split_path[1][:last_slash_pos],
                "ImageName": split_path[1][last_slash_pos:],
            }
            if len(_payload.get("ImageName")) == 0:
                raise ValueError
        except (ValueError, IndexError):
            logger.error("Wrong NFS path format.")
            return False
        _response = await self.post_request(_uri, payload=_payload, headers=_headers)
        if _response.status == 202:
            logger.info("Command for booting to remote ISO was successful, job was created.")
            try:
                task_path = _response.headers.get("Location")
                response = await self.get_request(f"{self.host_uri}{task_path}")
                raw = await response.text("utf-8", "ignore")
                data = json.loads(raw.strip())
                if data.get("TaskStatus") == "OK":
                    logger.info("OSDeployment task status is OK.")
                else:
                    logger.error("OSDeployment task failed and couldn't be completed.")
                    return False
            except (ValueError, AttributeError):
                raise BadfishException("There was something wrong trying to check remote image attach status.")
            return True
        else:
            logger.error("Command failed to boot to remote ISO. No job was created.")
        return False

    async def detach_remote_image(self):
        if not await self.check_os_deployment_support():
            return False
        try:
            if not await self.check_remote_image():
                logger.info("No remote image attached; nothing to detach.")
                return True
        except BadfishException:
            logger.error("Could not confirm remote image attach status; attempting detach.")
        _uri = "%s%s/Actions/DellOSDeploymentService.DetachISOImage" % (self.host_uri, self.os_deployment_resource)
        _headers = {"Content-Type": "application/json"}
        _response = await self.post_request(_uri, payload={}, headers=_headers)
        if _response.status == 200:
            logger.info("Command to detach remote ISO was successful.")
            return True
        else:
            logger.error("Command failed to detach remote mounted ISO.")
        return False

    async def get_network_adapters(self):
        _url = "%s%s" % (self.host_uri, await self.find_network_adapters_resource())
        _response = await self.get_request(_url)
        try:
            raw = await _response.text("utf-8", "ignore")
            na_data = json.loads(raw.strip())

            root_nics = []
            if na_data.get("Members"):
                for member in na_data["Members"]:
                    root_nics.append(member["@odata.id"])

            data = {}
            for nic in root_nics:
                net_ports_url = "%s%s/NetworkPorts" % (self.host_uri, nic)
                rn_response = await self.get_request(net_ports_url)
                rn_raw = await rn_response.text("utf-8", "ignore")
                rn_data = json.loads(rn_raw.strip())

                nic_ports = []
                if rn_data.get("Members"):
                    for member in rn_data["Members"]:
                        nic_ports.append(member["@odata.id"])

                net_df_url = "%s%s/NetworkDeviceFunctions" % (self.host_uri, nic)
                ndf_response = await self.get_request(net_df_url)
                ndf_raw = await ndf_response.text("utf-8", "ignore")
                ndf_data = json.loads(ndf_raw.strip())

                ndf_members = []
                if ndf_data.get("Members"):
                    for member in ndf_data["Members"]:
                        ndf_members.append(member["@odata.id"])

                for i, nic_port in enumerate(nic_ports):
                    np_url = "%s%s" % (self.host_uri, nic_port)
                    np_response = await self.get_request(np_url)
                    np_raw = await np_response.text("utf-8", "ignore")
                    np_data = json.loads(np_raw.strip())

                    interface = nic_port.split("/")[-1]

                    fields = [
                        "Id",
                        "LinkStatus",
                        "SupportedLinkCapabilities",
                    ]
                    values = {}
                    for field in fields:
                        value = np_data.get(field)
                        if value:
                            values[field] = value

                    ndf_url = "%s%s" % (self.host_uri, ndf_members[i])
                    ndf_response = await self.get_request(ndf_url)
                    ndf_raw = await ndf_response.text("utf-8", "ignore")
                    ndf_data = json.loads(ndf_raw.strip())
                    oem = ndf_data.get("Oem")
                    ethernet = ndf_data.get("Ethernet")
                    if ethernet:
                        mac_address = ethernet.get("MACAddress")
                        if mac_address:
                            values["MACAddress"] = mac_address
                    if oem:
                        dell = oem.get("Dell")
                        if dell:
                            dell_nic = dell.get("DellNIC")
                            vendor = dell_nic.get("VendorName")
                            if dell_nic.get("VendorName"):
                                values["Vendor"] = vendor

                    data.update({interface: values})

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return data

    async def get_ethernet_interfaces(self):
        _url = "%s%s/EthernetInterfaces" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_url)

        if _response.status == 404:
            logger.error("Server does not support this functionality")
            raise BadfishException

        try:
            raw = await _response.text("utf-8", "ignore")
            ei_data = json.loads(raw.strip())

            interfaces = []
            if ei_data.get("Members"):
                for member in ei_data["Members"]:
                    interfaces.append(member["@odata.id"])

            data = {}
            for interface in interfaces:
                interface_url = "%s%s" % (self.host_uri, interface)
                int_response = await self.get_request(interface_url)
                int_raw = await int_response.text("utf-8", "ignore")
                int_data = json.loads(int_raw.strip())

                int_name = int_data.get("Id")
                fields = [
                    "Name",
                    "MACAddress",
                    "Status",
                    "LinkStatus",
                    "SpeedMbps",
                ]

                values = {}
                for field in fields:
                    value = int_data.get(field)
                    if value:
                        values[field] = value

                data.update({int_name: values})

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return data

    async def list_interfaces(self):
        try:
            await self.find_network_adapters_resource()
            na_supported = True
        except ResourceNotFound:
            na_supported = False
        if na_supported:
            logger.debug("Getting Network Adapters")
            data = await self.get_network_adapters()
        else:
            ei_supported = await self.check_supported_network_interfaces("EthernetInterfaces")
            if ei_supported:
                logger.debug("Getting Ethernet interfaces")
                data = await self.get_ethernet_interfaces()
            else:
                logger.error("Server does not support this functionality")
                return False

        for interface, properties in data.items():
            logger.info(f"{interface}:")
            for key, value in properties.items():
                if key == "SupportedLinkCapabilities":
                    speed_key = "LinkSpeedMbps"
                    speed = value[0].get(speed_key)
                    if speed:
                        logger.info(f"    {speed_key}: {speed}")
                elif key == "Status":
                    health_key = "Health"
                    health = value.get(health_key)
                    if health:
                        logger.info(f"    {health_key}: {health}")
                else:
                    logger.info(f"    {key}: {value}")

        return True

    async def get_processor_summary(self):
        _url = "%s%s" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_url)

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())

            proc_data = data.get("ProcessorSummary")

            if not proc_data:
                logger.error("Server does not support this functionality")
                raise BadfishException

            fields = [
                "Count",
                "LogicalProcessorCount",
                "Model",
            ]

            values = {}
            for field in fields:
                value = proc_data.get(field)
                if value:
                    values[field] = value

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return values

    async def get_processor_details(self):

        _url = "%s%s/Processors" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_url)

        if _response.status == 404:
            logger.error("Server does not support this functionality")
            raise BadfishException

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())

            processors = []
            if data.get("Members"):
                for member in data["Members"]:
                    processors.append(member["@odata.id"])

            proc_details = {}
            for processor in processors:
                processor_url = "%s%s" % (self.host_uri, processor)
                proc_response = await self.get_request(processor_url)
                proc_raw = await proc_response.text("utf-8", "ignore")
                proc_data = json.loads(proc_raw.strip())

                proc_name = proc_data.get("Id")
                fields = [
                    "Name",
                    "InstructionSet",
                    "Manufacturer",
                    "MemoryDeviceType",
                    "MaxSpeedMHz",
                    "Model",
                    "TotalCores",
                    "TotalThreads",
                ]

                values = {}
                for field in fields:
                    value = proc_data.get(field)
                    if value:
                        values[field] = value

                proc_details.update({proc_name: values})

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return proc_details

    async def get_memory_summary(self):
        _url = "%s%s" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_url)

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())

            proc_data = data.get("MemorySummary")

            if not proc_data:
                logger.error("Server does not support this functionality")
                raise BadfishException

            fields = [
                "MemoryMirroring",
                "TotalSystemMemoryGiB",
            ]

            values = {}
            for field in fields:
                value = proc_data.get(field)
                if value:
                    values[field] = value

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return values

    async def get_memory_details(self):

        _url = "%s%s/Memory" % (self.host_uri, self.system_resource)
        _response = await self.get_request(_url)

        if _response.status == 404:
            logger.error("Server does not support this functionality")
            raise BadfishException

        try:
            raw = await _response.text("utf-8", "ignore")
            data = json.loads(raw.strip())

            memories = []
            if data.get("Members"):
                for member in data["Members"]:
                    memories.append(member["@odata.id"])

            mem_details = {}
            for memory in memories:
                memory_url = "%s%s" % (self.host_uri, memory)
                mem_response = await self.get_request(memory_url)
                mem_raw = await mem_response.text("utf-8", "ignore")
                mem_data = json.loads(mem_raw.strip())

                mem_name = mem_data.get("Name")
                fields = [
                    "CapacityMiB",
                    "Description",
                    "Manufacturer",
                    "MemoryDeviceType",
                    "OperatingSpeedMhz",
                ]

                values = {}
                for field in fields:
                    value = mem_data.get(field)
                    if value:
                        values[field] = value

                mem_details.update({mem_name: values})

        except (ValueError, AttributeError):
            logger.error("There was something wrong getting network interfaces")
            raise BadfishException

        return mem_details

    async def list_processors(self):
        data = await self.get_processor_summary()

        logger.info("Processor Summary:")
        for _key, _value in data.items():
            logger.info(f"    {_key}: {_value}")

        processor_data = await self.get_processor_details()

        for _processor, _properties in processor_data.items():
            logger.info(f"{_processor}:")
            for _key, _value in _properties.items():
                logger.info(f"    {_key}: {_value}")

        return True

    async def list_memory(self):
        data = await self.get_memory_summary()

        logger.info("Memory Summary:")
        for _key, _value in data.items():
            logger.info(f"    {_key}: {_value}")

        memory_data = await self.get_memory_details()

        for _memory, _properties in memory_data.items():
            logger.info(f"{_memory}:")
            for _key, _value in _properties.items():
                logger.info(f"    {_key}: {_value}")

        return True
