"""The external copy has no company-specific forecast seed units."""
PLATFORM_WAREHOUSE = {}
SEED_UNITS = []
NO_AUTO_ACTUAL = set()
NOT_IN_TOTAL = set()
SEED_INACTIVE = set()


def seed_units(engine, *, owner_lookup=None, dry_run=False):
    return {'dryRun': dry_run, 'seeded': 0, 'total': 0, 'ownerBound': 0,
            'message': '外部协作环境未配置周度预估场景数据，请按开发任务添加模拟数据。'}


def build_owner_lookup(db):
    from auth.models import User
    return {user.full_name: (user.id, user.full_name) for user in db.query(User).all()}
