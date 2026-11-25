import logging
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import urlencode

import pytest

from quads.cli import QuadsCli
from quads.config import DEFAULT_CONF_PATH, Config
from quads.quads_api import QuadsApi
from tests.config import start_date
from tests.conftest import AuthActions
from tests.helpers import unwrap_json

prefill_settings = ["clouds, vlans, hosts, assignments, schedules"]


def _cleanup_self_schedule(client, auth_header, assignment_id, schedule_id):
    """Remove a self-schedule and its assignment from the module-scoped test DB."""
    if schedule_id:
        unwrap_json(client.delete(f"/api/v3/schedules/{schedule_id}", headers=auth_header))
    if assignment_id:
        unwrap_json(client.delete(f"/api/v3/assignments/{assignment_id}/", headers=auth_header))


_logger = logging.getLogger("test_log")
_logger.setLevel(logging.INFO)
_logger.propagate = True


def quads_cli_call(action):
    _cli_args = {
        "datearg": None,
        "filter": None,
        "force": "False",
        "dryrun": None,
    }
    Config.load_from_yaml(DEFAULT_CONF_PATH)
    quads = QuadsApi(config=Config)
    qcli = QuadsCli(quads=quads, logger=_logger)
    try:
        qcli.run(action=action, cli_args=_cli_args)
    except Exception as ex:
        raise ex


class TestReadMoves:
    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_valid_not_moved(self, test_client, auth, prefill):
        """
        | GIVEN: Defaults, auth, clouds, vlans, hosts, assignments and schedules and NOT moved out hosts
        | WHEN: User tries to read a list of all hosts that need to be moved
        | THEN: User should be able to get the list of hosts with information where they need to moved
        """
        auth_header = auth.get_auth_header()
        resp = [
            {"current": "cloud01", "host": "host2.example.com", "new": "cloud02"},
            {"current": "cloud01", "host": "host3.example.com", "new": "cloud03"},
        ]
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json == resp

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_valid_date(self, test_client, auth, prefill):
        """
        | GIVEN: Defaults, auth, clouds, vlans, hosts, assignments and schedules and moved out hosts
        | WHEN: User tries to read a list of all hosts that need to be moved at a specified date
        | THEN: User should be able to get the list of hosts with information where they need to moved
        """
        auth_header = auth.get_auth_header()
        date = start_date + timedelta(days=2)
        req = {"date": f"{date.strftime('%Y-%m-%d')}T22:00"}
        resp = [
            {"current": "cloud01", "host": "host2.example.com", "new": "cloud02"},
            {"current": "cloud01", "host": "host3.example.com", "new": "cloud03"},
        ]
        response = unwrap_json(
            test_client.get(
                f"/api/v3/moves?{urlencode(req)}",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json == resp

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_valid_at_exact_end(self, test_client, auth, prefill):
        """
        | GIVEN: Defaults, auth, clouds, vlans, hosts, assignments and schedules
        | WHEN: User asks for moves at the exact moment a schedule ends
        | THEN: The host is no longer scheduled and does not need a move (half-open [start, end))
        """
        auth_header = auth.get_auth_header()
        response = unwrap_json(
            test_client.post(
                "/api/v3/schedules",
                json={
                    "cloud": "cloud02",
                    "hostname": "host4.example.com",
                    "start": "2099-04-01 00:00",
                    "end": "2099-04-01 08:00",
                },
                headers=auth_header,
            )
        )
        assert response.status_code == 201

        req = {"date": "2099-04-01T08:00"}
        response = unwrap_json(
            test_client.get(
                f"/api/v3/moves?{urlencode(req)}",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert "host4.example.com" not in [m["host"] for m in response.json]

        req = {"date": "2099-04-01T07:00"}
        response = unwrap_json(
            test_client.get(
                f"/api/v3/moves?{urlencode(req)}",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        moves = {m["host"]: m for m in response.json}
        assert moves["host4.example.com"]["new"] == "cloud02"


class TestMoveStatus:
    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_start_move_batch(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        data = {"hostnames": ["host2.example.com", "host3.example.com"]}
        response = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json=data,
                headers=auth_header,
            )
        )
        assert response.status_code == 201
        result = response.json
        assert "host2.example.com" in result
        assert "host3.example.com" in result

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_start_move_batch_skips_hosts_without_current_schedule(self, test_client, auth, prefill):
        """Reclaim moves (host with no current schedule) are skipped, not a 500."""
        auth_header = auth.get_auth_header()
        data = {"hostnames": ["host1.example.com", "host2.example.com"]}
        response = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json=data,
                headers=auth_header,
            )
        )
        assert response.status_code == 201
        result = response.json
        assert "host2.example.com" in result
        assert "host1.example.com" not in result

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_active_status(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host2.example.com"]},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert isinstance(response.json, list)
        assert len(response.json) >= 1

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_move_status_by_host(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host3.example.com"]},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/host3.example.com",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json["host"] == "host3.example.com"
        assert response.json["status"] == "pending"
        assert response.json["source_cloud"] == "cloud01"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_source_cloud_persisted_at_move_start(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host3.example.com"]},
            headers=auth_header,
        )
        # Update host's cloud to simulate the release plugin
        test_client.patch(
            "/api/v3/hosts/host3.example.com",
            json={"cloud": "cloud03"},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/host3.example.com",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json["source_cloud"] == "cloud01"
        assert response.json["target_cloud"] == "cloud03"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_update_move_status(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host2.example.com"]
        response = unwrap_json(
            test_client.patch(
                f"/api/v3/moves/progress/{schedule_id}",
                json={"status": "ipmi_config", "message": "IPMI configured"},
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json["status"] == "ipmi_config"
        assert response.json["message"] == "IPMI configured"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_start_move_batch_no_auth(self, test_client, auth, prefill):
        response = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
            )
        )
        assert response.status_code in (400, 401)

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_move_status_not_found(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/nonexistent.example.com",
                headers=auth_header,
            )
        )
        assert response.status_code == 404

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_move_status_lifecycle(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host2.example.com"]

        stages = ["switch_config", "ipmi_config", "hardware_prep", "power_on", "provisioning", "completed"]
        for stage in stages:
            resp = unwrap_json(
                test_client.patch(
                    f"/api/v3/moves/progress/{schedule_id}",
                    json={"status": stage},
                    headers=auth_header,
                )
            )
            assert resp.status_code == 200
            assert resp.json["status"] == stage

        assert resp.json["completed_at"] is not None

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_status_cloud_filter(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host2.example.com"]},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/?cloud=cloud02",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        for move in response.json:
            assert move["target_cloud"] == "cloud02"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_move_status_failure(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host2.example.com"]
        resp = unwrap_json(
            test_client.patch(
                f"/api/v3/moves/progress/{schedule_id}",
                json={"status": "failed", "error_message": "IPMI timeout"},
                headers=auth_header,
            )
        )
        assert resp.status_code == 200
        assert resp.json["status"] == "failed"
        assert resp.json["error_message"] == "IPMI timeout"
        assert resp.json["completed_at"] is not None

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_failed_move_visible_in_active(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host2.example.com"]
        test_client.patch(
            f"/api/v3/moves/progress/{schedule_id}",
            json={"status": "failed", "error_message": "Failed at hardware_prep"},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        failed_hosts = [m for m in response.json if m["status"] == "failed"]
        assert len(failed_hosts) >= 1
        assert failed_hosts[0]["error_message"] == "Failed at hardware_prep"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_failed_move_visible_by_hostname(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host3.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host3.example.com"]
        test_client.patch(
            f"/api/v3/moves/progress/{schedule_id}",
            json={"status": "failed", "error_message": "Failed at power_on"},
            headers=auth_header,
        )
        response = unwrap_json(
            test_client.get(
                "/api/v3/moves/progress/host3.example.com",
                headers=auth_header,
            )
        )
        assert response.status_code == 200
        assert response.json["status"] == "failed"
        assert response.json["error_message"] == "Failed at power_on"

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_update_move_status_invalid(self, test_client, auth, prefill):
        auth_header = auth.get_auth_header()
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host2.example.com"]},
                headers=auth_header,
            )
        )
        schedule_id = batch_resp.json["host2.example.com"]
        resp = unwrap_json(
            test_client.patch(
                f"/api/v3/moves/progress/{schedule_id}",
                json={"status": "foobar"},
                headers=auth_header,
            )
        )
        assert resp.status_code == 400


class TestReadMovesInvalidInput:
    def test_invalid_date(self, test_client, auth):
        """
        | GIVEN: Client with defaults in database
        | WHEN: User requests moves with a malformed date
        | THEN: API returns 400 JSON instead of a 500
        """
        auth_header = auth.get_auth_header()
        response = unwrap_json(test_client.get("/api/v3/moves/?date=bogus", headers=auth_header))
        assert response.status_code == 400
        assert response.json["error"] == "Bad Request"

    def test_invalid_status(self, test_client, auth):
        """
        | GIVEN: Client with defaults in database
        | WHEN: User requests move progress with an invalid status
        | THEN: API returns 400 JSON instead of a 500
        """
        auth_header = auth.get_auth_header()
        response = unwrap_json(test_client.get("/api/v3/moves/progress/?status=bogus", headers=auth_header))
        assert response.status_code == 400
        assert response.json["error"] == "Bad Request"
        assert response.json["message"] == "Invalid status: bogus"


class TestMovesTerminatedAssignment:
    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_no_moves_from_terminated_assignment_future_schedule(self, test_client, auth, prefill):
        """
        | GIVEN: Defaults, auth, clouds, vlans, hosts, assignments and schedules
        | WHEN: Assignment has a future schedule for an unmoved host, then the
        |       assignment is terminated
        | THEN: The stale future schedule must not drive a move into the
        |       terminated assignment's cloud
        """
        auth_header = auth.get_auth_header()
        future_start = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
        future_end = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d %H:%M")
        batch_resp = unwrap_json(
            test_client.post(
                "/api/v3/schedules/batch",
                json={
                    "cloud": "cloud02",
                    "hostnames": ["host4.example.com"],
                    "start": future_start,
                    "end": future_end,
                },
                headers=auth_header,
            )
        )
        assert batch_resp.status_code == 201

        query_date = (datetime.now() + timedelta(days=2, minutes=1)).strftime("%Y-%m-%dT%H:%M")
        resp = unwrap_json(test_client.get(f"/api/v3/moves?date={query_date}", headers=auth_header))
        assert any(m["host"] == "host4.example.com" and m["new"] == "cloud02" for m in resp.json)

        term_resp = unwrap_json(test_client.post("/api/v3/assignments/terminate/1/", json={}, headers=auth_header))
        assert term_resp.status_code == 200

        resp = unwrap_json(test_client.get(f"/api/v3/moves?date={query_date}", headers=auth_header))
        assert all(m["host"] != "host4.example.com" for m in resp.json)


class TestMoveStatusScoping:
    """Non-admin users only see moves for assignments they own (issue 768)."""

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_status_no_auth(self, test_client, auth, prefill):
        response = unwrap_json(test_client.get("/api/v3/moves/progress/"))
        assert response.status_code == 400

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_status_by_host_no_auth(self, test_client, auth, prefill):
        response = unwrap_json(test_client.get("/api/v3/moves/progress/host2.example.com"))
        assert response.status_code == 400

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_moves_no_auth(self, test_client, auth, prefill):
        response = unwrap_json(test_client.get("/api/v3/moves"))
        assert response.status_code == 400

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_moves_user_sees_only_own_pending_moves(self, test_client, auth, prefill):
        """A regular user sees only their own scheduled moves; admin sees all."""
        admin_header = auth.get_auth_header()
        user_header = AuthActions(test_client).get_auth_header("regularuser@example.com")

        response = unwrap_json(test_client.get("/api/v3/moves", headers=user_header))
        assert response.status_code == 200
        assert response.json == []

        response = unwrap_json(test_client.get("/api/v3/moves", headers=admin_header))
        assert response.status_code == 200

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_status_user_sees_only_own_moves(self, test_client, auth, prefill):
        """A regular user with no owned assignments sees no moves."""
        user_header = AuthActions(test_client).get_auth_header("regularuser@example.com")
        admin_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host2.example.com", "host3.example.com"]},
            headers=admin_header,
        )
        response = unwrap_json(test_client.get("/api/v3/moves/progress/", headers=user_header))
        assert response.status_code == 200
        assert response.json == []

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_status_by_host_user_foreign_move_hidden(self, test_client, auth, prefill):
        """A regular user cannot read another owner's move by hostname."""
        user_header = AuthActions(test_client).get_auth_header("regularuser@example.com")
        admin_header = auth.get_auth_header()
        test_client.post(
            "/api/v3/moves/progress/batch",
            json={"hostnames": ["host3.example.com"]},
            headers=admin_header,
        )
        response = unwrap_json(test_client.get("/api/v3/moves/progress/host3.example.com", headers=user_header))
        assert response.status_code == 404

    @patch("quads.server.blueprints.assignments.Config.get")
    @patch("quads.server.blueprints.moves.datetime")
    @patch("quads.server.dao.schedule.datetime")
    @patch("quads.server.blueprints.schedules.datetime")
    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_status_user_sees_own_move(
        self,
        mock_datetime_schedules,
        mock_datetime_moves,
        mock_datetime_dao,
        mock_config_get,
        test_client,
        auth,
        prefill,
    ):
        """A regular user sees moves for their own self-scheduled hosts only."""
        now = datetime(2080, 5, 8, 18, 40, 38)
        mock_datetime_schedules.now.return_value = now
        mock_datetime_moves.now.return_value = now
        mock_datetime_dao.now.return_value = now
        mock_config_get.side_effect = lambda key, default=None: {
            "ssm_enable": True,
            "ssm_user_cloud_limit": 10,
            "spare_pool_name": "cloud01",
            "ssm_description_prefix": "[SSM]",
            "ssm_jira_create_ticket": False,
        }.get(key, default)

        user_header = AuthActions(test_client).get_auth_header("regularuser@example.com")
        admin_header = auth.get_auth_header()
        assignment_id = schedule_id = None
        try:
            assignment = unwrap_json(
                test_client.post(
                    "/api/v3/assignments/self/",
                    json={"description": "self move", "cloud": "cloud04", "ticket": "MOVE-768"},
                    headers=user_header,
                )
            )
            assert assignment.status_code == 201, assignment.json
            assignment_id = assignment.json["id"]

            schedule = unwrap_json(
                test_client.post(
                    "/api/v3/schedules",
                    json={"hostname": "host1.example.com", "cloud": "cloud04"},
                    headers=user_header,
                )
            )
            assert schedule.status_code == 201, schedule.json
            schedule_id = schedule.json["id"]

            batch = unwrap_json(
                test_client.post(
                    "/api/v3/moves/progress/batch",
                    json={"hostnames": ["host1.example.com", "host3.example.com"]},
                    headers=admin_header,
                )
            )
            assert batch.status_code == 201
            assert "host1.example.com" in batch.json
            assert "host3.example.com" in batch.json

            response = unwrap_json(test_client.get("/api/v3/moves/progress/", headers=user_header))
            assert response.status_code == 200
            hosts = {m["host"] for m in response.json}
            assert hosts == {"host1.example.com"}

            by_host = unwrap_json(test_client.get("/api/v3/moves/progress/host1.example.com", headers=user_header))
            assert by_host.status_code == 200
            assert by_host.json["host"] == "host1.example.com"

            pending = unwrap_json(test_client.get("/api/v3/moves", headers=user_header))
            assert pending.status_code == 200
            assert {m["host"] for m in pending.json} == {"host1.example.com"}
        finally:
            _cleanup_self_schedule(test_client, admin_header, assignment_id, schedule_id)

    @patch("quads.server.blueprints.assignments.Config.get")
    @patch("quads.server.dao.schedule.datetime")
    @patch("quads.server.blueprints.schedules.datetime")
    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_status_user_cloud_filter(
        self, mock_datetime_schedules, mock_datetime_dao, mock_config_get, test_client, auth, prefill
    ):
        """A regular user with the cloud filter still only sees their own moves."""
        now = datetime(2080, 5, 8, 18, 40, 38)
        mock_datetime_schedules.now.return_value = now
        mock_datetime_dao.now.return_value = now
        mock_config_get.side_effect = lambda key, default=None: {
            "ssm_enable": True,
            "ssm_user_cloud_limit": 10,
            "spare_pool_name": "cloud01",
            "ssm_description_prefix": "[SSM]",
            "ssm_jira_create_ticket": False,
        }.get(key, default)

        user_header = AuthActions(test_client).get_auth_header("regularuser@example.com")
        admin_header = auth.get_auth_header()
        assignment_id = schedule_id = admin_assignment_id = admin_schedule_id = None
        try:
            assignment = unwrap_json(
                test_client.post(
                    "/api/v3/assignments/self/",
                    json={"description": "cloud filter", "cloud": "cloud05", "ticket": "MOVE-768"},
                    headers=user_header,
                )
            )
            assert assignment.status_code == 201, assignment.json
            assignment_id = assignment.json["id"]

            schedule = unwrap_json(
                test_client.post(
                    "/api/v3/schedules",
                    json={"hostname": "host5.example.com", "cloud": "cloud05"},
                    headers=user_header,
                )
            )
            assert schedule.status_code == 201, schedule.json
            schedule_id = schedule.json["id"]

            admin_assignment = unwrap_json(
                test_client.post(
                    "/api/v3/assignments/self/",
                    json={"description": "admin cloud filter", "cloud": "cloud04", "ticket": "MOVE-768"},
                    headers=admin_header,
                )
            )
            assert admin_assignment.status_code == 201, admin_assignment.json
            admin_assignment_id = admin_assignment.json["id"]

            admin_schedule = unwrap_json(
                test_client.post(
                    "/api/v3/schedules",
                    json={"hostname": "host4.example.com", "cloud": "cloud04"},
                    headers=admin_header,
                )
            )
            assert admin_schedule.status_code == 201, admin_schedule.json
            admin_schedule_id = admin_schedule.json["id"]

            batch = unwrap_json(
                test_client.post(
                    "/api/v3/moves/progress/batch",
                    json={"hostnames": ["host5.example.com", "host4.example.com"]},
                    headers=admin_header,
                )
            )
            assert batch.status_code == 201
            assert "host5.example.com" in batch.json
            assert "host4.example.com" in batch.json

            own = unwrap_json(test_client.get("/api/v3/moves/progress/?cloud=cloud05", headers=user_header))
            assert own.status_code == 200
            assert {m["host"] for m in own.json} == {"host5.example.com"}

            foreign = unwrap_json(test_client.get("/api/v3/moves/progress/?cloud=cloud04", headers=user_header))
            assert foreign.status_code == 200
            assert foreign.json == []

            admin_view = unwrap_json(test_client.get("/api/v3/moves/progress/?cloud=cloud04", headers=admin_header))
            assert admin_view.status_code == 200
            assert "host4.example.com" in {m["host"] for m in admin_view.json}
        finally:
            _cleanup_self_schedule(test_client, admin_header, admin_assignment_id, admin_schedule_id)
            _cleanup_self_schedule(test_client, admin_header, assignment_id, schedule_id)

    @pytest.mark.parametrize("prefill", prefill_settings, indirect=True)
    def test_get_all_status_admin_sees_all_moves(self, test_client, auth, prefill):
        admin_header = auth.get_auth_header()
        batch = unwrap_json(
            test_client.post(
                "/api/v3/moves/progress/batch",
                json={"hostnames": ["host3.example.com"]},
                headers=admin_header,
            )
        )
        assert batch.status_code == 201
        assert "host3.example.com" in batch.json
        response = unwrap_json(test_client.get("/api/v3/moves/progress/", headers=admin_header))
        assert response.status_code == 200
        assert "host3.example.com" in {m["host"] for m in response.json}
