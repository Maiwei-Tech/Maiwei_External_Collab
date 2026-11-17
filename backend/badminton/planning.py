"""Read-only capacity estimates. No draw, participant or result is persisted."""
from functools import lru_cache

from single_elimination import Tournament


PROFILES = {
    "regular": {11: 12, 15: 16, 21: 22, "final": 45},
    "compact": {11: 10, 15: 12, 21: 18, "final": 35},
}


def topology(category, count):
    """One repechage round then the existing knockout engine; no real draw."""
    prefix = "M" if category == "mixed" else "W"
    nodes, winners, losers = [], [], []

    def add(code, lane, stage, sources, points, label, after=None):
        node = {"id": prefix + code, "category": category, "lane": lane, "stage": stage,
                "sources": sources, "next": [], "points": points, "label": label,
                "wins_required": 2 if lane == "final" else 1, "after": after or []}
        nodes.append(node)
        return node["id"]

    paired = count - count % 2
    for i in range(paired // 2):
        key = add(f"Q{i + 1}", "qualifier", 1, [{"seed": i * 2 + 1}, {"seed": i * 2 + 2}], 11, "首轮分流")
        winners.append({"match": key, "outcome": "winner"})
        losers.append({"match": key, "outcome": "loser"})
    if count % 2:
        
        winners.append({"seed": count, "qualifier_bye": True})
    revived = []
    for i in range(0, len(losers) - 1, 2):
        key = add(f"R{i // 2 + 1}", "revival", 1, losers[i:i + 2], 11, "一次复活赛")
        revived.append({"match": key, "outcome": "winner"})
    if len(losers) % 2:
        
        revived.append({**losers[-1], "bye": True})
    entries = winners + revived
    engine = Tournament(list(range(len(entries))))
    matches = engine.get_matches()
    producers = {}
    for i, match in enumerate(matches):
        sources = [producers.get(id(p), entries[p.get_competitor()] if p.get_competitor() is not None else None)
                   for p in match.get_participants()]
        main_parents = [n for n in nodes if n["id"] in [s.get("match") for s in sources] and n["lane"] == "main"]
        stage = 1 + max((n["stage"] for n in main_parents), default=0)
        if stage > 1:
            parent_ids = {n["id"] for n in main_parents}
            sources = [{**s, "main_bye": True} if s.get("match") not in parent_ids else s for s in sources]
        final = i == len(matches) - 1
        key = add("F1" if final else f"A{i + 1}", "final" if final else "main", stage, sources,
                  21 if final else 15, "总决赛" if final else "主赛淘汰赛")
        producers[id(match.get_winner_participant())] = {"match": key, "outcome": "winner"}
    final = nodes[-1]
    semifinal_ids = [s["match"] for s in final["sources"] if "match" in s]
    semis = [n for n in nodes if n["id"] in semifinal_ids and n["lane"] == "main"]
    for node in semis:
        node.update(points=21, label="半决赛")
    if len(semis) == 2:
        add("B1", "bronze", final["stage"], [{"match": n["id"], "outcome": "loser"} for n in semis], 21, "季军赛")
    lookup = {n["id"]: n for n in nodes}
    for node in nodes:
        for source in node["sources"]:
            if "match" in source:
                lookup[source["match"]]["next"].append({"match": node["id"], "outcome": source["outcome"]})
    return nodes


def dependencies(node):
    return set(node["after"]) | {s["match"] for s in node["sources"] if "match" in s}


def schedule(nodes, courts, rest, profile):
    durations = PROFILES[profile]
    lookup = {n["id"]: n for n in nodes}
    duration = {n["id"]: durations["final" if n["lane"] == "final" else n["points"]] for n in nodes}
    tail = {}
    for node in reversed(nodes):
        tail[node["id"]] = duration[node["id"]] + max(
            (rest + tail[n["id"]] for n in nodes if node["id"] in dependencies(n)), default=0)
    available = [13 * 60 + 15] * courts  
    done, remaining = {}, set(lookup)
    while remaining:
        ready = [lookup[key] for key in remaining
                 if dependencies(lookup[key]) <= done.keys()]
        choices = []
        for node in ready:
            earliest = max([13 * 60 + 15] + [done[key]["end"] + rest for key in dependencies(node)])
            court = min(range(courts), key=lambda c: (max(earliest, available[c]), c))
            choices.append((max(earliest, available[court]), -tail[node["id"]], node["id"], court))
        start, _, key, court = min(choices)
        done[key] = {"id": key, "category": lookup[key]["category"], "court": court + 1,
                     "start": start, "end": start + duration[key]}
        available[court] = done[key]["end"] + 3  
        remaining.remove(key)
    finish = max(row["end"] for row in done.values())
    return {"courts": courts, "matches_end": finish, "event_end": finish + 15,
            "margin": 17 * 60 + 30 - finish - 15,
            "critical_minutes": max(tail.values()),
            "slots": sorted(done.values(), key=lambda row: (row["start"], row["court"]))}


@lru_cache(maxsize=32)
def plan(mixed=11, women=20, courts=6, rest=15, profile="regular"):
    if not (2 <= mixed <= 32 and 2 <= women <= 32 and 2 <= courts <= 10
            and 15 <= rest <= 30 and profile in PROFILES):
        raise ValueError("Invalid planning parameters")
    brackets = [{"category": category, "team_count": count, "matches": topology(category, count)}
                for category, count in (("mixed", mixed), ("women", women))]
    nodes = [n for bracket in brackets for n in bracket["matches"]]
    comparison = [schedule(nodes, c, rest, profile) for c in (4, 6, 8)]
    selected = next((c for c in comparison if c["courts"] == courts), None) or schedule(nodes, courts, rest, profile)
    return {"preview_only": True, "format": "first-loss-repechage-bye-v2", "brackets": brackets,
            "match_count": len(nodes), "rest_minutes": rest, "durations": PROFILES[profile],
            "changeover_minutes": 3, "opening_minutes": 15, "awards_minutes": 15,
            "profile": profile, "comparison": comparison, "selected": selected}
