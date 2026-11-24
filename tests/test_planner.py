import unittest

from duco.agent import Skill
from duco.planner import Planner


class TestPlanner(unittest.TestCase):
    def setUp(self):
        self.p = Planner()

    def test_initial_plan_covers_all_goals(self):
        plan = self.p.make_plan()
        self.assertEqual(plan.version, 1)
        self.assertIn("optimize", plan.steps)
        self.assertIn("generate_outputs", plan.steps)

    def test_refine_skips_letters_when_not_requested(self):
        plan = self.p.make_plan()
        msg = self.p.refine(plan, {"intents": {"coordination_order": True, "out_of_pocket": True, "preauth_letters": False}})
        self.assertFalse(plan.components["letters"])
        self.assertEqual(plan.version, 2)
        self.assertIn("letters not requested", msg)

    def test_unclear_request_keeps_full_plan(self):
        plan = self.p.make_plan()
        self.assertIsNone(self.p.refine(plan, {"intents": {"coordination_order": False, "out_of_pocket": False, "preauth_letters": False}}))
        self.assertTrue(plan.components["letters"])

    def test_select_prefers_unblocking_skill_and_penalises_failures(self):
        a = Skill("a", set(), {"x"}, lambda s: None, 50)
        b = Skill("b", set(), {"y"}, lambda s: None, 50)
        c = Skill("c", {"x"}, {"z"}, lambda s: None, 10)
        plan = self.p.make_plan()
        plan.steps = {k: plan.steps["read_query"] for k in "abc"}
        skill, why = self.p.select([a, b], [a, b, c], {}, plan, {})
        self.assertEqual(skill.name, "a")                        # 'a' unblocks 'c'
        self.assertIn("unblocks 1", why)
        skill, _ = self.p.select([a, b], [a, b, c], {}, plan, {"a": 2})
        self.assertEqual(skill.name, "b")                        # failures push 'a' down

    def test_initial_strategy_from_quality(self):
        self.assertEqual(self.p.initial_strategy({"sharpness": 9, "contrast": 40, "min_side": 1300, "width": 1, "height": 1})[0], 0)
        self.assertEqual(self.p.initial_strategy({"sharpness": 9, "contrast": 40, "min_side": 700, "width": 1, "height": 1})[0], 1)
        self.assertEqual(self.p.initial_strategy({"sharpness": 1.5, "contrast": 40, "min_side": 1300, "width": 1, "height": 1})[0], 2)

    def test_next_strategy_depends_on_failure_profile_and_never_repeats(self):
        arith = [{"msg": "line items sum to 1 but printed total is 2", "retry": True}]
        struct = [{"msg": "no invoice line items parsed", "retry": True}]
        self.assertEqual(self.p.next_strategy(arith, {0})[0], 1)
        self.assertEqual(self.p.next_strategy(struct, {0})[0], 2)
        self.assertIsNone(self.p.next_strategy(arith, {0, 1, 2, 3})[0])

    def test_attempt_scoring(self):
        self.assertEqual(self.p.score_attempt([]), 100)
        self.assertLess(self.p.score_attempt([{"severity": "error"}]), self.p.score_attempt([{"severity": "warn"}]))


if __name__ == "__main__":
    unittest.main()
