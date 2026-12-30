"""Synthetic tests for browser navigation, draft inference and active probing."""

import unittest
from dataclasses import replace

from guihorizon.browser_skills import (
    RULES,
    Demonstration,
    Grid,
    Learner,
    distill,
    navigate,
    recommend,
)


def table(rows, filled=()):
    text = "\n".join(["展台", "当前　" + (" → ".join(filled) or "无"), *rows])
    grid = Grid.from_screen(text, [*rows, "复核"])
    if grid is None:
        raise AssertionError("Invalid test fixture")
    return grid


class NavigationTests(unittest.TestCase):
    def test_entire_book_with_bound_slots_and_shuffled_controls(self):
        self.assertEqual(len(RULES), 38)
        self.assertEqual(len({r[:3] for r in RULES}), 38)
        self.assertEqual(sum(r.action == "工作台" for r in RULES), 31)
        slots = {"$ticket": "F00D", "$app": "展厅"}
        for rule in RULES:
            with self.subTest(rule=rule):
                self.assertGreaterEqual(rule.support, 10)
                title = rule.title
                if title == "工单":
                    title += " F00D"
                if title.endswith("·"):
                    title += "详情"
                previous = slots.get(rule.previous, rule.previous)
                menu = ["其他"] + [slots.get(s, s) for s in reversed(rule.menu)]
                index = navigate(title, previous, menu, ticket="F00D", app="展厅")
                self.assertEqual(index, menu.index(slots.get(rule.action, rule.action)))

    def test_abstain_on_ambiguity_and_unsafe_bindings(self):
        for menu, app in [
            (["工单箱", "展厅", "展厅"], "展厅"),
            (["工单箱", "展厅", "提交变更"], "展厅"),
            (["工单箱", "展厅"], None),
            (["工单箱", "提交变更"], "提交变更"),
            (["工单箱", "$app"], None),
        ]:
            self.assertIsNone(navigate("事务中心", "返回事务中心", menu, app=app))
        self.assertIsNone(navigate("地图", "无", ["工作台", "结束任务", "返回列表"]))

    def test_distillation_veto_and_support(self):
        d = Demonstration("地图", "复制整条", ("工作台", "结束任务", "返回列表"), 0)
        self.assertFalse(distill([d] * 9))
        rules = distill([d] * 10)
        self.assertEqual(rules[0].support, 10)
        self.assertEqual(navigate(d.title, d.previous, d.buttons, rules=rules), 0)
        for other in (1, 2):
            self.assertFalse(distill([d] * 10 + [d._replace(chosen=other)]))


class BrowserProgramTests(unittest.TestCase):
    def test_parser_rejects_ambiguous_or_inconsistent_evidence(self):
        rows = ["甲　红　关", "乙　蓝　开"]
        text = "\n".join(["展台", "当前　甲", *rows])
        self.assertIsNone(Grid.from_screen(text, [*rows, "复核"]))
        text = text.replace("当前　甲", "当前　乙")
        self.assertIsNone(Grid.from_screen(text, [*rows, "复核", "复核"]))
        self.assertIsNone(Grid.from_screen(text, [rows[0], "复核"]))
        self.assertEqual(table(rows, ("乙",)).cells, (("红", "蓝"),))

    def test_order_and_selection_grammar(self):
        grid = table(["甲　9秒", "乙　12秒", "丙　3秒"])
        self.assertEqual(grid.evaluate(("order", 0, False), "升序"), ("丙", "甲", "乙"))
        self.assertFalse(list(table(["甲　9秒", "乙　9秒"]).candidates("升序")))
        grid = table(["位1　空", "位2　忙", "位3　空", "位4　空"])
        goal = "选最早连续2位空位"
        program = ("take", 1, "空", False, True)
        self.assertIn(program, grid.candidates(goal))
        self.assertEqual(grid.evaluate(program, goal), ("位3", "位4"))
        self.assertIsNone(grid.evaluate(program, goal.replace("2", "3")))
        self.assertEqual(grid.context_key(goal), grid.context_key(goal.replace("2", "3")))

    def test_failed_drafts_filter_and_split_the_pool(self):
        grid = table(["甲　蓝　方", "乙　红　方", "丙　蓝　圆"], ("甲",))
        goal = "挑选展品"
        learner = Learner()
        self.assertEqual(learner.alternatives(grid, goal), [])
        learner.observe(grid, goal, False)
        pool = learner.survivors(grid.context_key(goal))
        self.assertTrue(pool)
        self.assertTrue(all(grid.evaluate(p, goal) != grid.filled for p in pool))
        all_drafts = [grid.evaluate(p, goal) for p in pool]
        scores = sorted(abs(len(pool) - 2 * all_drafts.count(d)) for d in set(all_drafts) if d)
        probes = learner.alternatives(grid, goal)
        self.assertEqual([p.imbalance for p in probes], scores[:4])
        self.assertEqual(len(probes), len({p.draft for p in probes}))
        self.assertTrue(all(not p.prior_probes for p in probes))
        repeat = learner.alternatives(grid, goal, limit=20)
        self.assertTrue(any(p.prior_probes for p in repeat))
        self.assertTrue(all(grid.evaluate(p, goal) == q.draft for q in repeat for p in q.programs))
        passive = Learner(passive=True)
        passive.observe(grid, goal, False)
        self.assertFalse(passive.alternatives(grid, goal))
        self.assertFalse(passive.survivors(grid.context_key(goal)))

    def test_cross_page_admission_and_withdrawal(self):
        first = table(["甲　蓝", "乙　红"], ("甲",))
        second = table(["丙　红", "丁　蓝"], ("丁",))
        unseen = table(["戊　红", "己　蓝"])
        goal = "蓝色展品"
        learner = Learner()
        for _ in range(2):
            learner.observe(first, goal, True)
        self.assertFalse(learner.publish())
        learner.observe(second, goal, True)
        self.assertEqual(recommend(learner.publish(), unseen, goal), ("己",))
        self.assertIsNone(recommend(learner.publish(), unseen, "红色展品"))
        learner.observe(replace(unseen, filled=("己",)), goal, False)
        self.assertFalse(learner.publish())

    def test_abstain_when_survivors_disagree(self):
        grid = table(["甲　蓝　方", "乙　红　圆"])
        goal = "挑选展品"
        programs = (("match", 0, "蓝"), ("match", 1, "圆"))
        self.assertIsNone(recommend({grid.context_key(goal): programs}, grid, goal))
        self.assertIsNone(recommend({grid.context_key(goal): (("match", 0, "绿"),)}, grid, goal))


if __name__ == "__main__":
    unittest.main()
