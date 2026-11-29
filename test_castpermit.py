"""castpermit 单元测试：直接调用函数，全部使用内存合成数据。

运行：python -m unittest test_castpermit -v
"""

import json
import unittest

import castpermit as cp
import fixtures


def run_main(apps=None):
    sc = fixtures.main_scenario()
    return sc, cp.run(sc["zones"], sc["categories"], sc["events"],
                      apps if apps is not None else sc["applications"],
                      sc["version"])


class DecisionRulesTest(unittest.TestCase):
    def setUp(self):
        self.sc, self.result = run_main()
        self.by_id = {d["app_id"]: d for d in self.result["decisions"]}

    def test_parent_allow_grandchild_deny(self):
        # 父区 hq 许可 news（rec-park-news），孙区 north-lab 拒绝（rec-lab-deny）
        d = self.by_id["a1"]
        self.assertEqual(d["decision"], "deny")
        self.assertEqual(d["evidence"]["rule"], "deny")
        self.assertEqual(d["evidence"]["auth_id"], "rec-lab-deny")
        self.assertEqual(d["evidence"]["zone_path"], ["north-lab"])
        self.assertIsNone(d["batch"])  # 拒绝无批准批次

    def test_same_zone_specific_exception_breaks_general_deny(self):
        # rec-amy-south 与 rec-south-deny 同区且严格更具体 → 打破泛拒绝
        d = self.by_id["a2"]
        self.assertEqual(d["decision"], "allow")
        self.assertEqual(d["evidence"]["rule"], "allow")
        self.assertEqual(d["evidence"]["auth_id"], "rec-amy-south")
        self.assertEqual(d["batch"], "B2")
        self.assertEqual(d["slot"], 2)

    def test_ancestor_final_deny_priority(self):
        # 祖先 hq 的不可委托拒绝优先于 south 的同区例外 rec-amy-alert
        d = self.by_id["a6"]
        self.assertEqual(d["decision"], "deny")
        self.assertEqual(d["evidence"]["rule"], "final-deny")
        self.assertEqual(d["evidence"]["auth_id"], "rec-alert-final")
        self.assertEqual(d["evidence"]["zone_path"], ["hq", "south"])

    def test_expiry_boundary(self):
        # valid_until=4 含端点：时隙 4 仍允许，时隙 5 例外过期 → 泛拒绝生效
        self.assertEqual(self.by_id["a4"]["decision"], "allow")
        d = self.by_id["a5"]
        self.assertEqual(d["decision"], "deny")
        self.assertEqual(d["evidence"]["auth_id"], "rec-south-deny")

    def test_two_renewal_batches_same_slot_and_batch_scoped_revoke(self):
        # 时隙 3 同槽续发 B4/B5；时隙 6 撤权只撤 B4 → rec-bob-2(B5) 仍有效
        d5 = self.by_id["a7"]
        d6 = self.by_id["a8"]
        self.assertEqual((d5["decision"], d5["batch"]), ("allow", "B4"))
        self.assertEqual(d5["evidence"]["auth_id"], "rec-bob-1")
        self.assertEqual((d6["decision"], d6["batch"]), ("allow", "B5"))
        self.assertEqual(d6["evidence"]["auth_id"], "rec-bob-2")


class IntervalMergeTest(unittest.TestCase):
    def setUp(self):
        self.sc, self.result = run_main()

    def test_merge_adjacent_same_decision_same_evidence(self):
        # amy/news/south 时隙 2-4 决策与证据相同 → 合并为一个区间
        merged = [iv for iv in self.result["intervals"]
                  if iv["member"] == "amy" and iv["category"] == "news"
                  and iv["zone"] == "south" and iv["decision"] == "allow"]
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0]["start"], merged[0]["end"]), (2, 4))
        self.assertEqual(merged[0]["slots"], [2, 3, 4])
        self.assertEqual(merged[0]["app_ids"], ["a2", "a3", "a4"])
        self.assertEqual(merged[0]["batch"], "B2")

    def test_no_merge_across_decision_or_evidence_change(self):
        ivs = self.result["intervals"]
        # 时隙 4(allow) 与 5(deny) 决策不同 → 不合并
        amy = [iv for iv in ivs if iv["member"] == "amy"
               and iv["category"] == "news" and iv["zone"] == "south"]
        self.assertEqual(sorted((iv["start"], iv["end"]) for iv in amy),
                         [(2, 4), (5, 5)])
        # bob 时隙 5(B4) 与 6(B5) 同为 allow 但证据不同 → 不合并
        bob = [iv for iv in ivs if iv["member"] == "bob"]
        self.assertEqual(sorted((iv["start"], iv["end"]) for iv in bob),
                         [(5, 5), (6, 6)])
        self.assertEqual({iv["batch"] for iv in bob}, {"B4", "B5"})

    def test_intervals_match_per_slot_reference(self):
        # 逐时隙小参考：每个申请独立重放，与区间展开逐点对照
        expanded = {}
        for iv in self.result["intervals"]:
            for s in iv["slots"]:
                key = (iv["member"], iv["category"], iv["zone"], s)
                self.assertNotIn(key, expanded)  # 区间互不重叠
                expanded[key] = (iv["decision"], iv["evidence"], iv["batch"])
        for app in self.sc["applications"]:
            ref = cp.evaluate_application(
                self.sc["zones"], self.sc["categories"], self.sc["events"],
                app, self.sc["version"])
            key = (app["member"], app["category"], app["zone"], app["slot"])
            self.assertIn(key, expanded)
            self.assertEqual(expanded[key],
                             (ref["decision"], ref["evidence"], ref["batch"]))

    def test_intervals_are_maximal(self):
        # 同组键的区间不得相邻（否则应已合并）
        groups = {}
        for iv in self.result["intervals"]:
            key = (iv["member"], iv["category"], iv["zone"], iv["decision"],
                   json.dumps(iv["evidence"], sort_keys=True))
            groups.setdefault(key, []).append((iv["start"], iv["end"]))
        for spans in groups.values():
            spans.sort()
            for (_, end), (nxt, _) in zip(spans, spans[1:]):
                self.assertGreater(nxt, end + 1)


class SnapshotVersionTest(unittest.TestCase):
    def test_backfill_only_affects_new_snapshot(self):
        sc = fixtures.backfill_scenario()
        args = (sc["zones"], sc["categories"])
        apps = sc["applications"]
        early_events = [e for e in sc["events"] if e["recorded"] <= 1]

        # 历史版本 1：补录事件尚未存在
        before = cp.run(*args, early_events, apps, version=1)
        # 补录录入后，历史版本 1 重放字节级不变
        after_v1 = cp.run(*args, sc["events"], apps, version=1)
        self.assertEqual(cp.canonical_json(before), cp.canonical_json(after_v1))

        # 新快照版本 2：晚到补录生效，cy 由拒绝变为允许
        after_v2 = cp.run(*args, sc["events"], apps, version=2)
        v1 = {d["app_id"]: d for d in after_v1["decisions"]}
        v2 = {d["app_id"]: d for d in after_v2["decisions"]}
        self.assertEqual(v1["p1"]["decision"], "deny")
        self.assertEqual(v1["p1"]["evidence"]["auth_id"], "rec-south-deny")
        self.assertEqual(v2["p1"]["decision"], "allow")
        self.assertEqual(v2["p1"]["evidence"]["auth_id"], "rec-cy-south")
        self.assertEqual(v2["p1"]["batch"], "K2")
        # 无同区例外的 dan 在两个版本均被泛拒绝
        self.assertEqual(v1["p2"]["decision"], "deny")
        self.assertEqual(v2["p2"]["decision"], "deny")

    def test_default_deny(self):
        sc = fixtures.backfill_scenario()
        result = cp.run(sc["zones"], sc["categories"], sc["events"],
                        sc["applications"], version=2)
        d = {x["app_id"]: x for x in result["decisions"]}["p3"]
        self.assertEqual(d["decision"], "deny")
        self.assertEqual(d["evidence"]["rule"], "default-deny")
        self.assertIsNone(d["evidence"]["auth_id"])
        self.assertEqual(d["evidence"]["zone_path"], ["hq"])


class DeterminismTest(unittest.TestCase):
    def test_application_order_byte_identical(self):
        sc = fixtures.main_scenario()
        apps = sc["applications"]
        base = cp.run(sc["zones"], sc["categories"], sc["events"],
                      apps, sc["version"])
        base_bytes = cp.canonical_json(base)
        shuffled = [list(reversed(apps)), apps[3:] + apps[:3],
                    sorted(apps, key=lambda a: a["app_id"], reverse=True)]
        for perm in shuffled:
            out = cp.run(sc["zones"], sc["categories"], sc["events"],
                         perm, sc["version"])
            self.assertEqual(cp.canonical_json(out), base_bytes)

    def test_limits_enforced(self):
        sc = fixtures.main_scenario()
        with self.assertRaises(ValueError):
            cp.run(sc["zones"], sc["categories"], sc["events"],
                   sc["applications"] * 2, sc["version"])  # 16 > 8 申请
        with self.assertRaises(ValueError):
            cp.run(sc["zones"], sc["categories"], sc["events"] * 3,
                   sc["applications"], sc["version"])       # 27 > 24 事件


if __name__ == "__main__":
    unittest.main()
