"""Formal route verification reuses asset planning only within one fresh call."""
import json
import os
import unittest
from unittest.mock import patch
from tests.integration import test_asset_flows_pipeline as fixtures
from ai_studio.core.asset_tasks import gate
from ai_studio.core.production import pipeline
from ai_studio.core.production.shot_recovery import approved_context


class VideoGuardSnapshotTests(unittest.TestCase):
    setUp=fixtures.FlowPipelineTests.setUp
    save=fixtures.FlowPipelineTests.save
    imported_prop=fixtures.FlowPipelineTests.imported_prop

    def prepare(self):
        self.imported_prop()
        self.project["shots"]=[{**self.project["shots"][0],"shot_id":i} for i in range(1,5)]
        self.prod["flow"]["scenes"][0]["shot_ids"]=[1,2,3,4]
        self.save()
        expected=pipeline._context(self.root)[2]
        pid=expected["plan_id"]
        pipeline.review_project(self.root,pid);pipeline.review_project(self.root,pid,approve=True)
        return expected

    def test_formal_guard_new_snapshot_each_call_and_same_name_mutation_blocks(self):
        expected=self.prepare();pid=expected["plan_id"]
        with patch.object(gate,"asset_status",wraps=gate.asset_status) as count:
            self.assertEqual(approved_context(self.root,1,pid)[2],expected)
            self.assertEqual(count.call_count,2)
            self.assertEqual(approved_context(self.root,2,pid)[2],expected)
            self.assertEqual(count.call_count,4)
        photo=self.root/"book.png"; original=photo.read_bytes(); st=photo.stat()
        # Same name / length / mtime is not a valid content cache hit.
        photo.write_bytes(b"x"*len(original)); os.utime(photo,ns=(st.st_atime_ns,st.st_mtime_ns))
        with self.assertRaises((ValueError,RuntimeError)):
            approved_context(self.root,1,pid)
        photo.write_bytes(original)
        self.assertEqual(approved_context(self.root,1,pid)[2],expected)

    def test_mid_plan_asset_approval_changed_is_blocked_before_render(self):
        expected=self.prepare();pid=expected["plan_id"]
        original=gate.AssetPlanningSnapshot.finish
        def changed(snapshot):
            (self.root/"book.png").write_bytes(b"changed")
            return original(snapshot)
        from unittest.mock import Mock
        client=Mock()
        with patch.object(gate.AssetPlanningSnapshot,"finish",changed):
            with self.assertRaises((ValueError,RuntimeError)):
                pipeline.render_shot(self.root,1,pid,client=client)
        client.submit.assert_not_called();client.upload_image.assert_not_called()
        self.assertFalse((self.root/"output/production/attempts"/pid/"1").exists())

    def test_mid_plan_project_revision_changed_and_original_approval_revoked(self):
        expected=self.prepare();pid=expected["plan_id"]
        project_path=self.root/"project.json"; raw=project_path.read_bytes()
        original=gate.AssetPlanningSnapshot.finish
        def changed(snapshot):
            result=original(snapshot)
            project=json.loads(raw);project["title"]="changed during verification";project_path.write_text(json.dumps(project),encoding="utf8")
            return result
        with patch.object(gate.AssetPlanningSnapshot,"finish",changed):
            with self.assertRaises((ValueError,RuntimeError)):
                approved_context(self.root,1,pid)
        project_path.write_bytes(raw)
        approval=self.root/"output/production/reviews"/pid/"approval.json"; evidence=approval.read_bytes()
        self.assertEqual(approved_context(self.root,1,pid)[2],expected)
        approval.unlink()
        with self.assertRaises((ValueError,RuntimeError,OSError)):
            approved_context(self.root,1,pid)
        approval.write_bytes(evidence)
        self.assertEqual(approved_context(self.root,1,pid)[2],expected)
