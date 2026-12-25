import json
import unittest

from ai_studio.core.asset_tasks.dag import plan_asset_dag


def project(shots=None, requirements=None):
    return {
        "production": {
            "enabled": True,
            "asset_tasks": {"enabled": True, "requirements": requirements or []},
            "workflows": {
                "still": {"path": "workflows/still.json", "version": "1", "sha256": "a" * 64,
                          "bindings": {"prompt": {"node": "1", "input": "text"}},
                          "output": {"node": "2", "key": "images", "media_type": "image"}},
            },
        },
        "shots": [{"shot_id": 1}] if shots is None else shots,
    }


def authored(kind, asset_id, variant=None, **fields):
    return {"kind": kind, "asset_id": asset_id, "variant": variant or {}, **fields}


class AssetDagTests(unittest.TestCase):
    def test_legacy_has_no_task_plan(self):
        for p in ({}, {"production": {"enabled": True}},
                  {"production": {"enabled": True, "asset_tasks": {"enabled": False}}},
                  {"production": False}):
            result = plan_asset_dag(p)
            self.assertEqual(result["status"], "disabled")
            self.assertFalse(result["enabled"])
            self.assertEqual(result["tasks"], [])

    def test_reuses_exact_reference_without_inventing_unused_views(self):
        p = project([{"shot_id": n, "cast": ["hero"], "scene_id": "studio",
                      "production": {"assets": {"characters": {"hero": {"view": "Front"}}}}}
                     for n in range(8, 0, -1)])
        full = plan_asset_dag(p)
        self.assertEqual(full["status"], "ready")
        self.assertEqual(len(full["tasks"]), 2)
        hero = next(t for t in full["tasks"] if t["asset_id"] == "hero")
        self.assertRegex(hero["task_id"], r"^[0-9a-f]{64}$")
        self.assertEqual(hero["variant"], {"view": "front"})
        self.assertEqual(hero["required_by"], list(range(1, 9)))
        self.assertEqual(hero["affected_shots"], list(range(1, 9)))
        self.assertTrue(all(row["reference_task_ids"] == row["task_ids"] for row in full["shot_requirements"]))
        p["shots"].reverse()
        self.assertEqual(plan_asset_dag(p), full)
        p["shots"].append({"shot_id": 9, "cast": ["hero"], "production": {"assets": {"camera_angle": "front"}}})
        higher_usage = plan_asset_dag(p)
        self.assertEqual(next(t for t in higher_usage["tasks"] if t["asset_id"] == "hero")["fingerprint"],
                         hero["fingerprint"])
        self.assertEqual(sorted(row["shot_id"] for row in higher_usage["shot_requirements"]), list(range(1, 10)))
        json.dumps(higher_usage, allow_nan=False)

    def test_transitive_fingerprint_and_affected_shots(self):
        base = authored("character", "hero", {"view": "front"}, prompt="hero", workflow="still")
        style = authored("style", "palette", {"version": "a"}, depends_on=[
            authored("character", "hero", {"view": "front"})])
        prop = authored("prop", "key", {"state": "open"}, required_by=[1], depends_on=[
            authored("style", "palette", {"version": "a"})])
        unrelated = authored("scene", "train", required_by=[2])
        p = project([{"shot_id": 2}, {"shot_id": 1}], [prop, unrelated, style, base])
        first = plan_asset_dag(p)
        self.assertEqual(first["status"], "ready", first)
        lookup = {t["asset_id"]: t for t in first["tasks"]}
        ids = [t["asset_id"] for t in first["tasks"]]
        self.assertLess(ids.index("hero"), ids.index("palette"))
        self.assertLess(ids.index("palette"), ids.index("key"))
        self.assertEqual(lookup["hero"]["affected_shots"], [1])
        self.assertEqual(lookup["hero"]["required_by"], [])
        self.assertEqual(lookup["hero"]["workflow_sha256"], "a" * 64)
        self.assertEqual(lookup["key"]["dependencies"], [lookup["palette"]["task_id"]])
        p["production"]["workflows"]["still"]["sha256"] = "b" * 64
        latest = {t["asset_id"]: t for t in plan_asset_dag(p)["tasks"]}
        for asset in ("hero", "palette", "key", "train"):
            self.assertEqual(latest[asset]["task_id"], lookup[asset]["task_id"])
            self.assertEqual(latest[asset]["fingerprint"] == lookup[asset]["fingerprint"], asset == "train")

    def test_explicit_duplicate_merges_usage_but_conflicts_block(self):
        entry = authored("character", "hero", {"view": "Front"}, prompt="defined")
        p = project([{"shot_id": 2}, {"shot_id": 1}], [{**entry, "required_by": [2]}, {**entry, "required_by": [1]}])
        result = plan_asset_dag(p)
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(len(result["tasks"]), 1)
        self.assertEqual(result["tasks"][0]["required_by"], [1, 2])
        p["production"]["asset_tasks"]["requirements"][0]["prompt"] = "different"
        self.assertEqual(plan_asset_dag(p)["status"], "blocked")

    def test_unknown_dependencies_cycles_and_invalid_workflows_block(self):
        a = authored("character", "a")
        b = authored("character", "b")
        variants = [
            [{**a, "depends_on": [b]}],
            [{**a, "depends_on": [b]}, {**b, "depends_on": [a]}],
            [{**a, "depends_on": [a]}],
            [{**a, "required_by": [99]}],
            [{**a, "workflow": "unknown"}],
            [{**a, "variant": {"camera": "typo"}}],
        ]
        for requirement in variants:
            with self.subTest(requirement=requirement):
                result = plan_asset_dag(project(requirements=requirement))
                self.assertEqual(result["status"], "blocked")
                self.assertTrue(result["enabled"])
                self.assertTrue(result["blocked_reasons"])
                self.assertEqual(result["tasks"], [])

    def test_exact_authored_continuity_wardrobe_prop_and_style_requirements(self):
        p = project([{"shot_id": 1, "cast": ["hero"], "scene_id": "hall",
                      "production": {
                          "continuity": {"group": "arrival"},
                          "asset_tasks": {"props": [{"asset_id": "cane", "variant": {"state": "closed"}}],
                                          "styles": [{"asset_id": "watercolor", "variant": {"version": "final"}}]},
                      }}])
        p["production"]["continuity"] = {"groups": {"arrival": {
            "reference_slots": [
                {"asset_id": "hero", "role": "wardrobe", "outfit": "Raincoat", "view": "Side"},
                {"asset_id": "hall", "role": "scene", "view": "Wide"}],
            "props": {"door": "Unlatched"},
        }}}
        result = plan_asset_dag(p)
        self.assertEqual(result["status"], "ready", result)
        tasks = {task["asset_id"]: task for task in result["tasks"]}
        self.assertEqual(sorted(tasks), ["cane", "door", "hall", "hero", "watercolor"])
        self.assertEqual((tasks["hero"]["kind"], tasks["hero"]["variant"]),
                         ("wardrobe", {"outfit": "raincoat", "view": "side"}))
        self.assertEqual(tasks["door"]["variant"], {"state": "unlatched"})
        self.assertEqual(result["shot_requirements"][0]["reference_task_ids"],
                         sorted(tasks[a]["task_id"] for a in ("hero", "hall")))

    def test_source_only_repair_and_priority(self):
        p = project([
            {"shot_id": 1, "cast": ["do_not_bind"], "production": {"assets": {
                "reference_slots": [], "repair": {"source": "s.png", "mask": "m.png"}}}},
            {"shot_id": 2, "cast": ["hero"]}, {"shot_id": 3, "cast": ["hero"]},
        ], [authored("style", "independent")])
        result = plan_asset_dag(p)
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(result["tasks"][0]["asset_id"], "hero")
        self.assertEqual(result["shot_requirements"][0]["task_ids"], [])
        self.assertNotIn("do_not_bind", [t["asset_id"] for t in result["tasks"]])

    def test_one_shot_variant_change_does_not_invalidate_reusable_tasks(self):
        p = project([
            {"shot_id": 1, "cast": ["hero"], "production": {"assets": {"camera_angle": "front"}}},
            {"shot_id": 2, "cast": ["hero"], "production": {"assets": {"camera_angle": "front"}}},
            {"shot_id": 3, "scene_id": "park"},
        ])
        snapshot = json.dumps(p, sort_keys=True)
        baseline = plan_asset_dag(p)
        self.assertEqual(json.dumps(p, sort_keys=True), snapshot)
        by_asset = {t["asset_id"]: t for t in baseline["tasks"]}
        p["shots"][1]["production"]["assets"]["camera_angle"] = "right"
        changed = plan_asset_dag(p)
        self.assertEqual(changed["status"], "ready", changed)
        by_variant = {(t["asset_id"], t["variant"].get("view")): t for t in changed["tasks"]}
        self.assertEqual(by_variant["hero", "front"]["fingerprint"], by_asset["hero"]["fingerprint"])
        self.assertEqual(by_variant["park", None]["fingerprint"], by_asset["park"]["fingerprint"])
        self.assertEqual(by_variant["hero", "front"]["affected_shots"], [1])
        self.assertEqual(by_variant["hero", "right"]["affected_shots"], [2])
        self.assertEqual(by_variant["park", None]["affected_shots"], [3])

    def test_reference_slots_use_authored_view_not_camera_angle(self):
        p = project([{"shot_id": 4, "cast": ["hero"], "scene_id": "roof", "production": {
            "assets": {"camera_angle": "rear", "reference_slots": [
                {"role": "identity", "asset_id": "hero", "view": "front"},
                {"role": "scene", "asset_id": "roof", "view": "wide"},
            ]}
        }}])
        result = plan_asset_dag(p)
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual({t["asset_id"]: t["variant"] for t in result["tasks"]},
                         {"hero": {"view": "front"}, "roof": {"view": "wide"}})

    def test_attempt_budget_is_opt_in_policy_not_asset_identity(self):
        p = project([{"shot_id": 1, "cast": ["hero"]}])
        default = plan_asset_dag(p)
        self.assertEqual(default["max_attempts"], 3)
        config = p["production"]["asset_tasks"]
        for value in (1, 2, 5):
            config["max_attempts"] = value
            changed = plan_asset_dag(p)
            self.assertEqual(changed["status"], "ready", changed)
            self.assertEqual(changed["max_attempts"], value)
            self.assertEqual(changed["tasks"], default["tasks"])
        for value in (0, 6, -1, True, False, 2.0, "3", None):
            config["max_attempts"] = value
            blocked = plan_asset_dag(p)
            self.assertEqual(blocked["status"], "blocked", blocked)
            self.assertFalse(blocked["tasks"])
        config["enabled"] = False
        self.assertNotIn("max_attempts", plan_asset_dag(p))

    def test_task_identity_matches_durable_ledger_constraints(self):
        for asset_id in ("cup:front", "a/b", chr(92) + "a", "人" * 129):
            with self.subTest(asset_id=asset_id):
                result = plan_asset_dag(project(requirements=[authored("character", asset_id)]))
                self.assertEqual(result["status"], "blocked", result)
        for view in ("a" * 129, "ß" * 65):
            with self.subTest(view=view):
                result = plan_asset_dag(project(requirements=[authored("character", "hero", {"view": view})]))
                self.assertEqual(result["status"], "blocked", result)
        p = project([{"shot_id": 1, "cast": ["主人公·小雨"], "production": {
            "assets": {"characters": {"主人公·小雨": {"view": "SS" * 64}}}
        }}], [authored("prop", "青花瓷杯", {"state": "满"}, required_by=[1])])
        result = plan_asset_dag(p)
        self.assertEqual(result["status"], "ready", result)
        from ai_studio.core.asset_tasks.ledger.lifecycle import task_record
        for task in result["tasks"]:
            self.assertEqual(task_record(task)["asset_id"], task["asset_id"])

    def test_invalid_opt_in_fails_closed(self):
        for raw in (None, True, {"enabled": "true"}, {"enabled": True, "made_up": 1}):
            p = project()
            p["production"]["asset_tasks"] = raw
            result = plan_asset_dag(p)
            self.assertEqual(result["status"], "blocked")
            self.assertTrue(result["enabled"])
        p = project()
        p["production"]["enabled"] = False
        self.assertEqual(plan_asset_dag(p)["status"], "blocked")
        p = project([{"shot_id": 1}, {"shot_id": 1}])
        self.assertEqual(plan_asset_dag(p)["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
