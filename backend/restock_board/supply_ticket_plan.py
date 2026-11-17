"""Adapt confirmed portal quantities to the original consolidation rules."""
from collections import defaultdict
from .supply_consolidation_rules import bulk_lane_plan, air_lane_plan

LANES = {"air": "AIR", "kahang": "TRUCK", "sea": "SEA"}
VERSION = "shipping-consolidation-2026-08-07-portal-v1"


def plan(rows):
    pools = defaultdict(list)
    for row in rows:
        pools[(row["store"], row["wid"])].append(row)
    tickets, waiting = [], []
    for (store, wid), members in pools.items():
        au = store.endswith("-AU")
        per_lane = defaultdict(list)
        originals = {}
        for row in members:
            for channel, count in row["local"].items():
                if not count:
                    continue
                lane = LANES[channel]
                if au and lane == "TRUCK":
                    raise ValueError("澳洲不支持卡航，请调整运营决定")
                key = f"{row['taskId']}:{lane}"
                candidate = dict(sku=row["sku"], msku=row["msku"], asin=row["asin"],
                    cn=row["name"], en=row["englishName"], unit_wt=row["weightG"] / 1000,
                    wsrc=(row.get("materialEvidence") or {}).get("usedWeightSource", "运营核实的单件凑票重量(g)"), avail_qty=count, bizkey=key,
                    urgent=row.get("urgent", False), stock_days=row.get("stockDays"))
                if row.get("arrangement"):
                    candidate["priority"] = {"优先": 0, "正常": 1, "靠后": 2}[row["arrangement"]["priority"]]
                originals[key] = (row, channel, candidate)
                per_lane[lane].append(candidate)
        emitted, supply = [], defaultdict(list)
        for lane in ("TRUCK", "SEA"):
            groups, _, small = bulk_lane_plan(per_lane[lane], 20 if au else 50, 50,
                                              8 if au else 10)
            emitted.extend((lane, [dict(c, src_bk=c["bizkey"]) for c in group]) for group in groups)
            for c in small:
                supply[c["sku"]].append(c)
        air = per_lane["AIR"]
        minimum = 10 if au else 21
        weight = sum(c["unit_wt"] * c["avail_qty"] for c in air if c["avail_qty"] >= 20)
        if weight >= minimum - 1e-6 and not au:
            groups, _, _ = bulk_lane_plan(air, 20, minimum, 10)
            emitted.extend(("AIR", [dict(c, src_bk=c["bizkey"]) for c in group]) for group in groups)
        else:
            lines, _, _ = air_lane_plan(air, supply, 20, minimum, 5 if au else 10, au)
            if lines:
                emitted.append(("AIR", lines))
        used = defaultdict(int)
        for lane, group in emitted:
            lines = []
            for c in group:
                row, source_lane, _ = originals[c["src_bk"]]
                used[c["src_bk"]] += c["qty"]
                lines.append({**row, "sourceLane": source_lane, "qty": c["qty"]})
            tickets.append(dict(store=store, sid=members[0]["sid"], wid=wid,
                lane=lane, lines=lines, quantity=sum(c["qty"] for c in group),
                weightKg=round(sum(c["qty"] * c["unit_wt"] for c in group), 6),
                nameCount=len({c["en"].strip().lower() for c in group}), ruleVersion=VERSION))
        for key, (row, channel, c) in originals.items():
            left = c["avail_qty"] - used[key]
            if left:
                sku_min = 20 if au or channel == "air" else 50
                kg_min = minimum if channel == "air" else 50
                waiting.append(dict(taskId=row["taskId"], sku=row["sku"], channel=channel, quantity=left,
                    arrangement=row.get("arrangement"),
                    reason=f"剩余{left}件；本渠道每SKU至少{sku_min}件、整票至少{kg_min}kg，并受英文品名上限限制"))
    return {"tickets": tickets, "waiting": waiting, "ruleVersion": VERSION}
