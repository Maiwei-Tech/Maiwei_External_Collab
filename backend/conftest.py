"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import sys

import pytest
















_DB_PUBLIC_NAMES = ("SessionLocal", "engine")


_db_reported_files: set[str] = set()

_db_import_time_offenders: list[str] = []


def _database_shadowed() -> tuple[object | None, tuple[str, ...]]:
    """只查模块字典,不 import、不连库。database 没被 import 过就返回空。"""
    database = sys.modules.get("database")
    if database is None:
        return None, ()
    names = tuple(n for n in _DB_PUBLIC_NAMES if n in database.__dict__)
    return database, names


def _unshadow(database: object, names: tuple[str, ...]) -> None:
    """See the collaboration README for environment and data scope."""
    for name in names:
        try:
            delattr(database, name)
        except Exception:  # noqa: BLE001 —— 拆不掉也不能把守卫自己搞崩
            pass


def _db_pollution_message(where: str, names: tuple[str, ...]) -> str:
    joined = " / ".join(names)
    
    
    
    return (
        f"database 公开名被污染({joined}):只准改私有名 _SessionLocal / _engine\n"
        f"  污染点:{where}\n"
        "\n"
        "  后果:此后每个文件里**写法完全正确**的 _SessionLocal patch 全部静默失效,\n"
        "        生产代码读到写死的值。CI 上表现为每条挂 134 秒 TCP 超时;\n"
        "        开发机(连得到 174)上是**测试真的在操作生产数据、抢生产队列**。\n"
        "\n"
        "  改法:只改私有名。\n"
        "        错  monkeypatch.setattr(database, 'SessionLocal', fake)\n"
        "        对  monkeypatch.setattr(database, '_SessionLocal', fake)\n"
        "        错  mock.patch('database.engine', ...)\n"
        "        对  mock.patch('database._engine', ...)\n"
        "\n"
        "  ★ fixture 作用域里**一律只改私有名**。「打公开名 + finally delattr」\n"
        "    只在单条测试函数内部成立 —— 本守卫会在每条用例 teardown 拆掉遮蔽,\n"
        "    类级 / 模块级 fixture 从第二条用例起会回落到真实的生产 sessionmaker。\n"
        "\n"
        "  守卫已当场把遮蔽拆掉,后面的测试不受影响。详见\n"
        "  docs/operations/2026-09-08-测试误连生产库.md"
    )


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item) -> None:
    database, names = _database_shadowed()
    if not names:
        return
    _unshadow(database, names)
    where = str(getattr(item, "nodeid", item))
    filename = where.split("::", 1)[0]
    if filename in _db_reported_files:
        return
    _db_reported_files.add(filename)
    pytest.fail(_db_pollution_message(where, names), pytrace=False)


def pytest_collectreport(report) -> None:
    """模块 import 期就污染了(模块级 `database.SessionLocal = ...` 那种)。

    这类比测试体内污染更毒:收集阶段发生,受害者是**之后收集的一切**,
    而且没有任何一条测试的 teardown 会指向它。这里抓住并当场拆掉,
    元凶记下来,到 sessionfinish 统一让整轮非零退出。
    """
    database, names = _database_shadowed()
    if not names:
        return
    _unshadow(database, names)
    where = getattr(report, "nodeid", "") or "(收集阶段)"
    if where not in _db_import_time_offenders:
        _db_import_time_offenders.append(where)


def pytest_sessionfinish(session, exitstatus) -> None:
    if not _db_import_time_offenders:
        return
    
    session.exitstatus = exitstatus or 1


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:
    if not _db_import_time_offenders:
        return
    terminalreporter.section("database 公开名污染(收集阶段)", red=True)
    for where in _db_import_time_offenders:
        terminalreporter.write_line(
            _db_pollution_message(f"{where} 的模块导入期", _DB_PUBLIC_NAMES)
        )













_LIFESPAN_MESSAGE = (
    "不要对 main.app 跑 lifespan(`with TestClient(main.app) as ...`) —— "
    "它会起 prompt_gen worker、连领星 PG、注册 scheduler。\n"
    "\n"
    "  后果:CI 上这一条要挂 134 秒 TCP 超时(2026-09-10 门禁卡在 83% 十几分钟就是它);\n"
    "        开发机(连得到 174)上**会消费生产队列**,拿没写完的代码执行真实用户的任务。\n"
    "\n"
    "  改法:去掉 with,直接构造。不进 with 块就不触发 lifespan,\n"
    "        路由、依赖、鉴权照常可测:\n"
    "            client = TestClient(main.app)\n"
    "            assert client.post(PATH).status_code == 401\n"
    "\n"
    "  真需要 lifespan,就自己组一个只挂待测 router 的小 app(全仓 15 处都是这么写的)。\n"
    "  由来:commit 41491518 / docs/operations/2026-09-10-发版门禁红的三类根因.md"
)


def _install_lifespan_guard() -> None:
    """包住 TestClient.__enter__,按对象身份判断 app 是不是 main.app。

    ★ 这里**故意不 import main** —— 只有当 main 已经在 sys.modules 里时才有可比对象;
      没人 import 过 main 就谈不上这个风险。import main 会跑 init_db,
      在 conftest 里干这个等于给所有测试换环境。
    """
    try:
        from starlette.testclient import TestClient
    except Exception:  # noqa: BLE001
        
        
        
        return

    original_enter = TestClient.__enter__
    if getattr(original_enter, "_portal_lifespan_guard", False):
        return

    def guarded_enter(self):
        main = sys.modules.get("main")
        if main is not None and getattr(self, "app", None) is getattr(main, "app", None):
            raise RuntimeError(_LIFESPAN_MESSAGE)
        return original_enter(self)

    guarded_enter._portal_lifespan_guard = True  # type: ignore[attr-defined]
    TestClient.__enter__ = guarded_enter  # type: ignore[method-assign]


def pytest_configure(config) -> None:
    _install_lifespan_guard()
