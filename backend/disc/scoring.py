"""DISC 计分(强制选择 / ipsative:每组一个 Most + 一个 Least)。

每组 4 个形容词各归属一个维度(D/I/S/C),候选人每组选「最像(Most)」与「最不像
(Least)」各一个。经典三图法:
  Most[dim]  = 该维度词被选为「最像」的组数    → 图 I(对外/工作中的风格)
  Least[dim] = 被选为「最不像」的组数          → 图 II(私下/压力下的内核)
  净值[dim]  = Most[dim] − Least[dim]           → 图 III(自我认知,定主型)

主型 = 净值最高(并列按 D,I,S,C 稳定);次型 = 与主型分差 ≤ SECONDARY_GAP 且本身
在中线以上(净值 > 0)→ 混合型,否则 None。

雷达 0–100:score[dim] = round((净值 + 答题数) / (2×答题数) × 100)
  —— 每组都把该维度选 Most → 100;每组都选 Least → 0;从不涉及 → 50(中性)。

注:强制选择是 ipsative(组内相对排序),四维净值和恒为 0,分数不宜跨人比较。
权威的「形容词→维度」映射见 instrument.py(题库不变)。
"""
from disc.instrument import GROUPS

DIMS = ("D", "I", "S", "C")
SECONDARY_GAP = 12   


def _valid_pick(pick, group_len: int):
    """校验 {most,least}:都是 [0, group_len) 的整数且不相等。返回 (most, least) 或 None。"""
    if not isinstance(pick, dict):
        return None
    try:
        most = int(pick.get("most"))
        least = int(pick.get("least"))
    except (TypeError, ValueError):
        return None
    if not (0 <= most < group_len) or not (0 <= least < group_len):
        return None
    if most == least:
        return None
    return most, least


def compute(answers: dict) -> dict:
    """answers: { group_no(1..N): {"most": i, "least": j} }(i/j 为组内位置)。

    返回 { scores:{D,I,S,C} 0–100, primary, secondary, answered, most, least }。
    """
    most_tally = {d: 0 for d in DIMS}
    least_tally = {d: 0 for d in DIMS}
    answered = 0
    for gno, pick in answers.items():
        try:
            idx = int(gno) - 1
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(GROUPS):
            continue
        group = GROUPS[idx]
        parsed = _valid_pick(pick, len(group))
        if parsed is None:
            continue
        most, least = parsed
        most_tally[group[most][2]] += 1
        least_tally[group[least][2]] += 1
        answered += 1

    if answered == 0:
        return {
            "scores": {d: 0 for d in DIMS}, "primary": None, "secondary": None,
            "answered": 0, "most": most_tally, "least": least_tally,
        }

    net = {d: most_tally[d] - least_tally[d] for d in DIMS}
    scores = {d: round((net[d] + answered) / (2 * answered) * 100) for d in DIMS}
    
    order = sorted(DIMS, key=lambda d: net[d], reverse=True)
    primary = order[0]
    secondary = (
        order[1]
        if net[order[1]] > 0 and (scores[order[0]] - scores[order[1]]) <= SECONDARY_GAP
        else None
    )
    return {
        "scores": scores, "primary": primary, "secondary": secondary,
        "answered": answered, "most": most_tally, "least": least_tally,
    }
