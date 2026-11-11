import os
from datetime import datetime

from quads.config import Config
from tests.cli.test_base import TestBase


class TestRegen(TestBase):
    def test_regen_heatmap(self):
        Config.__setattr__("foreman_unavailable", True)
        Config.__setattr__("visual_web_dir", os.path.join(os.path.dirname(__file__), "artifacts/"))
        self.quads_cli_call("regen_heatmap")

        files = [
            "index.html",
            "current.html",
            "next.html",
            f"{datetime.now().strftime('%Y-%m')}.html",
        ]
        for f in files:
            assert os.path.exists(os.path.join(os.path.dirname(__file__), f"artifacts/{f}"))
        assert self._caplog.messages == ["Regenerated web table heatmap."]
        for f in files:
            os.remove(os.path.join(os.path.dirname(__file__), f"artifacts/{f}"))

    def test_regen_graph(self):
        from quads.cli.parser import parser as cli_parser

        # quads_cli_call dispatches the action directly, so pin the parser wiring
        # too: a dest/const typo would make --regen-graph a silent no-op.
        assert cli_parser.parse_args(["--regen-graph"]).action == "regen_graph"

        Config.__setattr__("foreman_unavailable", True)
        Config.__setattr__("visual_web_dir", os.path.join(os.path.dirname(__file__), "artifacts/"))
        self.quads_cli_call("regen_graph")

        path = os.path.join(os.path.dirname(__file__), "artifacts/graph/allocation-graphic.html")
        assert os.path.exists(path)
        assert self._caplog.messages == ["Regenerated allocation graphic."]
        os.remove(path)
        os.rmdir(os.path.dirname(path))

    def test_regen_instack(self):
        Config.__setattr__("foreman_unavailable", True)
        Config.__setattr__("openstack_management", True)
        Config.__setattr__("openshift_management", True)
        Config.__setattr__("json_web_path", os.path.join(os.path.dirname(__file__), "artifacts/"))
        self.quads_cli_call("regen_instack")

        files = ["cloud99_ocpinventory.json", "cloud99_instackenv.json"]
        for f in files:
            assert os.path.exists(os.path.join(os.path.dirname(__file__), f"artifacts/{f}"))
        assert self._caplog.messages == [
            "Regenerated 'instackenv' for OpenStack Management.",
            "Regenerated 'ocpinventory' for OpenShift Management.",
        ]
        for f in files:
            os.remove(os.path.join(os.path.dirname(__file__), f"artifacts/{f}"))
