"""Attachment run sheet and a rest-aware forecast, both without publishing a draw."""
import json
from pathlib import Path
from types import SimpleNamespace

from badminton import group_stage

REST = 15
CHANGEOVER = 3
AWARDS_DURATION = 10
TARGET_END = 18 * 60
SOURCE = Path(__file__).parent / "assets" / "event-20261008" / "schedule.json"
WOMEN_SOURCE_GROUPS = dict(zip("ABCDEF", "EFGHIJ"))


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _matches(format=group_stage.FORMAT):
    matches = {}
    for category in ("women", "mixed"):
        assigned = [{"slot": slot, "team_id": i + 1} for i, slot in enumerate(group_stage.slots(category, format))]
        draw = SimpleNamespace(category=category, seeds={"format": format, "assignments": assigned})
        _, nodes, _ = group_stage.replay(draw, {})
        for node in nodes.values():
            item = dict(node, category=category, dependencies=[])
            for source in item["sources"]:
                if "group" in source:
                    item["dependencies"].extend(n["code"] for n in nodes.values() if n.get("group") == source["group"])
                elif "seed" in source:
                    item["dependencies"].extend(n["code"] for n in nodes.values() if n["stage"] == "group")
                elif "node" in source:
                    item["dependencies"].append(nodes[source["node"]]["code"])
            item["sides"] = [s.get("slot") or s.get("label") or
                             f"{nodes[s['node']]['code']} {'负者' if s.get('outcome') == 'loser' else '胜者'}"
                             for s in item["sources"]]
            matches[item["code"]] = item
    return matches


def attachment_rows(format=group_stage.FORMAT):
    if format not in (group_stage.FORMAT, group_stage.PREVIOUS_FORMAT):
        raise ValueError("46场赛程只适用于三队小组循环赛制")
    items = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    rows = []
    for item in sorted(items, key=lambda r: (r["start"], r["court"])):
        prefix = "W" if item["kind"] == "women" else "M"
        stage = {"quarter": "quarterfinal", "semi": "semifinal"}.get(item["stage"], item["stage"])
        if stage == "group":
            pair = item["pair"]
            sequence = {(1, 2): 1, (1, 3): 2, (2, 3): 3}[tuple(pair)]
            group = WOMEN_SOURCE_GROUPS[item["group"]] if item["kind"] == "women" and format == group_stage.FORMAT else item["group"]
            code = f"{prefix}{group}{sequence:02d}"
        else:
            code = f"{prefix}{ {'quarterfinal': 'Q', 'semifinal': 'S', 'final': 'F', 'bronze': 'B'}[stage]}{item['number']}"
        rows.append(dict(code=code, source_id=item["id"], category=item["kind"], stage=stage,
                         court=item["court"], source_start=clock(item["start"]), source_end=clock(item["end"]),
                         source_minutes=item["start"]))
    return rows


def _schedule(durations, format=group_stage.FORMAT):
    matches = _matches(format)
    completed, team_ends, court_ends, rows = {}, {}, {}, []
    for source in attachment_rows(format):
        item = matches[source["code"]]
        court = source["court"]
        earliest = [source["source_minutes"], court_ends.get(court, 0) + CHANGEOVER]
        earliest.extend(completed[parent] + REST for parent in item["dependencies"])
        if item["stage"] == "group":
            earliest.extend(team_ends.get((item["category"], slot), 0) + REST for slot in item["sides"])
        start = max(earliest)
        duration = durations["final" if item["stage"] == "final" else "group" if item["stage"] == "group" else
                             "semifinal" if item["stage"] == "semifinal" else "knockout"]
        end = start + duration
        completed[item["code"]] = court_ends[court] = end
        if item["stage"] == "group":
            team_ends.update({(item["category"], slot): end for slot in item["sides"]})
        rows.append(dict(source, start=clock(start), end=clock(end), start_minutes=start, end_minutes=end,
                         left=item["sides"][0], right=item["sides"][1], points=item["rule"]["points"],
                         wins_required=item["rule"]["wins_required"], dependencies=item["dependencies"]))
    rows.sort(key=lambda r: (r["start_minutes"], r["court"]))
    waves = {value: index for index, value in enumerate(sorted({r["start_minutes"] for r in rows}), 1)}
    for row in rows:
        row["wave"] = waves[row["start_minutes"]]
    finish = max(completed.values())
    return {"schedule": rows, "estimated_finish": clock(finish), "finish_minutes": finish,
            "earliest_awards_end": clock(finish + AWARDS_DURATION)}


def event_plan(format=group_stage.FORMAT):
    if format not in (group_stage.FORMAT, group_stage.PREVIOUS_FORMAT):
        raise ValueError("46场赛程只适用于三队小组循环赛制")
    durations = {"group": 9, "knockout": 14, "semifinal": 14, "final": 60}
    selected = _schedule(durations, format)
    slower_durations = {"group": 12, "knockout": 20, "semifinal": 20, "final": 70}
    slower = _schedule(slower_durations, format)
    awards_start = max(17 * 60 + 50, selected["finish_minutes"])
    return {"format": format, "source_version": "2026-10-08", "preview_only": True,
            "counts": {"women": 18, "mixed": 12}, "match_count": 46,
            "group_sizes": {category: group_stage.group_sizes(category, format) for category in ("women", "mixed")}, "courts": 4, "warmup_courts": [5],
            "start_time": "13:10", "check_in": "13:00", "rest_minutes": REST,
            "changeover_minutes": CHANGEOVER, "durations": durations,
            **selected, "awards_start": clock(awards_start), "awards_end": clock(awards_start + AWARDS_DURATION),
            "target_end": clock(TARGET_END), "buffer_minutes": TARGET_END - AWARDS_DURATION - selected["finish_minutes"],
            "sensitivity": {"durations": slower_durations, "estimated_finish": slower["estimated_finish"],
                            "awards_end": slower["earliest_awards_end"]},
            "warnings": ["资料包原定13:00集合、13:10比赛、17:50颁奖、18:00结束；比赛日期和地点待组织者确认。",
                         "原始计划时段保留供对照；预计时段按场地换场、所有可能晋级队伍至少休息15分钟调整。",
                         "场次耗时是预算，不能强制到点结束；实际开赛仍以服务器休息状态及裁判叫场为准。",
                         "当前预算颁奖至" + clock(awards_start + AWARDS_DURATION) + "，较慢耗时颁奖至" + slower["earliest_awards_end"] + "，存在超时风险。",
                         "女双须收齐六组成绩后比较小组第二、排列八强名单；名单7与8遇同组对手时交换。",
                         ("现场球号全场唯一：混双A1–D3、女双E1–J3；组内第一名和原球号是不同信息。" if format == group_stage.FORMAT else
                          "历史签表保留原队号，须带项目区分，例如混双A1、女双A1；组内第一名和原队号是不同信息。") ]}
