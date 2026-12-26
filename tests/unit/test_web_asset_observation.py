"""One fresh asset-ledger observation per workbench request (not execution)."""
from __future__ import annotations

import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks import gate
from ai_studio.core.asset_tasks.flows import status as flow_status
from ai_studio.core.production import pipeline
from ai_studio.web.reads import states, paths
from ai_studio.web.reads.model import project_snapshot
from tests.integration import test_asset_flows_pipeline as fixture


class WorkbenchAssetObservationTest(unittest.TestCase):
    def fixture(self):
        fx=fixture.FlowPipelineTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        ids=list(range(1,37))
        fx.prod["flow"]["scenes"][0]["shot_ids"]=ids
        fx.project["shots"]=[{"shot_id":n,"duration":2,
            "keyframe_t2i_prompt":"A quiet sketch",
            "production":{"asset_tasks":{"props":[{"asset_id":f"prop{(n-1)%13:02d}"}]}}}
            for n in ids]
        refs=fx.root/"refs"
        refs.mkdir()
        props={}
        for k in range(13):
            name=f"prop{k:02d}"
            rel=f"refs/{name}.png"
            (fx.root/rel).write_bytes(fx.image)
            props[name]={"references":[{"approved":True,"path":rel,
                "sha256":hashlib.sha256(fx.image).hexdigest()}]}
        fx.project["visual_assets"]={"props":props}
        fx.save()
        return fx

    def test_fresh_full_report_once_and_revoked_file_not_approved(self):
        fx=self.fixture()
        plan=pipeline.plan_project(fx.root)
        self.assertEqual(plan["status"],"ready")
        pipeline.review_project(fx.root,plan["plan_id"])
        pipeline.review_project(fx.root,plan["plan_id"],approve=True)
        with patch.object(flow_status,"asset_status",wraps=gate.asset_status) as flow_call, \
             patch.object(gate,"asset_status",wraps=gate.asset_status) as direct:
            view=project_snapshot(fx.root)
            self.assertEqual(len(view["shots"]),36)
            self.assertEqual(view["asset_tasks"]["counts"],{"approved":13})
            self.assertEqual(view["production"]["approval_status"],"approved")
            self.assertEqual(sum(c.kwargs.get("include_ledger") is True for c in flow_call.call_args_list),1)
            self.assertFalse(any(c.kwargs.get("include_ledger") is True for c in direct.call_args_list))
        (fx.root/"refs/prop00.png").write_bytes(b"tampered")
        stale=project_snapshot(fx.root)
        self.assertFalse(stale["asset_tasks"]["all_approved"])
        self.assertNotEqual(stale["production"]["approval_status"],"approved")

    def test_asset_change_during_request_rejects_combined_view(self):
        fx=self.fixture()
        real=states.asset_view
        def changed(*a,**kw):
            self.assertIsNotNone(kw.get("_flow_report"))
            view=real(*a,**kw)
            (fx.root/"refs/prop00.png").write_bytes(b"tampered after verification")
            return view
        with patch.object(states,"asset_view",side_effect=changed):
            with self.assertRaisesRegex(paths.ReadBoundary,"素材证据"):
                project_snapshot(fx.root)
