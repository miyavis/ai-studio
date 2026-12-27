import hashlib
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from PIL import Image

from ai_studio.core.production.assets import plan_assets


class ProductionAssetsTests(unittest.TestCase):
  def test_reused_image_still_requires_current_digest_and_mask_contract(self):
    from ai_studio.core.production import assets
    source = self.root / "reuse.png"
    Image.new("RGB", (37, 21), "orchid").save(source)
    pin = {"path":source.name, "sha256":hashlib.sha256(source.read_bytes()).hexdigest()}
    with patch.object(assets, "_decode_image", wraps=assets._decode_image) as decode:
      assets._read_image(self.root, pin, "actor")
      self.assertEqual(assets._read_image(self.root, pin, "scene")["binding"], "scene")
      decode.assert_called_once()
      with self.assertRaises(ValueError):
        assets._read_image(self.root, pin, "mask", mask=True)
      Image.new("RGB", (37, 21), "navy").save(source)
      with self.assertRaisesRegex(ValueError, "SHA-256"):
        assets._read_image(self.root, pin, "actor")

  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.project = {"production": {"enabled": True}, "visual_assets": {
        "characters": {"hero": {"version": "1", "references": []}},
        "scenes": {"cafe": {"references": []}}}}
    self.shot = {"shot_id": 1}

  def image(self, filename, size=(64, 48), mode="RGB", color=0):
    path = self.root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.new(mode, size, color) as image:
      image.save(path)
    return filename

  def plan(self, **assets):
    return plan_assets(self.project, {**self.shot, "production": {"assets": assets}}, self.root)

  def test_legacy_is_no_op(self):
    plan = plan_assets({"visual_assets": "irrelevant"}, {"shot_id": 1, "cast": 1}, self.root)
    self.assertEqual(plan["status"], "ready")
    self.assertFalse(plan["enabled"])
    self.assertEqual(plan["binding_requirements"], [])

  def test_selects_approved_multiview_and_outfit_per_identity(self):
    refs = self.project["visual_assets"]["characters"]["hero"]["references"]
    refs.extend([
        {"path": self.image("front.png"), "view": "front", "approved": True},
        {"path": self.image("wrong.png"), "view": "side", "outfit": "blue", "approved": True},
        {"path": self.image("unapproved.png"), "view": "side", "outfit": "red"},
        {"path": self.image("side.png", color=25), "view": "side", "outfit": "red", "approved": True,
         "expression": "angry"},
    ])
    self.project["visual_assets"]["scenes"]["cafe"]["references"] = [
        {"path": self.image("wide.png"), "view": "wide", "approved": True},
        {"path": self.image("over.png", color=100), "view": "side", "approved": True}]
    self.shot.update(cast=["hero"], scene_id="cafe")
    plan = self.plan(camera_angle="SIDE", characters={"hero": {"outfit": "red", "expression": "angry"}})
    self.assertEqual(plan["status"], "ready")
    self.assertEqual([(r["binding"], r["asset_id"], r["path"]) for r in plan["refs"]],
                     [("ref_1", "hero", "side.png"), ("ref_2", "cafe", "over.png")])
    self.assertEqual(plan["refs"][0]["version"], "1")
    self.assertEqual(plan["refs"][0]["sha256"], hashlib.sha256((self.root/"side.png").read_bytes()).hexdigest())
    self.assertEqual(plan["binding_requirements"], ["ref_1", "ref_2"])

  def test_explicit_outfit_or_version_never_fall_back(self):
    self.shot["cast"] = ["hero"]
    self.project["visual_assets"]["characters"]["hero"]["references"] = [
        {"path": self.image("front.png"), "outfit": "red", "approved": True}]
    for spec in ({"outfit":"blue"}, {"version":"2"}, {"view":"back"}):
      plan = self.plan(characters={"hero": spec})
      self.assertEqual(plan["status"], "blocked")
      self.assertEqual(plan["refs"], [])

  def test_angle_fallback_is_visible_and_needs_review(self):
    self.shot["cast"] = ["hero"]
    self.project["visual_assets"]["characters"]["hero"]["references"] = [
        {"path": self.image("front.png"), "view": "front", "approved": True}]
    plan = self.plan(camera_angle="back")
    self.assertEqual(plan["status"], "needs_review")
    self.assertEqual(plan["refs"][0]["path"], "front.png")
    self.assertTrue(plan["warnings"])

  def test_unreviewed_reference_and_stale_digest_are_blocked(self):
    self.shot["cast"] = ["hero"]
    self.project["visual_assets"]["characters"]["hero"]["references"] = [
        {"path": self.image("unapproved.png")},
        {"path": self.image("changed.png"), "approved": True, "sha256": "a"*64},
    ]
    plan = self.plan()
    self.assertEqual(plan["status"], "blocked")
    self.assertTrue(any("SHA-256" in msg for msg in plan["blocked_reasons"]))

  def test_controls_and_local_mask_bind_and_hash(self):
    source = self.image("subject.png")
    pose = self.image("maps/pose.png")
    depth = self.image("maps/depth.png", mode="L", color=42)
    canny = self.image("maps/canny.png", mode="L", color=18)
    with Image.new("L", (64, 48)) as mask:
      mask.putpixel((8, 4), 255)
      mask.save(self.root/"mask.png")
    plan = self.plan(controls={"pose": "maps\\pose.png", "depth": {"path": depth}, "canny": canny},
                     repair={"source": source, "mask": "mask.png"})
    self.assertEqual(plan["status"], "ready")
    self.assertEqual(plan["controls"]["pose"]["path"], pose)
    self.assertEqual(plan["source"]["binding"], "source")
    self.assertEqual(plan["mask"]["width"], 64)
    self.assertEqual(plan["mask"]["mask_channel"], "red")
    self.assertEqual(plan["binding_requirements"], ["pose", "depth", "canny", "source", "mask"])

  def test_bad_map_missing_mask_mask_dimensions_and_blank_mask_block(self):
    source = self.image("source.png")
    small_mask = self.image("small.png", size=(10, 10), mode="L")
    blank_mask = self.image("blank.png", mode="L")
    (self.root/"invalid.png").write_bytes(b"not an image")
    for spec in (
        {"controls": {"pose": "missing.png"}},
        {"controls": {"typo": source}},
        {"controls": {"canny": "invalid.png"}},
        {"repair": {"source": source}},
        {"repair": {"source": source, "mask": small_mask}},
        {"repair": {"source": source, "mask": blank_mask}},
    ):
      with self.subTest(spec=spec):
        self.assertEqual(self.plan(**spec)["status"], "blocked")

  def test_paths_must_be_project_local_and_explicitly_authorized(self):
    other = tempfile.TemporaryDirectory()
    self.addCleanup(other.cleanup)
    outside = Path(other.name)/"outside.png"
    with Image.new("RGB", (16, 16)) as image:
      image.save(outside)
    possible_link = []
    try:
      (self.root/"linked.png").symlink_to(outside)
    except OSError:
      pass  # Some Windows configurations disable unprivileged symlinks.
    else:
      possible_link.append("linked.png")
    for value in ("../outside.png", str(outside), *possible_link, "C:outside.png", "https://example.test/a.png",
                  {"path": self.image("no.png"), "approved": False}):
      with self.subTest(value=value):
        self.assertEqual(self.plan(controls={"pose": value})["status"], "blocked")

  def test_duplicate_cast_and_unknown_selection_block(self):
    self.shot["cast"] = ["hero", "hero"]
    self.assertEqual(self.plan()["status"], "blocked")
    self.shot["cast"] = []
    self.assertEqual(self.plan(characters={"hero": {"view": "front"}})["status"], "blocked")

  def test_fingerprint_binds_unpinned_control_contents_and_version(self):
    self.shot["cast"] = ["hero"]
    self.project["visual_assets"]["characters"]["hero"]["approved"] = True
    self.project["visual_assets"]["characters"]["hero"]["references"] = [self.image("hero.png")]
    self.image("pose.png")
    first = self.plan(controls={"pose": "pose.png"})
    self.assertEqual(first["status"], "ready")
    self.assertEqual(self.plan(controls={"pose": "pose.png"})["fingerprint"], first["fingerprint"])
    self.image("pose.png", color=25)
    second = self.plan(controls={"pose": "pose.png"})
    self.assertNotEqual(second["fingerprint"], first["fingerprint"])
    self.project["visual_assets"]["characters"]["hero"]["version"] = "2"
    self.assertNotEqual(self.plan(controls={"pose": "pose.png"})["fingerprint"], second["fingerprint"])

  def test_control_sizes_do_not_silently_rescale(self):
    pose = self.image("pose.png")
    depth = self.image("depth.png", size=(32, 48))
    plan = self.plan(controls={"pose": pose, "depth": depth})
    self.assertEqual(plan["status"], "blocked")
    self.assertTrue(any("尺寸" in msg for msg in plan["blocked_reasons"]))

  def test_storyboard_frame_binds_source_without_mask(self):
    source = self.image("review/panel.png")
    plan = self.plan(storyboard_frame={"path": source, "approved": True})
    self.assertEqual(plan["status"], "ready")
    self.assertEqual(plan["source"]["binding"], "source")
    self.assertEqual(plan["source"]["role"], "storyboard_frame")
    self.assertIsNone(plan["mask"])
    self.assertEqual(plan["binding_requirements"], ["source"])

  def test_storyboard_frame_and_repair_cannot_share_source(self):
    source = self.image("panel.png")
    plan = self.plan(storyboard_frame=source, repair={"source": source, "mask": "x.png"})
    self.assertEqual(plan["status"], "blocked")
    self.assertTrue(any("同一个 source" in msg for msg in plan["blocked_reasons"]))
