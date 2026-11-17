from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit

import anyio
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse


@dataclass(frozen=True)
class Settings:
    secret: str = field(repr=False)
    upstream: str
    origin: str


def settings() -> Settings:
    secret = os.getenv("JUKEBOX_SSO_SECRET", "")
    upstream = os.getenv("JUKEBOX_UPSTREAM_URL", "").strip().rstrip("/")
    public = os.getenv("JUKEBOX_PUBLIC_URL", "").strip()
    try:
        target, page = urlsplit(upstream), urlsplit(public)
        valid = (
            32 <= len(secret.encode("utf-8")) <= 4096
            and target.scheme in {"http", "https"} and target.hostname and target.port == 8790
            and not (target.username or target.password or target.path or target.query or target.fragment)
            and page.scheme in {"http", "https"} and page.hostname and page.path == "/music/"
            and not (page.username or page.password or page.query or page.fragment)
            and not re.search(r"[\x00-\x20\x7f]", upstream + public)
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(503, "点歌服务尚未配置完成，请联系管理员检查访客地址和员工登录配置")
    return Settings(secret, upstream, f"{page.scheme}://{page.netloc}")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def sign_ticket(user_id: int, name: str, cfg: Settings) -> str:
    name = name.strip()
    if not name or len(name.encode("utf-16-le")) // 2 > 24 or re.search(r"[\x00-\x1f\x7f]", name):
        raise HTTPException(422, "员工姓名需为1至24字且不含控制字符，请联系管理员核对账号资料")
    now = int(time.time())
    body = _b64(json.dumps({"v": 1, "sub": f"portal:{user_id}", "name": name,
                           "iat": now, "exp": now + 60, "nonce": secrets.token_urlsafe(24)},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(cfg.secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64(signature)}"


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(45, connect=3, write=10, pool=3),
                             follow_redirects=False, trust_env=False)


_shared_client: httpx.AsyncClient | None = None


def shared_client() -> httpx.AsyncClient:
    """长连接客户端,给员工 ERP 那条热路径用(每进程一个)。

    页面可见时每 3 秒轮询一次队列,原先每次调用都新建再丢弃一整个连接池 ——
    等于每人每秒对声屿重开几次 TCP,而且连接数随在线人数线性涨。

    ⚠️ 访客代理 `proxy_guest` 必须继续用 `new_client()` 各建各的:
    它会把连接交给 SSE 流式响应、由那个响应负责 `aclose()`。
    共用的客户端一旦被那条路关掉,所有人的在途请求一起断。
    """
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = new_client()
    return _shared_client


def reset_shared_client() -> None:
    """丢掉缓存的客户端。测试用(它们打桩的是 `new_client`);应用运行期不调用。"""
    global _shared_client
    _shared_client = None


async def check_sso(client: httpx.AsyncClient, cfg: Settings, headers: dict) -> httpx.Response:
    response = await client.get(cfg.upstream + "/api/jukebox/session", headers=headers, timeout=5)
    try:
        data = response.json()
        sso = data["sso"]
        valid = (response.status_code == 200 and data.get("role") in {"guest", "anonymous"}
                 and sso["enabled"] is True and sso["required"] is True
                 and cfg.origin in sso["parentOrigins"])
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise HTTPException(503, "声屿尚未启用匹配网站的强制员工登录，请联系管理员检查 SSO 配置")
    return response


def upstream_error() -> HTTPException:
    return HTTPException(502, "暂时无法连接声屿，请确认音乐电脑已开机且8790访客服务已启动")


def _allowed(method: str, path: str) -> bool:
    if method == "GET":
        return path in {"session", "room", "search", "events"}
    if method == "POST":
        return path in {"session/sso", "queue"}
    return method == "DELETE" and re.fullmatch(r"queue/[A-Za-z0-9_-]{1,128}", path) is not None


def _cookie(value: str, cfg: Settings) -> str:
    cookie = SimpleCookie()
    try:
        cookie.load(value)
        item = cookie["sonic_guest"]
        valid = (len(cookie) == 1 and item["path"] == "/music/api/jukebox" and not item["domain"]
                 and item["httponly"] and item["samesite"].lower() == "strict"
                 and (not cfg.origin.startswith("https:") or item["secure"]))
    except (KeyError, ValueError, CookieError):
        valid = False
    if not valid:
        raise HTTPException(502, "声屿登录Cookie配置不匹配，请检查公开地址与HTTPS配置")
    return value


async def _close_connection(client: httpx.AsyncClient, response: httpx.Response | None):
    
    with anyio.CancelScope(shield=True):
        try:
            if response is not None:
                await response.aclose()
        finally:
            await client.aclose()


class _EventResponse(StreamingResponse):
    def __init__(self, client: httpx.AsyncClient, upstream: httpx.Response, headers: dict):
        self.client, self.upstream = client, upstream
        super().__init__(self.events(), media_type="text/event-stream", headers=headers)

    async def events(self):
        try:
            async for chunk in self.upstream.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            return

    async def __call__(self, scope, receive, send):
        
        try:
            await super().__call__(scope, receive, send)
        finally:
            await _close_connection(self.client, self.upstream)


async def proxy_guest(request: Request, path: str) -> Response:
    if not _allowed(request.method, path):
        raise HTTPException(404, "接口不存在")
    cfg = settings()
    origin = request.headers.get("origin")
    if (request.headers.get("sec-fetch-site") == "cross-site"
            or (origin and origin not in {cfg.origin, str(request.base_url).rstrip("/")})
            or (request.method != "GET" and not origin)):
        raise HTTPException(403, "不允许来自其他网站的请求")
    headers = {"origin": cfg.origin, "accept-encoding": "identity"}
    guest = request.cookies.get("sonic_guest", "")
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,4096}", guest):
        headers["cookie"] = "sonic_guest=" + guest
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 16384:
            raise HTTPException(413, "请求内容过长")
    if request.method == "POST":
        headers["content-type"] = request.headers.get("content-type", "")
    client = new_client()
    response = None
    handed_to_stream = False
    try:
        checked = await check_sso(client, cfg, headers)
        if path == "session":
            return Response(checked.content, status_code=200, media_type="application/json",
                            headers={"Cache-Control": "no-store"})
        url = httpx.URL(cfg.upstream + "/api/jukebox/" + path,
                        query=request.scope.get("query_string", b""))
        response = await client.send(client.build_request(request.method, url, headers=headers, content=bytes(body)), stream=True)
        if 300 <= response.status_code < 400:
            raise HTTPException(502, "声屿返回了非预期跳转，已停止转发")
        out = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if response.headers.get("set-cookie"):
            if path != "session/sso":
                raise HTTPException(502, "声屿返回了非预期登录Cookie")
            out["Set-Cookie"] = _cookie(response.headers["set-cookie"], cfg)
        content_type = response.headers.get("content-type", "application/json")
        if path == "events" and response.status_code == 200:
            if not content_type.startswith("text/event-stream"):
                raise HTTPException(502, "声屿未返回实时队列数据")
            out.update({"X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform"})

            stream = _EventResponse(client, response, out)
            handed_to_stream = True
            return stream
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > 2 * 1024 * 1024:
                raise HTTPException(502, "声屿响应超出大小限制")
        return Response(bytes(content), status_code=response.status_code, media_type=content_type, headers=out)
    except httpx.HTTPError:
        raise upstream_error() from None
    finally:
        if not handed_to_stream:
            await _close_connection(client, response)
