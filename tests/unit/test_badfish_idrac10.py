#!/usr/bin/env python3
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from quads.tools.external.badfish import Badfish, BadfishException

HOST_URI = "https://mgmt-host.example.com"
REDFISH_URI = "/redfish/v1"
SYSTEM_RESOURCE = "/redfish/v1/Systems/System.Embedded.1"
MANAGER_RESOURCE = "/redfish/v1/Managers/iDRAC.Embedded.1"
MANAGER_VM = "%s/VirtualMedia" % MANAGER_RESOURCE
SYSTEM_VM = "%s/VirtualMedia" % SYSTEM_RESOURCE
MEMBER_CD = "%s/CD" % MANAGER_VM
MEMBER_REMOVABLE = "%s/RemovableDisk" % MANAGER_VM
MEMBER_ONE = "%s/1" % SYSTEM_VM
MEMBER_TWO = "%s/2" % SYSTEM_VM
OEM_OSD = "%s/Oem/Dell/DellOSDeploymentService" % SYSTEM_RESOURCE
LEGACY_OSD = "%s/Dell/Systems/System.Embedded.1/DellOSDeploymentService" % REDFISH_URI
OPTICAL_MEDIA_TYPES = ["CD", "DVD", "USBStick"]

BOOT_SOURCES = "%s/BootSources" % SYSTEM_RESOURCE
OEM_BOOT_SOURCES = "%s/Oem/Dell/DellBootSources" % SYSTEM_RESOURCE
BOOT_SOURCES_SETTINGS = "%s/Settings" % OEM_BOOT_SOURCES
UEFI_BOOT_SEQ = [
    {"Index": 0, "Name": "NIC.PxeDevice.1-1", "Enabled": True, "Id": "id-1"},
    {"Index": 1, "Name": "RAID.SL.1-2", "Enabled": True, "Id": "id-2"},
    {"Index": 2, "Name": "NIC.PxeDevice.2-1", "Enabled": True, "Id": "id-3"},
]
BOOT_SOURCES_RESP = {"Attributes": {"UefiBootSeq": UEFI_BOOT_SEQ}}
JOBS = "%s/Jobs" % MANAGER_RESOURCE
OEM_JOBS = "%s/Oem/Dell/Jobs" % MANAGER_RESOURCE
DELL_JOB_SERVICE_LEGACY = "%s/Dell/Managers/iDRAC.Embedded.1/DellJobService" % REDFISH_URI
OEM_DELL_JOB_SERVICE = "%s/Oem/Dell/DellJobService" % MANAGER_RESOURCE
NA_SYSTEM = "%s/NetworkAdapters" % SYSTEM_RESOURCE
NA_CHASSIS = "%s/Chassis/System.Embedded.1/NetworkAdapters" % REDFISH_URI


def url(path):
    return "%s%s" % (HOST_URI, path)


def make_response(status=200, payload=None):
    response = MagicMock()
    response.status = status
    response.headers = {}
    response.text = AsyncMock(return_value=json.dumps(payload if payload is not None else {}))
    return response


def router(responses, default_status=404):
    """Return a side effect resolving request URIs against a response map."""

    def _resolve(uri, *args, **kwargs):
        if uri in responses:
            return responses[uri]
        return make_response(default_status, {"error": {"code": "Base.1.18.GeneralError"}})

    return _resolve


def media_collection(*members):
    return {"Members": [{"@odata.id": member} for member in members]}


@pytest.fixture
def badfish_instance():
    with patch("quads.tools.external.badfish.logger"):
        badfish = Badfish("mgmt-host.example.com", "r1", "u1", "b1", "user", "pass", loop=MagicMock())
    badfish.system_resource = SYSTEM_RESOURCE
    badfish.manager_resource = MANAGER_RESOURCE
    badfish.vendor = "Dell"
    return badfish


class TestIsOpticalMedia:
    def test_matches_by_id(self):
        assert Badfish.is_optical_media("CD") is True

    def test_ignores_removable_disk(self):
        assert Badfish.is_optical_media("RemovableDisk") is False

    def test_matches_by_media_types(self):
        assert Badfish.is_optical_media("1", OPTICAL_MEDIA_TYPES) is True

    def test_ignores_usb_only_media_types(self):
        assert Badfish.is_optical_media("2", ["USBStick"]) is False

    def test_ignores_numeric_id_without_media_types(self):
        assert Badfish.is_optical_media("1") is False


class TestFindVirtualMediaResource:
    @pytest.mark.asyncio
    async def test_manager_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(MANAGER_VM): make_response()}))

        assert await badfish_instance.find_virtual_media_resource() == MANAGER_VM

    @pytest.mark.asyncio
    async def test_falls_back_to_system_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(SYSTEM_VM): make_response()}))

        assert await badfish_instance.find_virtual_media_resource() == SYSTEM_VM

    @pytest.mark.asyncio
    async def test_supermicro_resource(self, badfish_instance):
        badfish_instance.vendor = "Supermicro"
        vm1 = "%s/VM1" % MANAGER_RESOURCE
        badfish_instance.get_request = AsyncMock(side_effect=router({url(vm1): make_response()}))

        assert await badfish_instance.find_virtual_media_resource() == vm1

    @pytest.mark.asyncio
    async def test_cached_resource(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.find_virtual_media_resource() == SYSTEM_VM
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_resource_found(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_virtual_media_resource()


class TestGetVirtualMediaDevice:
    @pytest.mark.asyncio
    async def test_device_by_name(self, badfish_instance):
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.get_virtual_media_device([MEMBER_REMOVABLE, MEMBER_CD]) == MEMBER_CD
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_device_by_media_types(self, badfish_instance):
        member_data = make_response(payload={"Id": "1", "MediaTypes": OPTICAL_MEDIA_TYPES})
        badfish_instance.get_request = AsyncMock(side_effect=router({url(MEMBER_ONE): member_data}))

        assert await badfish_instance.get_virtual_media_device([MEMBER_ONE, MEMBER_TWO]) == MEMBER_ONE

    @pytest.mark.asyncio
    async def test_no_optical_device(self, badfish_instance):
        member_data = make_response(payload={"Id": "1", "MediaTypes": ["USBStick"]})
        badfish_instance.get_request = AsyncMock(side_effect=router({url(MEMBER_ONE): member_data}))

        with pytest.raises(BadfishException):
            await badfish_instance.get_virtual_media_device([MEMBER_ONE])


class TestVirtualMediaActions:
    @pytest.mark.asyncio
    async def test_check_virtual_media_numeric_ids(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_ONE, MEMBER_TWO)),
            url(MEMBER_ONE): make_response(payload={"Id": "1", "Inserted": True, "MediaTypes": OPTICAL_MEDIA_TYPES}),
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": False, "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))

        assert await badfish_instance.check_virtual_media() is True

    @pytest.mark.asyncio
    async def test_unmount_virtual_media_numeric_ids(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_ONE, MEMBER_TWO)),
            url(MEMBER_ONE): make_response(payload={"Id": "1", "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=204))

        assert await badfish_instance.unmount_virtual_media() is True
        assert badfish_instance.post_request.call_args[0][0] == url("%s/Actions/VirtualMedia.EjectMedia" % MEMBER_ONE)

    @pytest.mark.asyncio
    async def test_unmount_prefers_inserted_member(self, badfish_instance):
        """iDRAC10 serves two optical instances; eject the one holding media."""
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_TWO, MEMBER_ONE)),
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": False, "MediaTypes": OPTICAL_MEDIA_TYPES}),
            url(MEMBER_ONE): make_response(
                payload={"Id": "1", "Inserted": True, "ImageName": "boot.iso", "MediaTypes": OPTICAL_MEDIA_TYPES}
            ),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=204))

        assert await badfish_instance.unmount_virtual_media() is True
        assert badfish_instance.post_request.call_args[0][0] == url("%s/Actions/VirtualMedia.EjectMedia" % MEMBER_ONE)

    @pytest.mark.asyncio
    async def test_unmount_falls_back_to_first_optical_when_none_inserted(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_TWO, MEMBER_ONE)),
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": False, "MediaTypes": OPTICAL_MEDIA_TYPES}),
            url(MEMBER_ONE): make_response(payload={"Id": "1", "Inserted": False, "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=500))

        assert await badfish_instance.unmount_virtual_media() is False
        assert badfish_instance.post_request.call_args[0][0] == url("%s/Actions/VirtualMedia.EjectMedia" % MEMBER_TWO)

    @pytest.mark.asyncio
    async def test_unmount_raises_without_optical_device(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_ONE, MEMBER_TWO)),
            url(MEMBER_ONE): make_response(payload={"Id": "1", "MediaTypes": ["USBStick"]}),
            url(MEMBER_TWO): make_response(payload={"Id": "2", "MediaTypes": ["USBStick"]}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        badfish_instance.post_request = AsyncMock()

        with pytest.raises(BadfishException, match="No virtual optical media device found."):
            await badfish_instance.unmount_virtual_media()
        badfish_instance.post_request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_mount_virtual_media_numeric_ids(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_ONE, MEMBER_TWO)),
            url(MEMBER_ONE): make_response(payload={"Id": "1", "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=204))

        assert await badfish_instance.mount_virtual_media("http://example.com/boot.iso") is True
        assert badfish_instance.post_request.call_args[0][0] == url("%s/Actions/VirtualMedia.InsertMedia" % MEMBER_ONE)

    @pytest.mark.asyncio
    async def test_unmount_warns_on_unparseable_member(self, badfish_instance):
        badfish_instance.virtual_media_resource = SYSTEM_VM
        broken = make_response()
        broken.text = AsyncMock(return_value="<html>err</html>")
        responses = {
            url(SYSTEM_VM): make_response(payload=media_collection(MEMBER_ONE, MEMBER_TWO)),
            url(MEMBER_ONE): broken,
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": True, "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))

        with patch("quads.tools.external.badfish.logger") as logger:
            assert (
                await badfish_instance.get_virtual_media_device([MEMBER_ONE, MEMBER_TWO], prefer_inserted=True)
                == MEMBER_TWO
            )
        logger.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_unmount_warns_on_member_query_error(self, badfish_instance):
        responses = {
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": True, "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }

        def _resolve(uri):
            if uri == url(MEMBER_ONE):
                raise BadfishException("boom")
            return responses[uri]

        badfish_instance.get_request = AsyncMock(side_effect=_resolve)

        with patch("quads.tools.external.badfish.logger") as logger:
            assert (
                await badfish_instance.get_virtual_media_device([MEMBER_ONE, MEMBER_TWO], prefer_inserted=True)
                == MEMBER_TWO
            )
        logger.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_unmount_falls_back_to_named_optical_on_query_error(self, badfish_instance):
        """A failed GET on a single named optical member still ejects it."""

        def _resolve(uri):
            raise BadfishException("boom")

        badfish_instance.get_request = AsyncMock(side_effect=_resolve)

        with patch("quads.tools.external.badfish.logger") as logger:
            assert await badfish_instance.get_virtual_media_device([MEMBER_CD], prefer_inserted=True) == MEMBER_CD
        logger.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_unmount_skips_non_dict_member_body(self, badfish_instance):
        broken = make_response()
        broken.text = AsyncMock(return_value="null")
        responses = {
            url(MEMBER_ONE): broken,
            url(MEMBER_TWO): make_response(payload={"Id": "2", "Inserted": True, "MediaTypes": OPTICAL_MEDIA_TYPES}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))

        with patch("quads.tools.external.badfish.logger") as logger:
            assert (
                await badfish_instance.get_virtual_media_device([MEMBER_ONE, MEMBER_TWO], prefer_inserted=True)
                == MEMBER_TWO
            )
        logger.warning.assert_called_once()


class TestOsDeploymentResource:
    @pytest.mark.asyncio
    async def test_oem_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_OSD): make_response()}))

        assert await badfish_instance.find_os_deployment_resource() == OEM_OSD

    @pytest.mark.asyncio
    async def test_falls_back_to_legacy_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(LEGACY_OSD): make_response()}))

        assert await badfish_instance.find_os_deployment_resource() == LEGACY_OSD

    @pytest.mark.asyncio
    async def test_resources_follow_discovered_system_id(self, badfish_instance):
        badfish_instance.system_resource = "/redfish/v1/Systems/System.Embedded.2"
        legacy = "%s/Dell/Systems/System.Embedded.2/DellOSDeploymentService" % REDFISH_URI
        badfish_instance.get_request = AsyncMock(side_effect=router({url(legacy): make_response()}))

        assert await badfish_instance.find_os_deployment_resource() == legacy

    @pytest.mark.asyncio
    async def test_cached_resource(self, badfish_instance):
        badfish_instance.os_deployment_resource = OEM_OSD
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.find_os_deployment_resource() == OEM_OSD
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_unsupported_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        assert await badfish_instance.find_os_deployment_resource() is None
        assert await badfish_instance.check_os_deployment_support() is False

    @pytest.mark.asyncio
    async def test_detach_remote_image_uses_resolved_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_OSD): make_response()}))
        badfish_instance.post_request = AsyncMock(
            side_effect=[
                make_response(payload={"ISOAttachStatus": "Attached"}),
                make_response(),
            ]
        )

        assert await badfish_instance.detach_remote_image() is True
        expected = url("%s/Actions/DellOSDeploymentService.DetachISOImage" % OEM_OSD)
        assert badfish_instance.post_request.call_args[0][0] == expected

    @pytest.mark.asyncio
    async def test_detach_remote_image_skips_when_not_attached(self, badfish_instance):
        """The false detach failure: nothing attached means nothing to do."""
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_OSD): make_response()}))
        badfish_instance.post_request = AsyncMock(
            return_value=make_response(payload={"ISOAttachStatus": "NotAttached"})
        )

        assert await badfish_instance.detach_remote_image() is True
        badfish_instance.post_request.assert_awaited_once()
        expected = url("%s/Actions/DellOSDeploymentService.GetAttachStatus" % OEM_OSD)
        assert badfish_instance.post_request.call_args[0][0] == expected

    @pytest.mark.asyncio
    async def test_check_remote_image_uses_resolved_resource(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_OSD): make_response()}))
        badfish_instance.post_request = AsyncMock(return_value=make_response(payload={"ISOAttachStatus": "Attached"}))

        assert await badfish_instance.check_remote_image() is True
        expected = url("%s/Actions/DellOSDeploymentService.GetAttachStatus" % OEM_OSD)
        assert badfish_instance.post_request.call_args[0][0] == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status,payload",
        [(500, {}), (200, {"ISOAttachStatus": "Attaching"}), (200, {}), (200, [])],
    )
    async def test_detach_remote_image_attempts_detach_on_ambiguous_status(self, badfish_instance, status, payload):
        """An inconclusive GetAttachStatus must attempt the detach, not skip it."""
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_OSD): make_response()}))
        badfish_instance.post_request = AsyncMock(
            side_effect=[
                make_response(status=status, payload=payload),
                make_response(status=500),
            ]
        )

        assert await badfish_instance.detach_remote_image() is False
        assert badfish_instance.post_request.call_count == 2
        status_uri = url("%s/Actions/DellOSDeploymentService.GetAttachStatus" % OEM_OSD)
        detach_uri = url("%s/Actions/DellOSDeploymentService.DetachISOImage" % OEM_OSD)
        assert badfish_instance.post_request.call_args_list[0][0][0] == status_uri
        assert badfish_instance.post_request.call_args_list[1][0][0] == detach_uri

    @pytest.mark.asyncio
    async def test_boot_remote_image_uses_resolved_resource(self, badfish_instance):
        task = "%s/TaskService/Tasks/JID_123" % REDFISH_URI
        responses = {
            url(OEM_OSD): make_response(),
            url(task): make_response(payload={"TaskStatus": "OK"}),
        }
        badfish_instance.get_request = AsyncMock(side_effect=router(responses))
        boot_response = make_response(status=202)
        boot_response.headers = {"Location": task}
        badfish_instance.post_request = AsyncMock(return_value=boot_response)

        assert await badfish_instance.boot_remote_image("server:/path/to.iso") is True
        expected = url("%s/Actions/DellOSDeploymentService.BootToNetworkISO" % OEM_OSD)
        assert badfish_instance.post_request.call_args[0][0] == expected


class TestCreateJob:
    @pytest.mark.asyncio
    async def test_already_committed_400_is_success(self, badfish_instance):
        with patch("quads.tools.external.badfish.logger") as mock_logger:
            badfish_instance.post_request = AsyncMock(
                return_value=make_response(
                    400,
                    {
                        "error": {
                            "@Message.ExtendedInfo": [
                                {
                                    "Message": "Pending configuration values are already committed, "
                                    "unable to perform another set operation."
                                }
                            ]
                        }
                    },
                )
            )

            await badfish_instance.create_job(url("%s/Oem/Dell/Jobs" % MANAGER_RESOURCE), {}, {})

            mock_logger.info.assert_any_call("BIOS config job already scheduled by settings patch; continuing.")

    @pytest.mark.asyncio
    async def test_other_400_still_errors(self, badfish_instance):
        with (
            patch("quads.tools.external.badfish.logger") as mock_logger,
            patch.object(Badfish, "error_handler", new=AsyncMock()) as mock_handler,
        ):
            badfish_instance.post_request = AsyncMock(
                return_value=make_response(400, {"error": {"code": "Base.1.18.GeneralError"}})
            )

            await badfish_instance.create_job(url("%s/Oem/Dell/Jobs" % MANAGER_RESOURCE), {}, {})

            mock_logger.error.assert_called_once()
            mock_handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_success_status(self, badfish_instance):
        with patch("quads.tools.external.badfish.logger") as mock_logger:
            badfish_instance.post_request = AsyncMock(return_value=make_response())

            await badfish_instance.create_job(url("%s/Oem/Dell/Jobs" % MANAGER_RESOURCE), {}, {})

            mock_logger.info.assert_any_call("POST command passed to create target config job.")


class TestFindBootSourcesResource:
    @pytest.mark.asyncio
    async def test_idrac9_boot_sources(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(BOOT_SOURCES): make_response()}))

        assert await badfish_instance.find_boot_sources_resource() == BOOT_SOURCES

    @pytest.mark.asyncio
    async def test_idrac10_falls_back_to_oem(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_BOOT_SOURCES): make_response()}))

        assert await badfish_instance.find_boot_sources_resource() == OEM_BOOT_SOURCES

    @pytest.mark.asyncio
    async def test_cached_resource(self, badfish_instance):
        badfish_instance.boot_sources_resource = OEM_BOOT_SOURCES
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.find_boot_sources_resource() == OEM_BOOT_SOURCES
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_resource_found(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_boot_sources_resource()


class TestGetBootDevicesIdrac10:
    @pytest.mark.asyncio
    async def test_reads_uefi_boot_seq_from_oem_resource(self, badfish_instance):
        badfish_instance.get_boot_seq = AsyncMock(return_value="UefiBootSeq")
        badfish_instance.get_request = AsyncMock(
            side_effect=router({url(OEM_BOOT_SOURCES): make_response(payload=BOOT_SOURCES_RESP)})
        )

        await badfish_instance.get_boot_devices()

        assert badfish_instance.boot_devices == UEFI_BOOT_SEQ
        assert badfish_instance.boot_sources_resource == OEM_BOOT_SOURCES

    @pytest.mark.asyncio
    async def test_raises_when_no_boot_sources_supported(self, badfish_instance):
        badfish_instance.get_boot_seq = AsyncMock(return_value="UefiBootSeq")
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.get_boot_devices()


class TestPatchBootSeqIdrac10:
    @pytest.mark.asyncio
    async def test_patches_oem_settings_resource(self, badfish_instance):
        badfish_instance.get_boot_seq = AsyncMock(return_value="UefiBootSeq")
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_BOOT_SOURCES): make_response()}))
        badfish_instance.boot_devices = UEFI_BOOT_SEQ
        badfish_instance.patch_request = AsyncMock(return_value=make_response(status=200))

        await badfish_instance.patch_boot_seq()

        expected = url(BOOT_SOURCES_SETTINGS)
        assert badfish_instance.patch_request.call_args[0][0] == expected
        assert badfish_instance.patch_request.call_args[0][1] == {"Attributes": {"UefiBootSeq": UEFI_BOOT_SEQ}}
        assert badfish_instance.boot_sources_resource == OEM_BOOT_SOURCES
        assert badfish_instance.patch_request.await_count == 1

    @pytest.mark.asyncio
    async def test_accepts_204_no_content_as_success(self, badfish_instance):
        badfish_instance.get_boot_seq = AsyncMock(return_value="UefiBootSeq")
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_BOOT_SOURCES): make_response()}))
        badfish_instance.boot_devices = UEFI_BOOT_SEQ
        badfish_instance.patch_request = AsyncMock(return_value=make_response(status=204))

        await badfish_instance.patch_boot_seq()

        assert badfish_instance.patch_request.await_count == 1

    @pytest.mark.asyncio
    async def test_accepts_202_accepted_as_success(self, badfish_instance):
        badfish_instance.get_boot_seq = AsyncMock(return_value="UefiBootSeq")
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_BOOT_SOURCES): make_response()}))
        badfish_instance.boot_devices = UEFI_BOOT_SEQ
        badfish_instance.patch_request = AsyncMock(return_value=make_response(status=202))
        badfish_instance.error_handler = AsyncMock()

        await badfish_instance.patch_boot_seq()

        assert badfish_instance.patch_request.await_count == 1
        badfish_instance.error_handler.assert_not_called()


class TestFindJobsResource:
    @pytest.mark.asyncio
    async def test_idrac9_jobs(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(JOBS): make_response()}))

        assert await badfish_instance.find_jobs_resource() == JOBS

    @pytest.mark.asyncio
    async def test_idrac10_falls_back_to_oem(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_JOBS): make_response()}))

        assert await badfish_instance.find_jobs_resource() == OEM_JOBS

    @pytest.mark.asyncio
    async def test_cached_resource(self, badfish_instance):
        badfish_instance.jobs_resource = OEM_JOBS
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.find_jobs_resource() == OEM_JOBS
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_resource_found(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_jobs_resource()


class TestFindDellJobServiceResource:
    @pytest.mark.asyncio
    async def test_idrac9_legacy(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(DELL_JOB_SERVICE_LEGACY): make_response()}))

        assert await badfish_instance.find_dell_job_service_resource() == DELL_JOB_SERVICE_LEGACY

    @pytest.mark.asyncio
    async def test_idrac10_oem(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_DELL_JOB_SERVICE): make_response()}))

        assert await badfish_instance.find_dell_job_service_resource() == OEM_DELL_JOB_SERVICE

    @pytest.mark.asyncio
    async def test_no_resource_found(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_dell_job_service_resource()


class TestFindNetworkAdaptersResource:
    @pytest.mark.asyncio
    async def test_idrac9_system(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(NA_SYSTEM): make_response()}))

        assert await badfish_instance.find_network_adapters_resource() == NA_SYSTEM

    @pytest.mark.asyncio
    async def test_idrac10_chassis(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(NA_CHASSIS): make_response()}))

        assert await badfish_instance.find_network_adapters_resource() == NA_CHASSIS

    @pytest.mark.asyncio
    async def test_cached_resource(self, badfish_instance):
        badfish_instance.network_adapters_resource = NA_CHASSIS
        badfish_instance.get_request = AsyncMock()

        assert await badfish_instance.find_network_adapters_resource() == NA_CHASSIS
        badfish_instance.get_request.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_resource_found(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_network_adapters_resource()

    @pytest.mark.asyncio
    async def test_raises_on_auth_error(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(NA_SYSTEM): make_response(status=403)}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_network_adapters_resource()
        badfish_instance.get_request.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_raises_on_server_error(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(NA_SYSTEM): make_response(status=500)}))

        with pytest.raises(BadfishException):
            await badfish_instance.find_network_adapters_resource()
        badfish_instance.get_request.assert_awaited_once()


class TestListInterfaces:
    @pytest.mark.asyncio
    async def test_degrades_to_ethernet_interfaces_when_na_not_supported(self, badfish_instance):
        ei = "%s/EthernetInterfaces" % SYSTEM_RESOURCE
        ei_member = "%s/1" % ei
        badfish_instance.get_request = AsyncMock(
            side_effect=router(
                {
                    url(ei): make_response(status=200, payload={"Members": [{"@odata.id": ei_member}]}),
                    url(ei_member): make_response(
                        status=200,
                        payload={
                            "Id": "1",
                            "Name": "eth0",
                            "MACAddress": "aa:bb:cc:dd:ee:ff",
                            "Status": {"State": "Enabled"},
                            "LinkStatus": "LinkUp",
                            "SpeedMbps": 1000,
                        },
                    ),
                }
            )
        )

        assert await badfish_instance.list_interfaces() is True

    @pytest.mark.asyncio
    async def test_propagates_transport_error(self, badfish_instance):
        # A connection failure/timeout on the NetworkAdapters probe raises
        # BadfishException from get_request; it is not a "resource not present"
        # condition, so list_interfaces must propagate it instead of degrading
        # to the Ethernet fallback. Ethernet probes answer 200 so parent
        # behavior (degrade, returns True) is distinguishable from propagation.
        ei = "%s/EthernetInterfaces" % SYSTEM_RESOURCE
        ei_member = "%s/1" % ei

        def probe(uri, *args, **kwargs):
            if uri in (url(NA_SYSTEM), url(NA_CHASSIS)):
                raise BadfishException("Failed to communicate with server.")
            if uri == url(ei):
                return make_response(status=200, payload={"Members": [{"@odata.id": ei_member}]})
            return make_response(
                status=200,
                payload={
                    "Id": "1",
                    "Name": "eth0",
                    "MACAddress": "aa:bb:cc:dd:ee:ff",
                    "Status": {"State": "Enabled"},
                    "LinkStatus": "LinkUp",
                    "SpeedMbps": 1000,
                },
            )

        badfish_instance.get_request = AsyncMock(side_effect=probe)

        with pytest.raises(BadfishException, match="Failed to communicate with server."):
            await badfish_instance.list_interfaces()

    @pytest.mark.asyncio
    async def test_propagates_auth_error(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(NA_SYSTEM): make_response(status=403)}))

        with pytest.raises(BadfishException, match="Authorization error probing"):
            await badfish_instance.list_interfaces()


class TestCheckSupportedIdracVersion:
    @pytest.mark.asyncio
    async def test_returns_false_when_dell_job_service_unsupported(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        assert await badfish_instance.check_supported_idrac_version() is False

    @pytest.mark.asyncio
    async def test_returns_true_when_service_supported(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(DELL_JOB_SERVICE_LEGACY): make_response()}))

        assert await badfish_instance.check_supported_idrac_version() is True


class TestDeleteJobQueueDell:
    @pytest.mark.asyncio
    async def test_legacy_candidate_uses_single_slash_action_url(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(DELL_JOB_SERVICE_LEGACY): make_response()}))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=200))

        await badfish_instance.delete_job_queue_dell()

        action_url = badfish_instance.post_request.call_args[0][0]
        assert action_url == "%s/Actions/DellJobService.DeleteJobQueue" % url(DELL_JOB_SERVICE_LEGACY)
        assert "//Actions" not in action_url

    @pytest.mark.asyncio
    async def test_oem_candidate_uses_single_slash_action_url(self, badfish_instance):
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_DELL_JOB_SERVICE): make_response()}))
        badfish_instance.post_request = AsyncMock(return_value=make_response(status=200))

        await badfish_instance.delete_job_queue_dell()

        action_url = badfish_instance.post_request.call_args[0][0]
        assert action_url == "%s/Actions/DellJobService.DeleteJobQueue" % url(OEM_DELL_JOB_SERVICE)
        assert "//Actions" not in action_url


class TestBootSeqFallback:
    @pytest.mark.asyncio
    async def test_falls_back_to_uefi_boot_seq_when_bootseq_empty(self, badfish_instance):
        # Simulate the BootMode read failing (badfish assumed Bios), so the
        # fallback may switch to the populated UefiBootSeq.
        badfish_instance.boot_mode_readable = False
        badfish_instance.get_boot_seq = AsyncMock(return_value="BootSeq")
        badfish_instance.get_request = AsyncMock(
            side_effect=router(
                {
                    url(OEM_BOOT_SOURCES): make_response(
                        payload={"Attributes": {"BootSeq": [], "UefiBootSeq": UEFI_BOOT_SEQ}}
                    )
                }
            )
        )

        await badfish_instance.get_boot_devices()

        assert badfish_instance.boot_seq_attr == "UefiBootSeq"
        assert badfish_instance.boot_devices == UEFI_BOOT_SEQ

    @pytest.mark.asyncio
    async def test_does_not_fall_back_to_uefi_when_boot_mode_readable(self, badfish_instance):
        # A genuine Bios host (BootMode read successfully) with an empty BootSeq
        # must not be retargeted to UefiBootSeq (which does not govern legacy
        # boot order); it should error instead.
        badfish_instance.boot_mode_readable = True
        badfish_instance.get_boot_seq = AsyncMock(return_value="BootSeq")
        badfish_instance.get_request = AsyncMock(
            side_effect=router(
                {
                    url(OEM_BOOT_SOURCES): make_response(
                        payload={"Attributes": {"BootSeq": [], "UefiBootSeq": UEFI_BOOT_SEQ}}
                    )
                }
            )
        )

        with pytest.raises(BadfishException):
            await badfish_instance.get_boot_devices()

    @pytest.mark.asyncio
    async def test_patch_boot_seq_uses_resolved_boot_seq_attr(self, badfish_instance):
        badfish_instance.boot_seq_attr = "UefiBootSeq"
        badfish_instance.get_request = AsyncMock(side_effect=router({url(OEM_BOOT_SOURCES): make_response()}))
        badfish_instance.get_boot_seq = AsyncMock(return_value="BootSeq")
        badfish_instance.boot_devices = UEFI_BOOT_SEQ
        badfish_instance.patch_request = AsyncMock(return_value=make_response(status=200))

        await badfish_instance.patch_boot_seq()

        assert badfish_instance.patch_request.call_args[0][1] == {"Attributes": {"UefiBootSeq": UEFI_BOOT_SEQ}}
        badfish_instance.get_boot_seq.assert_not_awaited()


class TestCreateJobAccepts201:
    @pytest.mark.asyncio
    async def test_accepts_201_created(self, badfish_instance):
        with patch("quads.tools.external.badfish.logger") as mock_logger:
            badfish_instance.post_request = AsyncMock(return_value=make_response(status=201))

            await badfish_instance.create_job(url("%s/Oem/Dell/Jobs" % MANAGER_RESOURCE), {}, {})

            mock_logger.info.assert_any_call("POST command passed to create target config job.")


class TestGetJobQueueWhenJobsUnsupported:
    @pytest.mark.asyncio
    async def test_returns_empty_when_jobs_not_supported(self, badfish_instance):
        # A host without an accessible Jobs collection should degrade to an
        # empty queue (parent semantics) rather than raising.
        badfish_instance.get_request = AsyncMock(side_effect=router({}))

        assert await badfish_instance.get_job_queue() == []


class TestSetBiosAttribute:
    """set_bios_attribute must not reboot: patch uses ApplyTime OnReset and
    callers reboot explicitly, so an internal reboot was a double power cycle."""

    REGISTRY = {
        "RegistryEntries": {
            "Attributes": [{"AttributeName": "BootMode", "Value": [{"ValueName": "Uefi"}, {"ValueName": "Bios"}]}]
        }
    }

    @pytest.mark.asyncio
    async def test_patches_mismatched_attribute_without_reboot(self, badfish_instance):
        badfish_instance.get_bios_attributes_registry = AsyncMock(return_value=self.REGISTRY)
        badfish_instance.get_bios_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "Bios"}})
        badfish_instance.patch_bios = AsyncMock()
        badfish_instance.reboot_server = AsyncMock()

        await badfish_instance.set_bios_attribute({"BootMode": "Uefi"})

        badfish_instance.patch_bios.assert_awaited_once_with({"Attributes": {"BootMode": "Uefi"}}, insist=False)
        badfish_instance.reboot_server.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_skips_patch_when_already_matching(self, badfish_instance):
        badfish_instance.get_bios_attributes_registry = AsyncMock(return_value=self.REGISTRY)
        badfish_instance.get_bios_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "Uefi"}})
        badfish_instance.patch_bios = AsyncMock()
        badfish_instance.reboot_server = AsyncMock()

        await badfish_instance.set_bios_attribute({"BootMode": "Uefi"})

        badfish_instance.patch_bios.assert_not_awaited()
        badfish_instance.reboot_server.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_reads_pending_bios_attribute(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_request = AsyncMock(return_value=make_response(200, {"Attributes": {"BootMode": "Bios"}}))

        assert await badfish_instance.get_pending_bios_attribute("BootMode") == "Bios"
        badfish_instance.get_request.assert_awaited_once_with(HOST_URI + badfish_instance.bios_uri)

    @pytest.mark.asyncio
    async def test_pending_settings_read_failure_raises(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_request = AsyncMock(return_value=make_response(500, {"error": {"code": "Base.1.0"}}))

        with pytest.raises(BadfishException):
            await badfish_instance.get_pending_bios_attribute("BootMode")

    @pytest.mark.asyncio
    async def test_matching_pending_configuration_is_not_a_failure(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.retries = 1
        badfish_instance.get_bios_settings_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "Bios"}})
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=True)
        badfish_instance.patch_request = AsyncMock(
            return_value=make_response(
                400,
                {
                    "error": {
                        "message": "Pending configuration values are already committed, unable to perform another set operation."
                    }
                },
            )
        )

        await badfish_instance.patch_bios({"Attributes": {"BootMode": "Bios"}}, insist=False)

        badfish_instance.patch_request.assert_awaited_once()
        badfish_instance.get_bios_settings_attributes.assert_awaited_once()
        badfish_instance.has_pending_bios_job.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_matching_pending_without_job_raises(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.retries = 1
        badfish_instance.get_bios_settings_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "Bios"}})
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=False)
        badfish_instance.error_handler = AsyncMock(side_effect=BadfishException("no BIOS config job"))
        badfish_instance.patch_request = AsyncMock(
            return_value=make_response(
                400,
                {
                    "error": {
                        "message": "Pending configuration values are already committed, unable to perform another set operation."
                    }
                },
            )
        )

        with pytest.raises(BadfishException):
            await badfish_instance.patch_bios({"Attributes": {"BootMode": "Bios"}}, insist=False)

        badfish_instance.error_handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_filters_job_state(self, badfish_instance):
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1", "JID_2"])
        badfish_instance.get_request = AsyncMock(
            side_effect=[
                make_response(200, {"JobState": "Completed", "JobType": "BIOSConfiguration"}),
                make_response(200, {"JobState": "Scheduled", "JobType": "BIOSConfiguration"}),
            ]
        )

        assert await badfish_instance.has_pending_bios_job() is True
        assert all(call.kwargs.get("_continue") is True for call in badfish_instance.get_request.await_args_list)

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_ignores_non_bios_jobs(self, badfish_instance):
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1"])
        badfish_instance.get_request = AsyncMock(
            return_value=make_response(200, {"JobState": "Scheduled", "JobType": "FirmwareUpdate"})
        )

        assert await badfish_instance.has_pending_bios_job() is False

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_keeps_scanning_after_unreadable_job(self, badfish_instance):
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1", "JID_2"])
        badfish_instance.get_request = AsyncMock(
            side_effect=[
                None,
                make_response(200, {"JobState": "Scheduled", "JobType": "BIOSConfiguration"}),
            ]
        )

        with patch("quads.tools.external.badfish.logger"):
            assert await badfish_instance.has_pending_bios_job() is True

        assert badfish_instance.get_request.await_count == 2

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_warns_on_unreadable_job(self, badfish_instance):
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1"])
        badfish_instance.get_request = AsyncMock(return_value=None)

        with patch("quads.tools.external.badfish.logger") as mock_logger:
            assert await badfish_instance.has_pending_bios_job() is False

        mock_logger.warning.assert_called_once()
        assert "JID_1" in mock_logger.warning.call_args.args[0]
        assert "unreachable" in mock_logger.warning.call_args.args[0]

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_warns_on_job_http_error(self, badfish_instance):
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1"])
        badfish_instance.get_request = AsyncMock(return_value=make_response(500, {"error": {"code": "Base.1.0"}}))

        with patch("quads.tools.external.badfish.logger") as mock_logger:
            assert await badfish_instance.has_pending_bios_job() is False

        mock_logger.warning.assert_called_once()
        assert "500" in mock_logger.warning.call_args.args[0]

    @pytest.mark.asyncio
    async def test_has_pending_bios_job_warns_on_unparseable_job(self, badfish_instance):
        unparseable = MagicMock()
        unparseable.status = 200
        unparseable.text = AsyncMock(return_value="<html>not json</html>")
        badfish_instance.find_jobs_resource = AsyncMock(return_value="/redfish/v1/Managers/iDRAC.Embedded.1/Jobs")
        badfish_instance.get_job_queue = AsyncMock(return_value=["JID_1"])
        badfish_instance.get_request = AsyncMock(return_value=unparseable)

        with patch("quads.tools.external.badfish.logger") as mock_logger:
            assert await badfish_instance.has_pending_bios_job() is False

        mock_logger.warning.assert_called_once()
        assert "parse" in mock_logger.warning.call_args.args[0]
        assert "JID_1" in mock_logger.warning.call_args.args[0]

    @pytest.mark.asyncio
    async def test_clear_pending_bios_posts_dell_action(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.post_request = AsyncMock(return_value=make_response(204))

        await badfish_instance.clear_pending_bios()

        badfish_instance.post_request.assert_awaited_once_with(
            HOST_URI + badfish_instance.bios_uri + "/Actions/Oem/DellManager.ClearPending",
            {},
            {"content-type": "application/json"},
        )

    @pytest.mark.asyncio
    async def test_clear_pending_bios_retries_sys011(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.post_request = AsyncMock(
            side_effect=[
                make_response(400, {"error": {"message": "SYS011: pending configuration in progress."}}),
                make_response(204),
            ]
        )
        badfish_instance.error_handler = AsyncMock()
        badfish_instance.clear_pending_retry_delay = 0

        with patch("quads.tools.external.badfish.asyncio.sleep", side_effect=AsyncMock()) as mock_sleep:
            await badfish_instance.clear_pending_bios()

            assert badfish_instance.post_request.await_count == 2
            mock_sleep.assert_awaited_once_with(0)
            badfish_instance.error_handler.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_clear_pending_bios_rac1035_is_success(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.post_request = AsyncMock(
            return_value=make_response(
                400,
                {
                    "error": {
                        "@Message.ExtendedInfo": [
                            {
                                "Message": "There are no pending values to be cleared.",
                                "MessageId": "IDRAC.8.2.RAC1035",
                            }
                        ]
                    }
                },
            )
        )
        badfish_instance.error_handler = AsyncMock()

        await badfish_instance.clear_pending_bios()

        badfish_instance.error_handler.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_conflicting_pending_configuration_raises(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.retries = 1
        badfish_instance.get_bios_settings_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "Uefi"}})
        badfish_instance.error_handler = AsyncMock(side_effect=BadfishException("pending mismatch"))
        badfish_instance.patch_request = AsyncMock(
            return_value=make_response(
                400,
                {
                    "error": {
                        "message": "Pending configuration values are already committed, unable to perform another set operation."
                    }
                },
            )
        )

        with pytest.raises(BadfishException):
            await badfish_instance.patch_bios({"Attributes": {"BootMode": "Bios"}}, insist=False)

        badfish_instance.error_handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_pending_match_is_case_insensitive(self, badfish_instance):
        badfish_instance.root_uri = HOST_URI
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.retries = 1
        badfish_instance.get_bios_settings_attributes = AsyncMock(return_value={"Attributes": {"BootMode": "BIOS"}})
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=True)
        badfish_instance.error_handler = AsyncMock(side_effect=BadfishException("unexpected"))
        badfish_instance.patch_request = AsyncMock(
            return_value=make_response(
                400,
                {"error": {"message": "Pending Configuration Values Are ALREADY COMMITTED."}},
            )
        )

        await badfish_instance.patch_bios({"Attributes": {"BootMode": "Bios"}}, insist=False)

        badfish_instance.error_handler.assert_not_awaited()


class TestChangeBoot:
    @pytest.mark.asyncio
    async def test_already_matching_boot_order_is_success(self, badfish_instance):
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="director")
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.reboot_server = AsyncMock()

        with patch("quads.tools.external.badfish.os.path.exists", return_value=True):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is True
        badfish_instance.change_boot_order.assert_not_awaited()
        badfish_instance.reboot_server.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_differing_boot_order_changes_and_reboots(self, badfish_instance):
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="foreman")
        badfish_instance.clear_job_queue = AsyncMock()
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.create_bios_config_job = AsyncMock(return_value=None)
        badfish_instance.reboot_server = AsyncMock()
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=False)

        with patch("quads.tools.external.badfish.os.path.exists", return_value=True):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is True
        badfish_instance.change_boot_order.assert_awaited_once()
        badfish_instance.reboot_server.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_reboot_refused_returns_false(self, badfish_instance):
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="foreman")
        badfish_instance.clear_job_queue = AsyncMock()
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.create_bios_config_job = AsyncMock(return_value=None)
        badfish_instance.reboot_server = AsyncMock(return_value=False)
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=False)

        with patch("quads.tools.external.badfish.os.path.exists", return_value=True):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is False
        badfish_instance.reboot_server.assert_awaited_once()
        badfish_instance.has_pending_bios_job.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_waits_for_pending_bios_job_after_change(self, badfish_instance):
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="foreman")
        badfish_instance.clear_job_queue = AsyncMock()
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.create_bios_config_job = AsyncMock(return_value=None)
        badfish_instance.reboot_server = AsyncMock()
        badfish_instance.has_pending_bios_job = AsyncMock(side_effect=[True, True, False])

        with (
            patch("quads.tools.external.badfish.os.path.exists", return_value=True),
            patch("quads.tools.external.badfish.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        ):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is True
        assert badfish_instance.has_pending_bios_job.await_count == 3
        assert mock_sleep.await_count == 2

    @pytest.mark.asyncio
    async def test_proceeds_after_poll_timeout(self, badfish_instance):
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="foreman")
        badfish_instance.clear_job_queue = AsyncMock()
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.create_bios_config_job = AsyncMock(return_value=None)
        badfish_instance.reboot_server = AsyncMock()
        badfish_instance.has_pending_bios_job = AsyncMock(return_value=True)

        with (
            patch("quads.tools.external.badfish.os.path.exists", return_value=True),
            patch("quads.tools.external.badfish.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        ):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is True
        assert badfish_instance.has_pending_bios_job.await_count == badfish_instance.retries
        assert mock_sleep.await_count == badfish_instance.retries

    @pytest.mark.asyncio
    async def test_poll_tolerates_transient_read_error(self, badfish_instance):
        badfish_instance.bios_uri = "/redfish/v1/Systems/System.Embedded.1/Bios/Settings"
        badfish_instance.get_host_types_from_yaml = AsyncMock(return_value=["director"])
        badfish_instance.get_host_type = AsyncMock(return_value="foreman")
        badfish_instance.clear_job_queue = AsyncMock()
        badfish_instance.change_boot_order = AsyncMock()
        badfish_instance.create_bios_config_job = AsyncMock(return_value=None)
        badfish_instance.reboot_server = AsyncMock()
        badfish_instance.has_pending_bios_job = AsyncMock(side_effect=[BadfishException("blip"), False])

        with (
            patch("quads.tools.external.badfish.os.path.exists", return_value=True),
            patch("quads.tools.external.badfish.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        ):
            result = await badfish_instance.change_boot("director", "/path/interfaces.yml")

        assert result is True
        assert badfish_instance.has_pending_bios_job.await_count == 2
        assert mock_sleep.await_count == 1
