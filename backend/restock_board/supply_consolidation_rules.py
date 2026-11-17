"""See the collaboration README for environment and data scope."""
import math
import logging
LOG = logging.getLogger(__name__)
CH_CN = {"AIR": "空运", "TRUCK": "卡航", "SEA": "海运"}

def urgency_key(c):
    """升序: 本批人工优先级 -> 紧急 -> 库存天数 -> 重量；无批次时保持原顺序。"""
    sd = c["stock_days"] if c["stock_days"] is not None else 1e9
    return (c.get("priority", 1), 0 if c["urgent"] else 1, sd, -(c["unit_wt"] * c["avail_qty"]))

def split_by_name_limit(cand_sorted, limit):
    """按去重英文品名<=limit切组; 保持传入顺序(已按紧急度排好)."""
    groups, cur, names = [], [], set()
    for c in cand_sorted:
        nm = c["en"].strip().lower()
        if nm not in names and len(names) >= limit:
            groups.append(cur)
            cur, names = [], set()
        cur.append(c)
        names.add(nm)
    if cur:
        groups.append(cur)
    return groups

def bulk_lane_plan(cand, sku_min, kg_min, name_limit):
    """卡航/海派选货(数量+重量门槛): 只发 avail_qty>=sku_min 的SKU, 按去重英文品名<=name_limit
    拆组, 每组整票>=kg_min 才出票。返回 (tickets, waits, small):
      tickets=[[item]] 出票(item 带 'qty'=avail_qty); waits=[item] 够数量但整票<kg_min→攒;
      small=[item] avail_qty<sku_min → 本渠道发不了(供空派挪货, 未挪的也攒)。"""
    cand = [dict(c, qty=c["avail_qty"]) for c in cand if c["avail_qty"] > 0]
    big = sorted([c for c in cand if c["qty"] >= sku_min], key=urgency_key)
    small = [c for c in cand if c["qty"] < sku_min]
    tickets, waits = [], []
    for g in split_by_name_limit(big, name_limit):
        W = sum(c["unit_wt"] * c["qty"] for c in g)
        if W >= kg_min - 1e-6:
            tickets.append(g)
        else:
            waits.extend(g)
    return tickets, waits, small

def air_lane_plan(air_cand, supply, sku_min, box_min, name_limit=None, ship_below_min=False):
    """See the collaboration README for environment and data scope."""
    air_by = {c["sku"]: c for c in air_cand}
    keys = list(dict.fromkeys([c["sku"] for c in air_cand] + list(supply.keys())))
    rep = {k: air_by.get(k) or supply[k][0] for k in keys}          
    if any("priority" in c for c in rep.values()):
        keys.sort(key=lambda k: urgency_key(rep[k]))
    if name_limit:
        names, kept = set(), set()
        for k in sorted(keys, key=lambda x: urgency_key(rep[x])):   
            nm = (rep[k]["en"] or "").strip().lower()
            if nm not in names and len(names) >= name_limit:
                continue
            names.add(nm)
            kept.add(k)
        if len(kept) < len(keys):
            LOG.info("  [%s] 凑货候选去重英文品名超上限%d个 → 只保留紧急度靠前的%d/%d个SKU参与凑货,"
                     " 其余本次攒货", CH_CN["AIR"], name_limit, len(kept), len(keys))
            keys = [k for k in keys if k in kept]                   
            rep = {k: rep[k] for k in keys}
    uw = {k: rep[k]["unit_wt"] for k in keys}
    airq = {k: (air_by[k]["avail_qty"] if k in air_by else 0) for k in keys}
    supq = {k: sum(it["avail_qty"] for it in supply.get(k, [])) for k in keys}
    ship = {k: airq[k] for k in keys if airq[k] >= sku_min}         
    moved = {}                                                      
    W = sum(ship[k] * uw[k] for k in ship)
    
    
    
    if W < box_min - 1e-6 or ship_below_min:
        for k in keys:                                             
            
            
            if airq[k] < sku_min and supq[k] > 0 and (ship_below_min or airq[k] + supq[k] >= sku_min):
                ship[k] = airq[k] + supq[k]
                moved[k] = supq[k]
        W = sum(ship[k] * uw[k] for k in ship)
        if W < box_min - 1e-6:                                     
            for k in list(ship.keys()):
                remain = supq[k] - moved.get(k, 0)
                if remain > 0:
                    add = min(remain, math.ceil((box_min - W) / uw[k] - 1e-9))
                    ship[k] += add
                    moved[k] = moved.get(k, 0) + add
                    W += add * uw[k]
                    if W >= box_min - 1e-6:
                        break
    if W < box_min - 1e-6:
        return [], list(air_cand), {}                              
    lines, moved_by_bk = [], {}
    for k in ship:
        r = rep[k]
        base = {"sku": r["sku"], "msku": r["msku"], "asin": r["asin"], "cn": r["cn"],
                "en": r["en"], "unit_wt": r["unit_wt"], "wsrc": r["wsrc"]}
        a_self = min(airq[k], ship[k])
        if a_self > 0 and k in air_by:                            
            lines.append({**base, "qty": a_self, "src_bk": air_by[k]["bizkey"]})
        need = ship[k] - a_self                                    
        for it in supply.get(k, []):
            if need <= 0:
                break
            take = min(it["avail_qty"], need)
            if take > 0:
                lines.append({**base, "qty": take, "src_bk": it["bizkey"]})
                moved_by_bk[it["bizkey"]] = moved_by_bk.get(it["bizkey"], 0) + take
                need -= take
    air_wait = [c for c in air_cand if c["sku"] not in ship]
    return lines, air_wait, moved_by_bk
