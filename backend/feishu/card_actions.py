"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Callable, Dict, Optional

from config import config






_ACTIONS: Dict[str, Callable] = {}

_started = False
_lock = threading.Lock()

PROCESS_ROLE_ENV = "PORTAL_PROCESS_ROLE"

REQUIRED_ROLE = "scheduler"


def register_action(name: str, fn: Callable) -> None:
    """业务模块把自己的动作处理器登记进来。重复登记以后来的为准(便于热重载/测试)。"""
    _ACTIONS[name] = fn


def registered_actions() -> Dict[str, Callable]:
    return dict(_ACTIONS)


def _cfg() -> dict:
    return ((config.get("feishu") or {}).get("card_ws") or {})


def _role_ok() -> bool:
    role = (os.environ.get(PROCESS_ROLE_ENV) or "").strip()
    return role == REQUIRED_ROLE


def should_run() -> bool:
    """See the collaboration README for environment and data scope."""
    if not _cfg().get("enabled"):
        return False
    return _role_ok()


def _yyzj_app() -> dict:
    return config.get("feishu_yyzj") or {}


def _creds_ok(app: dict) -> bool:
    """app_id/app_secret 配了没。占位符(REPLACE_ME…)算没配。"""
    aid = (app.get("app_id") or "").strip()
    sec = (app.get("app_secret") or "").strip()
    return bool(aid and sec
                and not aid.startswith("REPLACE_ME")
                and not sec.startswith("REPLACE_ME"))


def should_run_yyzj() -> bool:
    """See the collaboration README for environment and data scope."""
    app = _yyzj_app()
    if not ((app.get("card_ws") or {}).get("enabled")):
        return False
    if not _creds_ok(app):
        return False
    return _role_ok()


def should_run_ops() -> bool:
    """Legacy OPS cards must never consume clicks in a web/dev process."""
    from feishu.ops_client import EXPECTED_BOT_NAME
    app = config.get("feishu_ops") or {}
    return bool(_role_ok() and app.get("enabled") and _creds_ok(app)
                and app.get("bot_name") == EXPECTED_BOT_NAME
                and (app.get("card_ws") or {}).get("enabled"))


def _dispatch(action_value: dict, operator: dict) -> Optional[dict]:
    """按 value.act 找处理器并调用。**任何异常都不许冒到 SDK 线程上去。**

    冒上去会打断长连接的读循环:一次业务报错换来整条链路静默失联,
    而失联没有任何症状 —— 后面所有人点卡片都没反应,也没有报错。
    """
    act = (action_value or {}).get("act")
    fn = _ACTIONS.get(act)
    if fn is None:
        print(f"[feishu-card] 未注册的动作 act={act!r},忽略")
        return None
    try:
        return fn(action_value, operator)
    except Exception as e:                                  # noqa: BLE001
        print(f"[feishu-card] 动作 {act} 处理失败: {e}")
        return None


def _extract_operator(data) -> dict:
    """从回调事件里取点击人的飞书身份。

    ⚠️ **带不带 user_id 取决于应用权限**,离线验不了。取不到时只有 open_id ——
       业务侧要能用 open_id 反查(见 qc 的处理器),不能假设一定有 user_id。
    """
    op = getattr(getattr(data, "event", None), "operator", None)
    if op is None:
        return {}
    return {
        "open_id": getattr(op, "open_id", None),
        "user_id": getattr(op, "user_id", None),
        "union_id": getattr(op, "union_id", None),
        "tenant_key": getattr(op, "tenant_key", None),
    }


def _on_card_action(data, *, app_id=None):
    """SDK 回调入口。

    入参是 `P2CardActionTrigger`,出参必须是 `P2CardActionTriggerResponse` ——
    SDK 会把它 marshal 成回包发回飞书,飞书据此**就地替换那张卡**。

    实际结构(lark_oapi/event/callback/model/p2_card_action_trigger.py):
        data.event.operator  CallBackOperator  open_id / user_id / union_id
        data.event.action    CallBackAction    value 已经是 dict,不是字符串
        data.event.context   CallBackContext   open_message_id(那张卡的消息 id)
    """
    ev = getattr(data, "event", None)
    action = getattr(ev, "action", None)
    
    
    
    
    
    value = getattr(action, "value", None) or {}

    
    
    
    
    
    
    
    
    
    
    
    
    _form = getattr(action, "form_value", None)
    _input = getattr(action, "input_value", None)
    if isinstance(value, dict):
        for k, v in (("form_value", _form), ("input_value", _input)):
            if v in (None, ""):
                continue
            if k in value:
                print(f"[feishu-card] value 里已有保留键 {k!r},未覆盖 —— "
                      f"业务不该用这个 key")
                continue
            value[k] = v

    ctx = getattr(ev, "context", None)
    operator = _extract_operator(data)
    operator["open_message_id"] = getattr(ctx, "open_message_id", None)
    operator["app_tenant_key"] = getattr(getattr(data, "header", None), "tenant_key", None)
    
    if app_id:
        operator["app_id"] = app_id

    card = _dispatch(value, operator)
    if card is None:
        return None

    from lark_oapi.event.callback.model.p2_card_action_trigger import (
        P2CardActionTriggerResponse,
    )

    
    
    
    
    
    
    
    
    
    
    
    
    if isinstance(card, dict) and "toast" in card:
        resp: dict = {"toast": card["toast"]}
        if card.get("card"):
            resp["card"] = {"type": "raw", "data": card["card"]}
        return P2CardActionTriggerResponse(resp)

    
    return P2CardActionTriggerResponse({"card": {"type": "raw", "data": card}})



























RETRY_MIN_SECONDS = 5.0
RETRY_MAX_SECONDS = 300.0

STABLE_SECONDS = 600.0


STALE_SECONDS = 600.0
WATCH_INTERVAL_SECONDS = 15.0



SDK_HTTP_TIMEOUT = (10, 30)


def _log(message: str) -> None:
    """打日志,**绝不抛异常**。

    重试线程和看门狗靠这里报平安;如果 print 本身抛了(Windows 上 stdout 是 GBK、
    重定向到文件时,遇到编码不了的字符就会 UnicodeEncodeError),线程就死了 ——
    正是这次要消灭的「一次失败、永不重试」。所以这里吞掉一切,并尽量降级输出。
    日志里也**不用 emoji**。
    """
    try:
        print(message, flush=True)
    except Exception:                                       # noqa: BLE001
        try:
            print(message.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
        except Exception:                                   # noqa: BLE001
            pass


class _ThreadLoop:
    """顶替 `lark_oapi.ws.client.loop` 的对象:每个线程访问到的是自己的事件循环。

    SDK 里的用法只有 `loop.run_until_complete(...)` / `loop.create_task(...)`,
    都是「按名字查模块全局 → 取属性」,所以一个把属性访问转给当前线程循环的代理
    就能让每条连接各用各的。
    """

    def __init__(self):
        self._local = threading.local()

    def current(self) -> asyncio.AbstractEventLoop:
        loop = getattr(self._local, "loop", None)
        if loop is None or loop.is_closed():
            loop = asyncio.new_event_loop()
            self._local.loop = loop
            
            
            
            asyncio.set_event_loop(loop)
        return loop

    def discard(self) -> None:
        """丢掉本线程的循环(取消残留任务并关闭)。下一轮重试会拿到一个全新的。

        不丢的话,上一轮留下的读循环 / ping 任务会在下一轮 run_until_complete 里
        复活,同一条连接出现两套收发。
        """
        loop = getattr(self._local, "loop", None)
        self._local.loop = None
        if loop is None or loop.is_closed():
            return
        try:
            
            
            
            
            
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            deadline = time.monotonic() + 5
            while pending and time.monotonic() < deadline and not loop.is_running():
                for task in pending:
                    task.cancel()
                loop.run_until_complete(asyncio.wait(pending, timeout=0.5))
                pending = [t for t in pending if not t.done()]
            if pending:
                _log(f"[feishu-card] 清理事件循环:{len(pending)} 个任务 5s 内没结束,强制关闭")
        except Exception as e:                              # noqa: BLE001
            _log(f"[feishu-card] 清理事件循环时出错(忽略): {e}")
        finally:
            if not loop.is_running():
                loop.close()

    def __getattr__(self, name):
        return getattr(self.current(), name)


_THREAD_LOOP = _ThreadLoop()


def _isolate_sdk_loop() -> bool:
    """把 SDK 的全局事件循环换成 `_THREAD_LOOP`。成功(或早已换过)返回 True。

    SDK 版本变了、全局变量不在了,就返回 False —— 调用方据此只起一条连接,
    而不是赌它们不撞车。
    """
    try:
        import lark_oapi.ws.client as sdk_client
    except Exception as e:                                  # noqa: BLE001
        _log(f"[feishu-card] 导入 lark_oapi.ws.client 失败: {e}")
        return False
    _bound_sdk_http(sdk_client)
    current = getattr(sdk_client, "loop", None)
    if current is _THREAD_LOOP:
        return True
    if not isinstance(current, asyncio.AbstractEventLoop):
        _log("[feishu-card] 警告:lark-oapi 的 ws.client 里找不到模块级 loop(SDK 版本变了?),"
             "无法给每条长连接独立的事件循环")
        return False
    sdk_client.loop = _THREAD_LOOP
    return True


class _TimeoutRequests:
    """顶替 `lark_oapi.ws.client` 里的 `requests` 模块:`post` 默认带超时,其余原样转发。

    和 `_ThreadLoop` 同一个思路 —— SDK 在运行时按名字查模块全局 `requests`,
    换掉这个对象就够了,不用复制一份 SDK 的 _get_conn_url。
    """

    def __init__(self, real):
        self._real = real

    def post(self, *args, **kwargs):
        kwargs.setdefault("timeout", SDK_HTTP_TIMEOUT)
        return self._real.post(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def _bound_sdk_http(sdk_client) -> bool:
    current = getattr(sdk_client, "requests", None)
    if isinstance(current, _TimeoutRequests):
        return True
    if current is None or not hasattr(current, "post"):
        _log("[feishu-card] 警告:lark-oapi 的 ws.client 里找不到 requests(SDK 版本变了?),"
             "换取长连接地址的请求没有超时")
        return False
    sdk_client.requests = _TimeoutRequests(current)
    return True


def _build_client(app: dict, log_level: str):
    """造一个 ws.Client。三条连接(main / ops / yyzj)共用这一份构造代码 ——
    复制一份的话,下面那个 CardActionHandler 的坑迟早会在其中一份里被"顺手修"回去。
    """
    import lark_oapi as lark

    from lark_oapi.event.dispatcher_handler import EventDispatcherHandler

    
    
    
    
    
    
    
    
    
    from feishu import bot_menu, bot_messages

    
    
    
    
    handler = (
        EventDispatcherHandler.builder(
            app.get("encrypt_key") or "",
            app.get("verification_token") or "",
        )
        .register_p2_card_action_trigger(lambda data: _on_card_action(data, app_id=app.get("app_id")))
        .register_p2_application_bot_menu_v6(lambda data: bot_menu._on_bot_menu(data, app_id=app.get("app_id")))
        .register_p2_im_message_receive_v1(lambda data: bot_messages._on_message(data, app_id=app.get("app_id")))
        .build()
    )
    return lark.ws.Client(
        (app.get("app_id") or "").strip(),
        (app.get("app_secret") or "").strip(),
        event_handler=handler,
        log_level=getattr(lark.LogLevel, log_level, lark.LogLevel.INFO),
    )


class _Connection:
    """一条卡片回调长连接的一生:连 → 断 → 退避 → 再连,直到进程退出。"""

    def __init__(self, app: dict, *, label: str, log_level: str):
        self.app = app
        self.label = label
        self.log_level = log_level
        self.state = "starting"          
        self.attempts = 0
        self.last_error = ""
        self._stop = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client = None
        self.thread = threading.Thread(target=self._run, name="feishu-card-ws-%s" % label,
                                       daemon=True)   

    
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        """停掉这条连接(测试收尾 / 进程优雅退出用)。一次叫停可能被 SDK 吞掉,
        要确认停下来请用 stop_all(),它会反复叫停直到线程退出。"""
        self._stop.set()
        self._halt_loop()

    def status(self) -> dict:
        return {"app_id": (self.app.get("app_id") or "").strip(), "state": self.state,
                "attempts": self.attempts, "last_error": self.last_error}

    
    def _halt_loop(self) -> None:
        """叫停**当前这一轮**。"""
        self._halt(self._loop, self._client)

    @staticmethod
    def _halt(loop, client) -> None:
        """让这一轮的 client.start() 结束。

        ★ 光 loop.stop() 不够:SDK 的 start() 把第一次 run_until_complete(_connect())
          包在 `except Exception` 里,stop 恰好落在那里时抛的 RuntimeError 会被它当成
          「连接失败」吞掉,转头自己重连;两路重连并发还会漏掉 SDK 的 asyncio.Lock,
          之后点击照常进业务处理器、回包却永远发不出去。
          先把 `_auto_reconnect` 关掉,SDK 的异常分支就会把错误抛出来,start() 必然返回。
          (审查复现:fake 服务 + 首次换地址慢 1s + 看门狗在此时叫停。)
        """
        if client is not None:
            try:
                client._auto_reconnect = False
            except Exception:                               # noqa: BLE001
                pass
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass                                        

    def _run(self) -> None:
        delay = RETRY_MIN_SECONDS
        while not self._stop.is_set():
            
            
            try:
                self.attempts += 1
                began = time.monotonic()
                try:
                    self._run_once()
                    error = "client.start() 意外返回"        
                except Exception as e:                      # noqa: BLE001
                    error = "%s: %s" % (type(e).__name__, e)
                finally:
                    loop, client = self._loop, self._client
                    self._loop = self._client = None
                    self._close_socket(client, loop)
                    _THREAD_LOOP.discard()
                if self._stop.is_set():
                    break
                if time.monotonic() - began >= STABLE_SECONDS:
                    delay = RETRY_MIN_SECONDS
                self.state, self.last_error = "retrying", error
                _log(f"[feishu-card] 长连接中断({self.label}):{error} —— "
                     f"{delay:.0f}s 后第 {self.attempts + 1} 次尝试;"
                     f"恢复前该应用的卡片按钮与机器人菜单无响应")
            except Exception as e:                          # noqa: BLE001
                _log(f"[feishu-card] 重连循环内部异常({self.label},继续): {e}")
            if self._stop.wait(delay):
                break
            delay = min(delay * 2, RETRY_MAX_SECONDS)
        self.state = "stopped"

    def _run_once(self) -> None:
        
        loop = self._loop = _THREAD_LOOP.current()
        if self._stop.is_set():
            return
        client = self._client = _build_client(self.app, self.log_level)
        
        
        
        client.on_reconnecting = lambda: _log(f"[feishu-card] 长连接断开,SDK 开始重连({self.label})")
        client.on_reconnected = lambda: _log(
            f"[feishu-card] 长连接已重连({self.label}) conn_id={getattr(client, '_conn_id', '')}")
        _log("[feishu-card] 长连接启动(%s, role=%s, log_level=%s, 第 %d 次)"
             % (self.label, REQUIRED_ROLE, self.log_level, self.attempts))
        watchdog = threading.Thread(target=self._watch, args=(client, loop),
                                    name="feishu-card-watch-%s" % self.label, daemon=True)
        watchdog.start()
        if self._stop.is_set():          
            return
        client.start()                                      

    @staticmethod
    def _close_socket(client, loop) -> None:
        """重建前先把上一轮的 websocket 关掉。

        不关的话飞书那边这个应用同时挂着新旧两条连接,事件可能被派给已经没人
        处理的旧连接 —— 又是一种「点了没反应、日志里什么都没有」。
        直接关 socket、不走 SDK 的 _disconnect:后者要拿 SDK 的 asyncio.Lock,
        而 1.6.5 的 _connect 有一条提前 return 的路径不释放这把锁,会卡死在这里。
        """
        conn = getattr(client, "_conn", None) if client is not None else None
        if conn is None or loop is None or loop.is_closed() or loop.is_running():
            return
        try:
            loop.run_until_complete(asyncio.wait_for(conn.close(), 5))
        except Exception:                                   # noqa: BLE001
            pass

    def _watch(self, client, loop) -> None:
        """看门狗:连接断开太久、SDK 自己没连回来,就叫停这一轮,交给 _run 重建。

        ★ 叫停之后**不走开**,一直盯到这一轮真的结束为止,没结束就再叫。
          只叫一次的话,万一被 SDK 吞掉(见 _halt)或者连接线程正卡在同步调用里,
          看门狗已经退出,这条连接就又回到「静默失联到进程重启」。
        ★ 盯的是**自己这一轮的** loop/client(参数传进来),不是 self._loop:
          赶上重建交接的瞬间,self._loop 可能已经是下一轮的新循环,停错了会误杀新连接。
        """
        down_since = time.monotonic()
        announced = False
        halted = 0
        while not self._stop.wait(WATCH_INTERVAL_SECONDS):
            try:
                if loop.is_closed() or self._loop is not loop:
                    return                                  
                if halted:
                    halted += 1
                    if halted % 4 == 0:
                        _log(f"[feishu-card] 长连接({self.label})叫停 {halted} 次仍未结束,"
                             f"连接线程可能卡在同步调用里;继续叫停")
                    self._halt(loop, client)
                    continue
                if getattr(client, "_conn", None) is not None:
                    if not announced:
                        _log(f"[feishu-card] 长连接已连上({self.label})")
                        announced = True
                    self.state, down_since = "connected", time.monotonic()
                    continue
                if self.state == "connected":
                    self.state = "disconnected"
                    _log(f"[feishu-card] 长连接断开({self.label}),等待 SDK 自动重连")
                if time.monotonic() - down_since >= STALE_SECONDS:
                    self.last_error = "断开超过 %.0fs 未恢复" % STALE_SECONDS
                    _log(f"[feishu-card] 长连接断开超过 {STALE_SECONDS:.0f}s 未恢复"
                         f"({self.label}),整条重建")
                    halted = 1
                    self._halt(loop, client)
            except Exception as e:                          # noqa: BLE001
                _log(f"[feishu-card] 看门狗内部异常({self.label},继续): {e}")


_CONNECTIONS: Dict[str, _Connection] = {}


def connection_status() -> Dict[str, dict]:
    """各条长连接的当前状态(排查「点了没反应」时先看这个)。"""
    return {label: conn.status() for label, conn in _CONNECTIONS.items()}


def stop_all(timeout: float = 15.0) -> list:
    """停掉本进程所有长连接,返回**没停下来**的那几条的 label(正常应为空)。

    一次叫停可能被 SDK 吞掉(见 _Connection._halt),所以这里反复叫停直到线程退出。
    停不下来的留在 _CONNECTIONS 里并打日志 —— 不假装清干净了。
    """
    conns = list(_CONNECTIONS.items())
    for _label, conn in conns:
        conn.stop()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(c.thread.is_alive() for _l, c in conns):
        for _label, conn in conns:
            if conn.thread.is_alive():
                conn._halt_loop()
                conn.thread.join(timeout=0.2)
    survivors = [label for label, conn in conns if conn.thread.is_alive()]
    for label, conn in conns:
        if label not in survivors and _CONNECTIONS.get(label) is conn:
            del _CONNECTIONS[label]
    if survivors:
        _log(f"[feishu-card] 这些长连接在 {timeout:.0f}s 内没有停下来: {survivors}")
    return survivors


def _launch(app: dict, *, label: str, log_level: str) -> None:
    """给一个应用起一条卡片回调长连接(守护线程 + 自动重连)。"""
    _isolate_sdk_loop()          
    conn = _Connection(app, label=label, log_level=log_level)
    _CONNECTIONS[label] = conn
    conn.start()


def _plan(candidates) -> list:
    """决定真正要起哪几条。`candidates` 按优先级排好:[(label, app), ...]。

    ★ 同一个飞书应用只起一条。两条连到同一个 app_id,飞书会把事件分给其中一条,
      另一条的处理器就会随机漏掉点击 —— 而且在哪条上漏,查日志也看不出规律。
      这正是 09-21 那种「一段凭据被两个用途复用」的配置事故会造成的样子。
    """
    chosen, seen = [], {}
    for label, app in candidates:
        app_id = (app.get("app_id") or "").strip()
        if app_id and app_id in seen:
            _log(f"[feishu-card] 跳过长连接 {label}:app_id 与 {seen[app_id]} 相同({app_id})。"
                 f"同一个应用只能有一条长连接,请检查 {label} 的凭据配置")
            continue
        seen[app_id] = label
        chosen.append((label, app))
    return chosen


def start() -> bool:
    """按需启动主应用、OPS 及历史运营总监长连接，返回是否启动了任意一条。

    幂等:重复调用只启动一次(uvicorn --reload 之类会重复触发 startup)。
    整段 fail-soft —— 长连接连不上不能让 scheduler 进程起不来,
    定时任务比卡片按钮重要得多。连不上的那条自己在后台退避重试。

    连接共用动作分发表；寻源复用主应用，旧 OPS 卡仍按原连接 app_id 核验。
    """
    global _started
    candidates = []
    
    if should_run():
        candidates.append(("main", config.get("feishu") or {}))
    if should_run_ops():
        candidates.append(("ops", config.get("feishu_ops") or {}))
    if should_run_yyzj():
        candidates.append(("yyzj", _yyzj_app()))
    if not candidates:
        return False
    with _lock:
        if _started:
            return False
        _started = True

    chosen = _plan(candidates)
    if len(chosen) > 1 and not _isolate_sdk_loop():
        for label, _app in chosen[1:]:
            _log(f"[feishu-card] 跳过长连接 {label}:无法隔离 SDK 事件循环,"
                 f"同进程多起一条会和 {chosen[0][0]} 抢循环(2026-09-22 事故)")
        chosen = chosen[:1]
    elif chosen:
        _isolate_sdk_loop()     

    level = (_cfg().get("log_level") or "INFO").upper()
    for label, app in chosen:
        _launch(app, label=label, log_level=level)
    return True
