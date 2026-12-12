from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import themes
import timeline


def segment(start, duration, **extra):
    return {"target_timerange": {"start": round(start * 1_000_000), "duration": round(duration * 1_000_000)}, **extra}


def plan(start, duration, **extra):
    return {"start_s": start, "duration_s": duration, **extra}


def track(name, kind, *segments):
    return {"name": name, "type": kind, "segments": list(segments)}


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.draft = {"duration": 25_000_000, "canvas_config": {"width": 1080, "height": 1920}, "tracks": [
            track("主口播", "video", segment(0, 25)),
            track("字幕", "text", segment(0, 3), segment(5, 4)),
            track("口播原声", "audio", segment(0, 24.5)),
        ]}

    def test_plans_combined_with_draft_and_existing_interval_inputs(self):
        original = deepcopy(self.draft)
        result = timeline.analyze(self.draft,
                                  empty_shots=[{"start_sec": 1, "duration_sec": 2}],
                                  chapter_bar=[{"start_sec": 0, "duration_sec": 25}],
                                  namebar_manifest={"items": [plan(4, 2, bounds_px=[80, 1450, 820, 1580])]},
                                  icon_placements={"items": [plan(3, 1)], "pacing_summary": {"density_status": "below_minimum"}},
                                  kinetic_clips={"clips": [plan(7, 2, id="beat")],
                                                 "sfx_events": [{"beat_id": "beat", "time_s": 7.2}]},
                                  sfx_plan={"items": [plan(7.2, 0.5, beat_id="beat")]},
                                  avoid_ranges=[{"ranges": [{"start_s": 10, "end_s": 11, "label": "重拍"}]}])
        self.assertEqual(self.draft, original)
        self.assertTrue(result["ok"])
        self.assertEqual(result["duration_us"], 25_000_000)
        self.assertEqual({row["kind"] for row in result["tracks"]},
                         {"video", "subtitles", "voice", "shots", "chapter", "namebar", "icons", "kinetic", "sfx", "retake"})
        self.assertEqual([row["start_s"] for row in result["avoid_ranges"]], [1, 4, 7, 10])
        self.assertEqual({row["code"] for row in result["issues"]}, {"subtitle_safe_zone", "voice_coverage_gap", "icon_density"})
        json.dumps(result, allow_nan=False)

    def test_only_positive_overlaps_and_explicit_avoidance_block(self):
        options = {"empty_shots": [plan(1, 2)], "namebar_manifest": {"items": [plan(4, 2)]},
                   "kinetic_clips": {"clips": [plan(7, 2)]}, "avoid_ranges": [{"start_s": 9, "end_s": 10}],
                   "icon_placements": {"items": [plan(2, 1), plan(5, 1), plan(7.5, 0.5), plan(9.5, 1)]}}
        result = timeline.analyze(self.draft, **options)
        self.assertFalse(result["ok"])
        overlaps = [row for row in result["issues"] if row["code"] == "icon_avoid_overlap"]
        self.assertEqual(len(overlaps), 4)
        self.assertEqual({row["start_s"] for row in overlaps}, {2, 5, 7.5, 9.5})
        allowed = timeline.analyze(self.draft, **options, allow_draft_track_overlap=True)
        self.assertFalse(allowed["ok"])
        self.assertEqual([row["start_s"] for row in allowed["issues"] if row["severity"] == "block"], [9.5])
        adjacent = timeline.analyze(self.draft, empty_shots=[plan(1, 2)], icon_placements={"items": [plan(3, 1)]})
        self.assertTrue(adjacent["ok"])

    def test_draft_sync_review_and_managed_plan_out_of_bounds(self):
        self.draft["tracks"].extend([track("纯文字排版", "video", segment(7, 2, render_index=12000, volume=0)),
                                      track("纯文字动效音效", "audio", segment(9.3, 0.5))])
        result = timeline.analyze(self.draft, kinetic_manifest={"sfx_events": [{"time_s": 7.5}]})
        self.assertTrue(result["ok"])
        self.assertEqual({row["code"] for row in result["issues"] if row["code"].startswith("sfx_")},
                         {"sfx_cue_offset", "sfx_without_visual"})
        result = timeline.analyze(self.draft, duration_us=25_000_000,
                                  namebar_manifest={"items": [plan(24, 2), plan(25.5, 0.5)]})
        self.assertFalse(result["ok"])
        self.assertEqual({row["code"] for row in result["issues"] if row["severity"] == "block"},
                         {"episode_overrun", "track_overlap"})

    def test_icons_cannot_cover_the_caption_lane_or_a_repositioned_caption(self):
        self.draft["tracks"][1]["segments"][0]["bounds_px"] = [120, 300, 450, 500]
        result = timeline.analyze(self.draft, icon_placements={"items": [
            plan(1, 1.5), plan(4, 1.5, bounds_px=[100, 1500, 450, 1850])]})
        self.assertFalse(result["ok"])
        self.assertEqual({r["code"] for r in result["issues"] if r["severity"] == "block"},
                         {"icon_caption_overlap", "subtitle_safe_zone"})
        opposite = timeline.analyze(self.draft, icon_placements={"items": [plan(1, 1.5, corner="top_right")]})
        self.assertTrue(opposite["ok"])

    def test_theme_changes_safe_zone_and_pacing_thresholds(self):
        theme = themes.resolve("clinical-blue", overrides={"styles": {"timeline":
                               {"subtitle_top": 0.72, "maximum_quiet_gap_s": 5}}})
        options = {"namebar_manifest": {"items": [plan(9, 2, bounds_px=[80, 1250, 820, 1400])]}}
        default = timeline.analyze(self.draft, **options)
        result = timeline.analyze(self.draft, **options, theme=theme)
        self.assertTrue(result["ok"])
        self.assertNotIn("subtitle_safe_zone", {row["code"] for row in default["issues"]})
        self.assertNotIn("long_visual_gap", {row["code"] for row in default["issues"]})
        self.assertIn("subtitle_safe_zone", {row["code"] for row in result["issues"]})
        self.assertIn("long_visual_gap", {row["code"] for row in result["issues"]})
        self.assertEqual(result["subtitle_safe_rect"][1], 1382.4)

    def test_final_draft_attaches_geometry_only_to_matching_ranges(self):
        self.draft["tracks"].append(track("医生人名条", "video",
                                          segment(4, 2, render_index=11200, volume=0),
                                          segment(8, 2, render_index=11200, volume=0)))
        result = timeline.analyze(self.draft, namebar_metadata={"items": [
            plan(4, 2, bounds_px=[66, 1450, 800, 1560]),
            plan(9, 1, bounds_px=[66, 1450, 800, 1560]),
        ]})
        names = [row for row in result["tracks"] if row["kind"] == "namebar"]
        self.assertEqual(len(names), 1)
        self.assertEqual(names[0]["source"], "draft")
        self.assertEqual(names[0]["ranges"][0]["rect_basis"], "declared")
        self.assertNotIn("rect", names[0]["ranges"][1])
        problems = [row for row in result["issues"] if row["code"] == "subtitle_safe_zone"]
        self.assertEqual([row["range_ids"] for row in problems], [[names[0]["ranges"][0]["id"]]])


if __name__ == "__main__":
    unittest.main()
