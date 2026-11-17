"""Default business-data scope: self, headed teams and descendants, strict admin.

Menu access and cross-department visibility grants do not widen this scope.
Names are accepted only when the employee directory resolves them unambiguously.
Resolve on every request so organization and alias edits apply without restart.
"""
from collections import defaultdict
from dataclasses import dataclass
import re

from fastapi import Depends, HTTPException

from auth.dependencies import get_current_active_user
from auth.models import Department, User, UserAlias
from auth.utils import is_admin
from database import get_db


def key(value):
    return str(value or '').strip().casefold()


def people(value):
    return {key(part) for part in re.split(r'[、,，;；/]+', str(value or '')) if key(part)}


@dataclass(frozen=True)
class ScopePerson:
    name: str
    aliases: frozenset[str]


@dataclass(frozen=True)
class DataScope:
    kind: str
    names: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    members: tuple[ScopePerson, ...] = ()

    @property
    def unrestricted(self):
        return self.kind == 'all'

    @property
    def label(self):
        return {'all':'全部数据', 'team':'本人及负责组内数据', 'self':'仅本人数据'}[self.kind]

    def allows_person(self, value):
        names=people(value)
        return bool(names) and names <= self.names

    def allows_group(self, value):
        return key(value) in self.groups

    def person_names(self, value):
        """Canonical selector identities, not historical multi-owner labels."""
        tokens=people(value)
        return tuple(person.name for person in self.members if tokens & person.aliases)


def resolve_data_scope(user, db):
    if is_admin(user):
        return DataScope('all')
    if db is None:
        raise HTTPException(503, '人员与组织权限暂不可用，请稍后重试')
    departments=db.query(Department).all()
    headed={d.id for d in departments if isinstance(d.head_user_ids, list) and user.id in d.head_user_ids}
    team_ids=set(headed)
    while True:
        children={d.id for d in departments if d.parent_id in team_ids}
        if children <= team_ids:
            break
        team_ids.update(children)
    users=db.query(User).all()
    allowed={user.id} | {u.id for u in users if any(d.id in team_ids for d in u.departments)}
    identities=defaultdict(set)
    for person in users:
        if key(person.full_name):
            identities[key(person.full_name)].add(person.id)
    for alias in db.query(UserAlias).all():
        if key(alias.alias):
            identities[key(alias.alias)].add(alias.user_id)
    names=frozenset(name for name, ids in identities.items() if ids <= allowed)
    group_ids=defaultdict(set)
    for department in departments:
        if key(department.name):
            group_ids[key(department.name)].add(department.id)
    groups=frozenset(name for name, ids in group_ids.items() if ids <= team_ids)
    members=[]
    for person in users:
        display=str(person.full_name or '').strip()
        if (person.id not in allowed or not getattr(person,'is_active',True)
                or not display or identities[key(display)] != {person.id}):
            continue
        aliases=frozenset(name for name,ids in identities.items() if ids == {person.id})
        members.append(ScopePerson(display,aliases))
    return DataScope('team' if headed else 'self', names, groups, tuple(sorted(members,key=lambda p:p.name)))


def get_data_scope(user=Depends(get_current_active_user), db=Depends(get_db)):
    return resolve_data_scope(user, db)
