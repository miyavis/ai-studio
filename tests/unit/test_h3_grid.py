"""Offline tests for the MiniMax H3 frame grid helpers."""
import unittest

from ai_studio.core.comfy import h3_grid as grid


class SnapTests(unittest.TestCase):
    def test_grid_values(self):
        self.assertEqual(grid.snap_h3_frames(5), 5)
        self.assertEqual(grid.snap_h3_frames(24), 39)
        self.assertEqual(grid.snap_h3_frames(96), 107)
        self.assertEqual(grid.snap_h3_frames(124), 124)

    def test_snaps_up_never_down(self):
        for n in range(1, 200):
            snapped = grid.snap_h3_frames(n)
            self.assertGreaterEqual(snapped, n)
            self.assertEqual(snapped % 17, 5)

    def test_below_grid_minimum_lands_on_first_grid_value(self):
        self.assertEqual(grid.snap_h3_frames(1), 5)
        self.assertEqual(grid.snap_h3_frames(0), 5)


class DurationTests(unittest.TestCase):
    def test_director_short_cuts_keep_the_generation_floor(self):
        for frames in (36, 48, 72, 96):
            self.assertEqual(grid.director_render_frames(frames), 107)
        for frames in range(96, 361):
            self.assertEqual(grid.director_render_frames(frames), grid.snap_h3_frames(frames))
        self.assertEqual(grid.snap_h3_frames(36), 39)

    def test_duration_maps_to_grid_frames(self):
        self.assertEqual(grid.h3_frames_for_duration(4.0, 24), 107)
        self.assertEqual(grid.h3_frames_for_duration(5.0, 24), 124)
        self.assertEqual(grid.h3_frames_for_duration(5.167, 24), 124)

    def test_long_duration_is_clamped_to_training_range(self):
        self.assertEqual(grid.h3_frames_for_duration(20.0, 24), grid.H3_MAX_FRAMES)
        self.assertEqual(grid.H3_MAX_FRAMES % 17, 5)

    def test_never_exceeds_single_shot_cap(self):
        self.assertLessEqual(grid.h3_frames_for_duration(120.0, 24), 362)


class NearestTests(unittest.TestCase):
    def test_snaps_down_when_the_lower_grid_value_is_closer(self):
        self.assertEqual(grid.snap_h3_frames_nearest(108), 107)
        self.assertEqual(grid.snap_h3_frames_nearest(96), 90)

    def test_snaps_up_when_the_upper_grid_value_is_closer(self):
        self.assertEqual(grid.snap_h3_frames_nearest(120), 124)
        self.assertEqual(grid.snap_h3_frames_nearest(100), 107)

    def test_never_leaves_the_grid_or_the_minimum(self):
        for n in range(0, 200):
            snapped = grid.snap_h3_frames_nearest(n)
            self.assertGreaterEqual(snapped, grid.H3_MIN_FRAMES)
            self.assertEqual(snapped % 17, 5)
            self.assertLessEqual(abs(snapped - max(n, grid.H3_MIN_FRAMES)), 17)

    def test_duration_helper_uses_the_nearest_grid_value(self):
        self.assertEqual(grid.h3_frames_for_duration_nearest(4.5, 24), 107)
        self.assertEqual(grid.h3_frames_for_duration_nearest(5.0, 24), 124)


if __name__ == "__main__":
    unittest.main()
