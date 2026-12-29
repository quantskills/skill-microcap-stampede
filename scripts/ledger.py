"""双 ETF 无杠杆切换账本。输入收盘信号，输出实际成交和扣费路径。

日期均为 YYYYMMDD，金额单位为初始组合净值，比例和收益用小数。
只做历史重放，不连接券商。策略和事件口径见 references/freeze.md。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ANCHOR = "20231229"
TARGETS = {"绿": 1.0, "黄": 0.5, "红": 0.0}
ETF_FIELDS = ("open", "close", "limit_up", "limit_down", "volume", "cum_adj_factor")
RED_FIELDS = [
    "signal_date", "start", "end", "days", "blocked", "status",
    "worst", "strategy", "baseline", "excess", "missed",
]
EPISODE_FIELDS = [
    "start", "end", "days", "status", "strategy", "baseline", "excess",
    "saved", "missed", "turnover",
]


def _prepare(df, delay):
    """只校验实际用到的价格。预热期内 ETF 尚未上市的空值无需填补。"""
    if not df.index.is_unique or not df.index.is_monotonic_increasing:
        raise ValueError("请按交易日升序提供唯一索引")
    if not all(isinstance(d, str) and len(d) == 8 and d.isdigit() for d in df.index):
        raise ValueError("交易日索引应为 YYYYMMDD 字符串")
    if ANCHOR not in df.index or df.index[-1] < "20240102":
        raise ValueError("账本至少需要 20231229 收盘和一个样本外交易日")
    data = df.loc[ANCHOR:]
    if data.index[1] != "20240102":
        raise ValueError("缺少留出期首日 20240102")
    fields = [side + "_" + f for side in ("s", "b") for f in ETF_FIELDS]
    absent = sorted(set(fields + ["light", "score"]) - set(data.columns))
    if absent:
        raise ValueError("账本缺列 " + ", ".join(absent))
    lights = data["light"]
    if not lights.isin([*TARGETS, "灰"]).all():
        raise ValueError("灯号只能为红、黄、绿、灰")
    price = data[fields].apply(pd.to_numeric, errors="coerce")
    for col in fields:
        series = price[col] if col.endswith(("_close", "_factor")) else price[col].iloc[1:]
        bad = ~np.isfinite(series) | (series < 0 if col.endswith("_volume") else series <= 0)
        if bad.any():
            raise ValueError(f"{bad[bad].index[0]} 的 {col} 无法用于 ETF 账本")
    for side in ("s", "b"):
        low = price[f"{side}_limit_down"].iloc[1:]
        high = price[f"{side}_limit_up"].iloc[1:]
        if (low >= high).any():
            raise ValueError(f"{side} 的涨跌停价异常")
        # 使用同日原价 × 累计复权因子，只取相邻比率，不以未来价格定仓。
        adj = price[f"{side}_cum_adj_factor"]
        prev = (price[f"{side}_close"] * adj).shift(1)
        price[f"{side}_night"] = price[f"{side}_open"] * adj / prev
        price[f"{side}_day"] = price[f"{side}_close"] / price[f"{side}_open"]
    price["light"] = lights
    price["score"] = data["score"]
    # 从统一的初始仓位出发，增加执行延迟时不追溯更早的预热指令。
    price["signal_date"] = data.index.to_series().shift(delay, fill_value="")
    price["signal_light"] = lights.shift(delay, fill_value="")
    return price.iloc[1:]


def _stop_reason(row, sell_small):
    """开盘价格按原价比对。零成交意味着当日没有成交机会。"""
    sell, buy = ("s", "b") if sell_small else ("b", "s")
    reasons = []
    for leg in (sell, buy):
        if row[leg + "_volume"] == 0:
            reasons.append(leg + "无成交")
    if row[sell + "_open"] <= row[sell + "_limit_down"] + 1e-9:
        reasons.append(sell + "开盘跌停")
    if row[buy + "_open"] >= row[buy + "_limit_up"] - 1e-9:
        reasons.append(buy + "开盘涨停")
    return "、".join(reasons)


def _swap(source, total, keep, cost):
    """自融资。卖 x 后能买 y=x(1-c)/(1+c)，卖方剩余金额为新净值 × keep。"""
    ratio = (1 - cost) / (1 + cost)
    sale = (source - total * keep) / (1 - keep * (1 - ratio))
    purchase = ratio * sale
    return sale, purchase


def simulate(df, rule="switch", bps=10, delay=1):
    """用 T-delay 收盘信号在 T 开盘交易。switch 切换，hold 持小盘，half 各半持有。

    date 索引从 20240102 开始。light/score 为当日收盘读数，signal_date 和
    signal_light 是开盘时使用的滞后指令。prev_nav/open_nav/after_nav/nav 分别
    为前收、开盘交易前、开盘交易后和当收净值。ret 为当日净收益，drawdown
    为含初值的非正回撤。base_open/base_nav 是同起点小盘持有组合开盘/收盘净值。

    s_before/s_after/s_weight 是开盘交易前/后及收盘小盘权重。target_before
    和 target 记录交易前后最近成交的目标档位，与随价格漂移的实际权重区分。
    trade/blocked 为是否换仓/受阻，reason 为阻断原因。sell/buy 指明卖出和买入
    腿（s 小盘，b 大盘），sold/bought 为对应不含费金额。fee 为费用金额，
    volume_ratio 为双边成交金额除以交易前开盘净值，turnover 为其一半。
    """
    if rule not in ("switch", "hold", "half"):
        raise ValueError("未知组合规则")
    if not isinstance(delay, (int, np.integer)) or delay < 1:
        raise ValueError("收盘信号至少延迟一个交易日")
    if not np.isfinite(bps) or not 0 <= bps < 10000:
        raise ValueError("每腿基点数需落在 [0,10000)")
    data = _prepare(df, delay)
    c = float(bps) / 10000
    target = 0.5 if rule == "half" else 1.0
    small, big = target, 1.0 - target
    peak = base = 1.0
    rows = []
    for tick in data.itertuples(name="Open"):
        row = tick._asdict()
        prev = small + big
        small *= row["s_night"]
        big *= row["b_night"]
        base_open = base * row["s_night"]
        initial = small + big
        before = small / initial
        prior_target = target
        sold = bought = 0.0
        reason = sell = buy = ""
        if rule == "switch" and row["signal_light"] in TARGETS:
            want = TARGETS[row["signal_light"]]
            if want != target:
                # 只在目标改变时调仓。受阻不改单，下一日按当时可用的新信号判断。
                sell_small = before > want
                reason = _stop_reason(row, sell_small)
                if not reason:
                    source = small if sell_small else big
                    keep = want if sell_small else 1 - want
                    sold, bought = _swap(source, initial, keep, c)
                    sell, buy = ("s", "b") if sell_small else ("b", "s")
                    target = want
                    net = initial - c * (sold + bought)
                    small, big = target * net, (1 - target) * net
        after = small + big
        weight_after = small / after
        small *= row["s_day"]
        big *= row["b_day"]
        base = base_open * row["s_day"]
        nav = small + big
        peak = max(peak, nav)
        gross = (sold + bought) / initial
        rows.append({
            "light": row["light"], "score": row["score"],
            "signal_date": row["signal_date"], "signal_light": row["signal_light"],
            "prev_nav": prev, "open_nav": initial, "after_nav": after, "nav": nav,
            "ret": nav / prev - 1, "drawdown": nav / peak - 1,
            "base_open": base_open, "base_nav": base,
            "s_before": before, "s_after": weight_after, "s_weight": small / nav,
            "target_before": prior_target, "target": target,
            "trade": target != prior_target, "blocked": bool(reason), "reason": reason,
            "sell": sell, "buy": buy, "sold": sold, "bought": bought,
            "fee": c * (sold + bought), "volume_ratio": gross, "turnover": gross / 2,
        })
    return pd.DataFrame(rows, index=data.index.rename("date"))


def summarize(book, start, end):
    """在闭区间独立归一。nav 为窗末相对窗前收盘净值，return 为累计净收益。

    mdd 为含窗口前收盘起点的最大回撤（非正）。turnover/volume_ratio 累加单边
    和双边换手，fees 为窗口内费用金额合计除以窗前收盘净值。trades/blocked
    为切换/受阻日数，avg_small 为收盘小盘权重均值。start/end 为实际首尾交易日。
    """
    window = book.loc[str(start).replace("-", ""):str(end).replace("-", "")]
    if window.empty:
        raise ValueError(f"{start} 至 {end} 没有可统计的交易日")
    seed = float(window.iloc[0]["prev_nav"])
    values = np.r_[seed, window["nav"].to_numpy(dtype=float)]
    nav = float(values[-1] / seed)
    mdd = float(np.min(values / np.maximum.accumulate(values) - 1))
    return {
        "start": window.index[0], "end": window.index[-1], "days": len(window),
        "nav": nav, "return": nav - 1, "mdd": mdd,
        "turnover": float(window["turnover"].sum()),
        "volume_ratio": float(window["volume_ratio"].sum()),
        "fees": float(window["fee"].sum()) / seed,
        "trades": int(window["trade"].sum()), "blocked": int(window["blocked"].sum()),
        "avg_small": float(window["s_weight"].mean()),
    }


def _paired(first, last, exit_at_open=False):
    """调出日前开盘净值保留当次交易费，恢复日使用交易后开盘净值保留回切费。"""
    strategy = last["after_nav" if exit_at_open else "nav"] / first["open_nav"] - 1
    baseline = last["base_open" if exit_at_open else "base_nav"] / first["base_open"] - 1
    delta = strategy - baseline
    return {"strategy": strategy, "baseline": baseline, "excess": delta,
            "missed": max(0.0, -delta)}


def red_windows(book, prior_light=None):
    """逐次红灯首日及不重叠十日标签。灰灯暂停，持续红灯只计一次。

    signal_date 是进入红灯的收盘日，start 为首次可执行开盘，end 为实际观察
    末收盘，days 为可用观察天数，blocked 为成交前受阻天数。worst 为各日小盘
    收盘相对起始开盘的最低收益。仅 status 为命中、误报的记录进入评价，
    待观察、受阻撤销、重叠剔除保留以便核查。strategy/baseline 为配对收益，
    excess 为前者减后者，missed 为负差的正部。未成熟窗口数据不可用于训练。
    """
    if book.empty:
        return pd.DataFrame(columns=RED_FIELDS)
    rows = book.to_dict("records")
    # 从实际使用的信号取回初始日，再补末端还没有执行机会的收盘信号。
    positions = {r["signal_date"]: i for i, r in enumerate(rows) if r["signal_date"]}
    signals = {r["signal_date"]: r["signal_light"] for r in rows if r["signal_date"]}
    signals.update(book["light"].to_dict())
    dates = list(book.index)
    result, last_end = [], -1
    # 初始信号延续的红灯仍执行，但不把存续状态误算为新入场。
    active = prior_light == "红"
    for day in sorted(signals):
        light = signals[day]
        if light == "灰":
            continue
        entry = light == "红" and not active
        active = light == "红"
        if not entry:
            continue
        event = {"signal_date": day, "start": "", "end": "", "days": 0,
                 "blocked": 0, "status": "待观察"}
        result.append(event)
        for i in range(positions.get(day, len(rows)), len(rows)):
            now = rows[i]
            if now["signal_light"] == "灰":
                continue
            if now["signal_light"] != "红":
                event["status"] = "受阻撤销"
                break
            if now["blocked"]:
                event["blocked"] += 1
                continue
            if now["target"] != 0:
                raise ValueError("红灯事件统计需使用切换账本")
            event["start"] = dates[i]
            if i <= last_end:
                event["status"] = "重叠剔除"
                break
            last_end = min(i + 9, len(rows) - 1)
            event["end"] = dates[last_end]
            event["days"] = last_end - i + 1
            lowest = min(r["base_nav"] for r in rows[i:last_end + 1])
            event["worst"] = lowest / now["base_open"] - 1
            event.update(_paired(now, rows[last_end]))
            if event["days"] == 10:
                event["status"] = "命中" if event["worst"] <= -0.06 + 1e-12 else "误报"
            break
    return pd.DataFrame(result, columns=RED_FIELDS)


def episodes(book):
    """真实防御回合，从首次降低小盘权重到恢复开盘，两次开盘的费用均计入。

    start/end 为执行日。已恢复的 days 不含恢复日，未恢复则盯市至最后收盘。
    strategy/baseline 为同一时段的策略/小盘收益，excess 为两者差值，
    saved 和 missed 是差值的正部和负部绝对值。turnover 为回合累计单边换手。
    """
    rows = book.to_dict("records")
    dates = list(book.index)
    result = []
    first = None
    for i, row in enumerate(rows):
        if first is None and row["target"] < 1.0:
            first = i
        if first is None:
            continue
        closed = row["target"] == 1.0
        if not closed and i < len(rows) - 1:
            continue
        pair = _paired(rows[first], row, exit_at_open=closed)
        result.append({
            "start": dates[first], "end": dates[i], "days": i - first + int(not closed),
            "status": "已恢复" if closed else "未恢复",
            **pair, "saved": max(0.0, pair["excess"]),
            "turnover": sum(r["turnover"] for r in rows[first:i + 1]),
        })
        first = None
    return pd.DataFrame(result, columns=EPISODE_FIELDS)
