"""Explicit reference slots are opt-in and must resolve to approved, distinct inputs."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from ai_studio.core.production.assets import plan_assets


def fixture(root):
    for i, name in enumerate(("front", "side", "coat", "street", "unapproved"), 1):
        Image.new("RGB", (16, 12), (i*30, 40, 60)).save(root / f"{name}.png")
    def ref(name, **more):
        return {"path": name + ".png", "approved": True, **more}
    lib = {
        "characters": {"hero": {"references": [
            ref("front", view="front"), ref("side", view="side"), ref("coat", outfit="coat"),
            ref("unapproved", view="back", approved=False)]}},
        "scenes": {"street": {"references": [ref("street")]}}
    }
    slots = [{"role": "identity", "asset_id": "hero", "view": "front"},
             {"role": "identity", "asset_id": "hero", "view": "side"},
             {"role": "wardrobe", "asset_id": "hero", "outfit": "coat"},
             {"role": "scene", "asset_id": "street"}]
    shot = {"shot_id": 1, "duration": 1, "cast": ["hero"], "scene_id": "street",
            "keyframe_t2i_prompt": "Hero waits in the street.",
            "production": {"assets": {"reference_slots": slots}}}
    return {"production": {"enabled": True}, "visual_assets": lib}, shot


class ReferenceSlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project, self.shot = fixture(self.root)
        self.settings = self.shot["production"]["assets"]
        self.slots = self.settings["reference_slots"]

    def plan(self):
        return plan_assets(self.project, self.shot, self.root)

    def test_four_approved_roles_keep_order_and_same_character_views(self):
        p = self.plan()
        self.assertEqual(p["status"], "ready", p)
        refs = p["refs"]
        self.assertEqual([r["binding"] for r in refs], ["ref_1", "ref_2", "ref_3", "ref_4"])
        self.assertEqual([r["path"] for r in refs], ["front.png", "side.png", "coat.png", "street.png"])
        self.assertEqual([r["reference_role"] for r in refs], ["identity", "identity", "wardrobe", "scene"])
        self.slots[:2] = self.slots[1::-1]
        self.assertNotEqual(p["fingerprint"], self.plan()["fingerprint"])

    def test_implicit_legacy_plan_unchanged(self):
        del self.settings["reference_slots"]
        self.assertEqual([r["path"] for r in self.plan()["refs"]], ["front.png", "street.png"])
        self.assertNotIn("reference_role", self.plan()["refs"][0])

    def test_unapproved_or_unknown_selector_block(self):
        for key, value in (("view", "back"), ("asset_id", "not in cast"), ("fake", "x")):
            with self.subTest(key=key):
                initial = dict(self.slots[0])
                self.slots[0][key] = value
                self.assertEqual(self.plan()["status"], "blocked")
                self.slots[0] = initial

    def test_duplicate_bytes_and_omitted_cast_or_scene_block(self):
        (self.root / "side.png").write_bytes((self.root / "front.png").read_bytes())
        self.assertEqual(self.plan()["status"], "blocked")
        self.slots[:] = [self.slots[0], self.slots[2]]
        self.assertEqual(self.plan()["status"], "blocked")

    def test_mixed_implicit_and_explicit_or_oversize_block(self):
        self.settings["characters"] = {}
        self.assertEqual(self.plan()["status"], "blocked")
        del self.settings["characters"]
        self.slots[:] *= 5
        self.assertEqual(self.plan()["status"], "blocked")


    def test_explicit_reference_slots_reject_oriented_nonsquare_and_square_images(self):
        for size in ((64,96),(64,64)):
            with self.subTest(size=size):
                for orientation in (6, 1, None):
                    tags = Image.Exif()
                    if orientation is not None:
                        tags[274] = orientation
                    Image.new("RGB",size,"red").save(self.root/"front.png", exif=tags)
                    p = self.plan()
                    expected = "blocked" if orientation == 6 else "ready"
                    self.assertEqual(p["status"], expected, p)
                    if orientation == 6:
                        self.assertIn("EXIF", str(p["blocked_reasons"]))

    def test_control_maps_reject_orientation_even_when_canvas_is_square(self):
        for control in ("pose","depth","canny"):
            self.settings["controls"] = {control:"control.png"}
            for size in ((64,96),(64,64)):
                for orientation in (6, 1, None):
                    with self.subTest(control=control,size=size,orientation=orientation):
                        tags = Image.Exif()
                        if orientation is not None:
                            tags[274] = orientation
                        Image.new("RGB",size,"green").save(self.root/"control.png", exif=tags)
                        p = self.plan()
                        expected = "blocked" if orientation == 6 else "ready"
                        self.assertEqual(p["status"], expected, p)
                        if orientation == 6:
                            self.assertIn("EXIF", str(p["blocked_reasons"]))
                        else:
                            self.assertEqual((p["controls"][control]["width"],p["controls"][control]["height"]),size)

    def test_legacy_implicit_reference_orientation_policy_unchanged(self):
        tags = Image.Exif()
        tags[274] = 6
        Image.new("RGB",(64,96),"red").save(self.root/"front.png", exif=tags)
        del self.settings["reference_slots"]
        self.assertEqual(self.plan()["status"], "ready")

    def test_repair_source_and_mask_orientation_block_at_asset_planning(self):
        self.settings.update(reference_slots=[], repair={"source":"front.png","mask":"mask.png"})
        source = Image.new("RGB",(64,64),"red")
        mask = Image.new("L",(64,64),0); mask.paste(255,(4,4,12,12))
        tags = Image.Exif(); tags[274] = 6
        for target in ("source","mask"):
            with self.subTest(target=target):
                source.save(self.root/"front.png", exif=tags if target=="source" else Image.Exif())
                mask.save(self.root/"mask.png", exif=tags if target=="mask" else Image.Exif())
                p = self.plan()
                self.assertEqual(p["status"], "blocked", p)
                self.assertIn("EXIF",str(p["blocked_reasons"]))
