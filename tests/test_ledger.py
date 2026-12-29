"""离线小样本手算检查。合成价格仅用于单测，不能用于历史研究。"""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ledger import simulate, summarize, red_windows, episodes, RED_FIELDS, EPISODE_FIELDS


def quotes(lights):
    idx = ["20231229", *pd.bdate_range("20240102", periods=len(lights) - 1).strftime("%Y%m%d")]
    df = pd.DataFrame({"light": list(lights), "score": 0.0}, index=idx)
    for leg in ("s", "b"):
        for col, value in (("open", 100), ("close", 100), ("limit_up", 110),
                           ("limit_down", 90), ("volume", 1000), ("cum_adj_factor", 1)):
            df[leg + "_" + col] = float(value)
    return df


class TestLedger(unittest.TestCase):
    def test_left_censoring(self):
        b=simulate(quotes("红黄红"+"红"*11))
        self.assertEqual(red_windows(b).status.tolist(),["误报","重叠剔除"])
        strict=red_windows(b,prior_light="红")
        self.assertEqual(strict.signal_date.tolist(),["20240103"])
        self.assertEqual(strict.status.tolist(),["误报"])
        self.assertEqual(b.iloc[0].target,0)

    def test_overnight_belongs_to_old_position(self):
        d = quotes("绿红绿绿")
        d.loc["20240102", "s_close"] = 96
        d.loc["20240103", ["s_open", "s_close", "b_open", "b_close"]] = [94, 92, 102, 106]
        d.loc["20240104", ["s_open", "s_close", "b_open", "b_close"]] = [95, 100, 108, 105]
        t = simulate(d, bps=0)
        self.assertAlmostEqual(t.iloc[0].nav, .96)
        self.assertAlmostEqual(t.iloc[1].open_nav, .94)
        self.assertAlmostEqual(t.iloc[1].nav, .94 * 106 / 102)
        self.assertAlmostEqual(t.iloc[2].nav, .94 * 108 / 102 * 100 / 95)
        self.assertEqual(t.signal_date.tolist(), ["20231229", "20240102", "20240103"])
        self.assertEqual(t.target.tolist(), [1, 0, 1])
        self.assertEqual(simulate(d, delay=2).target.tolist(), [1, 1, 0])
        self.assertAlmostEqual(summarize(t, "20240102", "20240102")["mdd"], -.04)
        self.assertEqual(summarize(t, "2024-01-03", "2024-01-04")["mdd"], 0)

    def test_fees_fully_funded_and_captured_at_both_ends(self):
        d = quotes("红绿绿")
        t = simulate(d)
        ratio = (1 - .001) / (1 + .001)
        self.assertAlmostEqual(t.iloc[0].sold, 1)
        self.assertAlmostEqual(t.iloc[0].bought, ratio)
        self.assertAlmostEqual(t.iloc[0].turnover, (1 + ratio) / 2)
        self.assertAlmostEqual(t.iloc[-1].nav, ratio ** 2)
        e = episodes(t).iloc[0]
        self.assertEqual(e.status, "已恢复")
        self.assertEqual(e.days, 1)
        self.assertAlmostEqual(e.strategy, ratio ** 2 - 1)
        self.assertAlmostEqual(e.missed, 1 - ratio ** 2)
        self.assertAlmostEqual(e.turnover, 1 + ratio)
        self.assertAlmostEqual(t.fee.sum(), 1 - ratio ** 2)

    def test_exact_half_and_drift(self):
        d = quotes("黄黄黄红红黄绿绿")
        d.loc["20240102", "s_close"] = 108
        d.loc["20240103", ["s_open", "s_close"]] = 108
        t = simulate(d)
        self.assertAlmostEqual(t.iloc[0].s_after, .5)
        self.assertAlmostEqual(t.iloc[1].s_after, 108 / 208)
        self.assertFalse(t.iloc[1].trade)
        self.assertEqual(t.trade.sum(), 4)
        self.assertLess(abs(t.iloc[-2].s_after - .5), 1e-12)
        np.testing.assert_allclose(t.open_nav - t.fee, t.after_nav)
        np.testing.assert_allclose(t.sold - t.bought, t.fee, atol=1e-15)
        self.assertTrue((t.s_weight.between(0, 1)).all())

    def test_static_controls_and_adjustment(self):
        d = quotes("红黄绿")
        d.loc["20240102":, ["s_open", "s_close", "s_limit_down", "s_limit_up"]] = [50, 52, 45, 55]
        d.loc["20240102":, "s_cum_adj_factor"] = 2
        d.loc["20240103", "b_close"] = 98
        hold = simulate(d, "hold")
        half = simulate(d, "half")
        np.testing.assert_allclose(hold.nav, [1.04, 1.04])
        np.testing.assert_allclose(hold.nav, simulate(d).base_nav)
        np.testing.assert_allclose(half.nav, [1.02, 1.01])
        self.assertAlmostEqual(half.iloc[-1].s_weight, 104 / 202)
        self.assertEqual(hold.trade.sum() + half.trade.sum(), 0)
        self.assertFalse(simulate(d).blocked.any())

    def test_one_leg_blocked_holds_both_and_retries(self):
        d = quotes("红红灰红绿绿绿")
        d.loc["20240102", "s_open"] = 90
        d.loc["20240103", "b_open"] = 110
        d.loc["20240108", "b_volume"] = 0
        t = simulate(d)
        self.assertEqual(t.blocked.tolist(), [True, True, False, False, True, False])
        self.assertEqual(t.target.tolist(), [1, 1, 1, 0, 0, 1])
        self.assertEqual(t.loc[t.blocked].fee.sum(), 0)
        self.assertEqual(t.loc[t.blocked].turnover.sum(), 0)
        e = red_windows(t)
        self.assertEqual(len(e), 1)
        self.assertEqual(e.iloc[0].start, "20240105")
        self.assertEqual(e.iloc[0].blocked, 2)
        self.assertEqual(e.iloc[0].status, "待观察")
        self.assertEqual(episodes(t).iloc[0].end, "20240109")

    def test_new_target_replaces_blocked_signal(self):
        d = quotes("红黄黄绿")
        d.loc["20240102", "b_open"] = 110
        t = simulate(d)
        self.assertEqual(t.target.tolist(), [1, .5, .5])
        self.assertEqual(red_windows(t).iloc[0].status, "受阻撤销")
        self.assertEqual(episodes(t).iloc[0].status, "未恢复")
        self.assertEqual(episodes(t).iloc[0].days, 2)

    def test_nonoverlap_right_censoring_and_exact_threshold(self):
        d = quotes("红绿红" + "绿" * 7 + "红" + "绿" * 10 + "红")
        d.loc[d.index[10], "s_close"] = 94
        w = red_windows(simulate(d))
        self.assertEqual(w.status.tolist(), ["命中", "重叠剔除", "误报", "待观察"])
        self.assertEqual(w.days.tolist(), [10, 0, 10, 0])
        self.assertEqual(w.iloc[0].end, d.index[10])
        self.assertAlmostEqual(w.iloc[0].worst, -.06)
        self.assertEqual(w.iloc[2].start, d.index[11])
        self.assertGreater(w.iloc[2].missed, 0)
        self.assertEqual(w.iloc[-1].signal_date, d.index[-1])

    def test_prefix_and_empty_tables(self):
        d = quotes("绿" * 4 + "红" * 5 + "绿" * 8)
        t = simulate(d)
        short = simulate(d.iloc[:7])
        pd.testing.assert_frame_equal(t.iloc[:len(short)], short)
        self.assertEqual(red_windows(short).iloc[0].status, "待观察")
        self.assertEqual(episodes(short).iloc[0].status, "未恢复")
        self.assertEqual(red_windows(t).iloc[0].status, "误报")
        nothing = simulate(d.iloc[:4])
        self.assertEqual(red_windows(nothing).columns.tolist(), RED_FIELDS)
        self.assertEqual(episodes(nothing).columns.tolist(), EPISODE_FIELDS)
        self.assertTrue(red_windows(nothing).empty and episodes(nothing).empty)

    def test_reject_invalid_signals_and_quotes(self):
        d = quotes("绿红绿")
        for kw in ({"delay": 0}, {"bps": -1}, {"rule": "oracle"}):
            with self.assertRaises(ValueError):
                simulate(d, **kw)
        for col, value in (("s_close", 0), ("b_open", np.nan), ("light", ""), ("b_volume", -1)):
            bad = d.copy()
            bad.loc["20240102", col] = value
            with self.assertRaises(ValueError):
                simulate(bad)
        with self.assertRaises(ValueError):
            simulate(d.iloc[::-1])


if __name__ == "__main__":
    unittest.main()
