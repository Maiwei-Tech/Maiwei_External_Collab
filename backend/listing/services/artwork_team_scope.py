"""运营作图本组只读范围；沿用产品工作台的部门组长及直属成员口径。"""
from collections import Counter

from fastapi import HTTPException

from auth.dept_head import get_dept_member_ids, get_head_dept_ids
from auth.models import Department, User
from config import config


def resolve_team_scope(user, db, team_id=0):
    heads = get_head_dept_ids(user, db)
    if team_id and team_id not in heads:
        raise HTTPException(403, "仅可查看本人负责的小组")
    teams = [{"id": did, "name": name} for did, name in db.query(Department.id, Department.name)
             .filter(Department.id.in_(heads)).order_by(Department.id).all()] if heads else []
    if not teams:
        return {"canViewTeam": False, "teams": [], "members": [], "excludedMembers": [], "unnamedMembers": 0}
    selected = [team for team in teams if not team_id or team["id"] == team_id]
    membership = {team["id"]: get_dept_member_ids(team["id"], db) for team in selected}
    ids = {user.id}.union(*membership.values())
    roster = [(uid, (name or "").strip(), active) for uid, name, active in
              db.query(User.id, User.full_name, User.is_active).all()]
    active = [(uid, name) for uid, name, enabled in roster if enabled]
    by_id = {uid: (name, enabled) for uid, name, enabled in roster}
    confirmed_legacy = set()
    for legacy_id, current_id in (config.get("listing", {}).get("artwork_legacy_accounts") or {}).items():
        legacy, current = by_id.get(legacy_id), by_id.get(current_id)
        
        if legacy and current and not legacy[1] and current[1] and legacy[0] and legacy[0] == current[0]:
            confirmed_legacy.add(legacy_id)
    counts = Counter(name for uid, name, _ in roster if name and uid not in confirmed_legacy)
    
    members = [{"name": name, "teams": [team["name"] for team in selected if uid in membership[team["id"]]]}
               for uid, name in active if uid in ids and name and counts[name] == 1]
    return {"canViewTeam": True, "teams": teams, "members": sorted(members, key=lambda row: row["name"]),
            "excludedMembers": sorted({name for uid, name in active if uid in ids and name and counts[name] > 1}),
            "unnamedMembers": sum(1 for uid, name in active if uid in ids and not name)}
