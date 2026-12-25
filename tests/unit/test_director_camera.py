"""Deterministic directing and cross-shot continuity, not image recognition."""
import unittest
from ai_studio.core.director.camera import normalize_camera, still_direction
from ai_studio.core.director.sequence import review_sequence


class CameraTests(unittest.TestCase):
    def test_text_only_has_no_invented_geometry(self):
        camera = normalize_camera({"angle": "low", "view": "side"})
        self.assertNotIn("position", camera)
        self.assertEqual((camera["sensor_width_mm"], camera["focal_length_mm"], camera["roll_deg"]), (36,50,0))
        self.assertEqual(camera, normalize_camera(camera))

    def test_geometry_is_paired_finite_and_vertical_is_valid(self):
        bad = [{"position":[0,1,0]}, {"target":[0,0,0]}, {"position":[0,0,0],"target":[0,0,0]},
               {"position":[False,0,0],"target":[0,1,0]}, {"position":[0,0,0],"target":[0,1,float('nan')]},
               {"target":[0,1,0],"position":[0,0]}, {"focal_length_mm":10**500}, {"roll_deg":float('inf')},
               {"sensor_width_mm":0}, {"dialogue_axis":[[0,0,0],[0,0,1]]}, {"allow_axis_cross":1},
               {"angle":"leftish"}, {"focus":"\nx\n"}, {"unexpected":1}, None, [], {"focus":"   "}]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                normalize_camera(spec)
        self.assertEqual(normalize_camera({"position":[0,0,5], "target":[0,0,0]})["position"], [0.,0.,5.])

    def test_prompt_is_stable_limited_to_explicit_still_intent(self):
        spec = {"view":"over_shoulder","focus":"watch","focal_length_mm":85,"movement":"dolly_in","axis_group":"cafe"}
        suffix = still_direction(spec)
        self.assertEqual(suffix, still_direction(dict(reversed(list(spec.items())))))
        for term in ("over-the-shoulder", "watch", "85 mm"):
            self.assertIn(term, suffix)
        for term in ("dolly", "cafe", "36", "50"):
            self.assertNotIn(term, suffix)
        self.assertFalse(still_direction({"position":[1,2,3],"target":[1,3,3],"movement":"track"}))

    def review(self, *specs):
        return review_sequence([(i, normalize_camera(s) if s is not None else None)
                                for i,s in enumerate(specs,1)])["findings"]

    def pair(self):
        first = {"axis_group":"table", "dialogue_axis":[[0,0,0],[2,0,0]],
                 "position":[1,-3,1],"target":[0,0,1], "view":"over_shoulder"}
        second = dict(first, position=[1,3,1])
        return first,second

    def test_crossing_is_geometric_warning_and_does_not_depend_on_axis_order(self):
        a,b = self.pair()
        b["dialogue_axis"] = b["dialogue_axis"][::-1]
        crossings = [f for f in self.review(a,b) if f["code"] == "axis_cross"]
        self.assertEqual([(f["shot_ids"],f["severity"]) for f in crossings], [([1,2],"warning")])
        self.assertFalse(any(f["code"]=="axis_cross" for f in self.review(a,dict(a,dialogue_axis=b["dialogue_axis"]))))

    def test_cutaway_opt_out_and_noncomparable_geometry_do_not_warn(self):
        a,b = self.pair()
        for pack in ((a,None,b), (a,dict(b,allow_axis_cross=True)), (a,dict(b,shot_size="insert")),
                     (a,dict(b,axis_group="other")), (a,dict(b,position=[1,0,1])),
                     (a,dict(b,dialogue_axis=[[0,0,0],[0,2,0]]))):
            with self.subTest(pack=pack):
                self.assertFalse(any(f["code"]=="axis_cross" for f in self.review(*pack)))

    def test_angle_conflicts_require_real_pose_not_only_focal_length(self):
        notices=self.review({"angle":"overhead", "position":[0,-4,2], "target":[0,0,2]})
        self.assertIn("angle_geometry", [n["code"] for n in notices])
        self.assertNotIn("angle_geometry", [n["code"] for n in self.review({"shot_size":"close","focal_length_mm":18})])
