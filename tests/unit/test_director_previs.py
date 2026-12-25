"""Geometry checks independent of Qwen/ComfyUI."""
import copy
import unittest

from ai_studio.core.director.previs.geometry import Lens
from ai_studio.core.director.previs.scene import normalize_previs
from ai_studio.core.director.previs.render import render


CAM = dict(position=[0, -5, 1], target=[0, 0, 1], focal_length_mm=36,
           sensor_width_mm=36, roll_deg=0)
SCENE = dict(canvas=dict(width=160, height=96), near=0.2, far=15,
             actors=[dict(id='courier', position=[0, 0, 0], height=1.7, facing_deg=180)],
             objects=[dict(id='crate', center=[1, 0, 1], size=[0.6, 0.6, 0.6])])


class ProjectionTests(unittest.TestCase):
    def test_perspective_and_zoom(self):
        lens = Lens(CAM, 160, 96, 0.2, 15)
        self.assertEqual(lens.pixel((0, 0, 5))[:2], (80, 48))
        self.assertAlmostEqual(lens.pixel(lens.local((1, 0, 1)))[0], 112)
        self.assertAlmostEqual(lens.pixel(lens.local((1, 5, 1)))[0], 96)
        zoom = Lens(dict(CAM, focal_length_mm=72), 160, 96, 0.2, 15)
        self.assertAlmostEqual(zoom.pixel(zoom.local((1, 0, 1)))[0], 144)

    def test_roll_and_vertical_view_are_real_camera_changes(self):
        r = Lens(dict(CAM, roll_deg=90), 160, 96, 0.2, 15)
        x, y, _ = r.pixel(r.local((1, 0, 1)))
        self.assertAlmostEqual(x, 80)
        self.assertLess(y, 48)
        v = Lens(dict(CAM, position=[0, 0, 6], target=[0, 0, 0]), 160, 96, 0.2, 15)
        self.assertEqual(v.pixel(v.local((0, 0, 0)))[:2], (80, 48))

    def test_occluder_hides_pose_and_is_brighter_than_far_object(self):
        scene = copy.deepcopy(SCENE)
        scene['objects'] = [dict(id='wall', center=[0,-2,1], size=[2,0.2,2.1])]
        A = render(CAM, normalize_previs(scene, {}))
        scene['objects'][0]['center'][1] = 3
        B = render(CAM, normalize_previs(scene, {}))
        self.assertIsNone(A['pose'].getbbox())
        self.assertIsNotNone(B['pose'].getbbox())
        self.assertGreater(A['depth'].getpixel((80,48))[0], B['depth'].getpixel((80,48))[0])
        self.assertEqual(A['depth'].mode, 'RGB')

    def test_overlapping_boxes_do_not_depend_on_insertion_order(self):
        scene = copy.deepcopy(SCENE)
        scene['actors'] = []
        scene['objects'] += [dict(id='close', center=[1,-1,1], size=[1,1,1])]
        a = render(CAM, normalize_previs(scene, {}))
        scene['objects'].reverse()
        b = render(CAM, normalize_previs(scene, {}))
        self.assertEqual(a['depth'].tobytes(), b['depth'].tobytes())

    def test_near_plane_crossing_draws_clipped_geometry_not_empty_or_nan(self):
        scene = dict(canvas={'width':96,'height':96}, near=0.5, far=5, actors=[],
                     objects=[dict(id='box',center=[0,-4.5,1],size=[0.3,0.6,0.3])])
        images = render(CAM, normalize_previs(scene, {}))
        self.assertIsNotNone(images['depth'].getbbox())

    def test_multiple_actors_and_explicit_world_space_joints(self):
        scene = copy.deepcopy(SCENE)
        scene['actors'] += [dict(id='other', joints={'neck':[1,0,1.4],
                                                      'right_shoulder':[1.2,0,1.4],
                                                      'right_elbow':[1.4,0,1.3]})]
        p = render(CAM, normalize_previs(scene, {}))['pose']
        self.assertIsNotNone(p.crop((65,0,95,96)).getbbox())
        self.assertIsNotNone(p.crop((100,0,159,96)).getbbox())

    def test_bad_scenes_fail_without_render(self):
        for patch in (dict(near=20), dict(far=float('inf')), dict(typo='x'),
                      dict(canvas={'width':100,'height':160}),
                      dict(actors=[],objects=[]), dict(objects=[SCENE['objects'][0]]*2),
                      dict(actors=[dict(id='bad', position=[0, True, 0])]),
                      dict(actors=[dict(id='bad',joints={'nose':[0,1,1]})]),
                      dict(objects=[dict(id='bad',center=[0,0,0],size=[0,1,1])] )):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                normalize_previs(dict(SCENE, **patch), {})
        with self.assertRaises(ValueError):
            normalize_previs(SCENE, dict(width=720,height=1280))
