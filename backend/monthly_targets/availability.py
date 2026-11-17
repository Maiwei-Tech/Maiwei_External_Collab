"""Translate only this module's missing-table errors; never probe or create schema."""
import re

from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import OperationalError, ProgrammingError


_TABLES = frozenset({'monthly_target_settings', 'monthly_target_periods',
                     'monthly_targets', 'monthly_target_events'})


def _missing_module_table(error):
    original = error.orig
    code = getattr(original, 'sqlstate', None) or getattr(original, 'pgcode', None)
    if code == '42P01':
        
        table = getattr(getattr(original, 'diag', None), 'table_name', None)
        if table in _TABLES:
            return True
        match = re.search(r'\brelation "([^"]+)" does not exist', str(original))
    elif len(original.args) > 1 and original.args[0] == 1146:
        
        match = re.search(r"\bTable '([^']+)' doesn't exist", str(original.args[1]))
    elif not code:
        
        match = re.fullmatch(r'no such table:\s*([\w.]+)\s*', str(original))
    else:
        return False
    return bool(match and match.group(1).rsplit('.', 1)[-1] in _TABLES)


class MonthlyTargetsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except (ProgrammingError, OperationalError) as error:
                if not _missing_module_table(error):
                    raise
                return JSONResponse(status_code=503, content={
                    'detail': '月度目标尚未初始化，请管理员执行164_monthly_targets迁移',
                    'code': 'monthly_targets_migration_pending',
                })

        return handle
