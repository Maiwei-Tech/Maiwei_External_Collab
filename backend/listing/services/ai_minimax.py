"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import json
import base64
from typing import Any, Dict, List, Optional

import requests


def _get_api_key() -> Optional[str]:
    return os.environ.get("LISTING_MINIMAX_API_KEY") or os.environ.get("MINIMAX_API_KEY")


def is_configured() -> bool:
    return bool(_get_api_key())


def _fetch_image_inline(url: str, *, timeout: int = 15) -> Optional[Dict[str, str]]:
    """URL → {mimeType, data: base64 string} 或 None"""
    if not url or not isinstance(url, str):
        return None
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        
        if host == "open.feishu.cn" and parsed.path.startswith("/open-apis/drive/v1/medias/"):
            from listing.services import feishu_listing as fsl
            content_type, buf = fsl.download_image(url)
            mime = (content_type or "image/jpeg").split(";")[0]
            return {"mimeType": mime, "data": base64.b64encode(buf).decode("ascii")}
        if parsed.scheme in ("http", "https"):
            r = requests.get(url, timeout=timeout)
            r.raise_for_status()
            mime = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
            if not mime.startswith("image/"):
                return None
            return {"mimeType": mime, "data": base64.b64encode(r.content).decode("ascii")}
    except Exception:
        return None
    return None


def call_minimax(
    prompt: str,
    *,
    image_urls: Optional[List[str]] = None,
    model: Optional[str] = None,
    max_tokens: int = 16384,
    temperature: float = 0.6,
    timeout: int = 60,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    key = _get_api_key()
    if not key:
        raise RuntimeError("LISTING_MINIMAX_API_KEY (or MINIMAX_API_KEY) 未配置")
    host = os.environ.get("LISTING_MINIMAX_API_HOST") or "https://api.minimaxi.com"
    model = model or os.environ.get("LISTING_MINIMAX_MODEL") or "MiniMax-M2.7-Highspeed"

    images_used = 0
    image_urls = [u for u in (image_urls or []) if isinstance(u, str) and u][:4]
    if image_urls:
        
        parts: List[Dict[str, Any]] = []
        for url in image_urls:
            img = _fetch_image_inline(url)
            if img:
                parts.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{img['mimeType']};base64,{img['data']}"},
                })
                images_used += 1
        parts.append({"type": "text", "text": prompt})
        content: Any = parts
    else:
        content = prompt

    def _stream_once(max_tok: int) -> tuple:
        """跑一次流式生成,返回 (原始文本含<think>, finish_reason, usage|None)。"""
        req_body = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "max_completion_tokens": max_tok,
            "temperature": temperature,
            
            
            
            "stream": True,
        }
        collected: List[str] = []
        finish: Optional[str] = None
        usage: Optional[Dict[str, Any]] = None
        with requests.post(
            f"{host}/v1/chat/completions",
            json=req_body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            timeout=timeout,
            stream=True,
        ) as res:
            if res.status_code != 200:
                try:
                    j = res.json()
                except Exception:
                    j = {}
                msg = (j.get("error") or {}).get("message") or f"HTTP {res.status_code}"
                raise RuntimeError(f"MiniMax error: {msg}")
            for raw in res.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                line = raw[5:].strip() if raw.startswith("data:") else raw.strip()
                if not line or line == "[DONE]":
                    if line == "[DONE]":
                        break
                    continue
                try:
                    chunk = json.loads(line)
                except Exception:
                    continue
                br = chunk.get("base_resp")
                if br and br.get("status_code") not in (0, None):
                    raise RuntimeError(f"MiniMax error: {br.get('status_msg') or 'unknown'}")
                
                if isinstance(chunk.get("usage"), dict) and chunk["usage"].get("total_tokens"):
                    usage = chunk["usage"]
                choice = (chunk.get("choices") or [{}])[0]
                fr = choice.get("finish_reason")
                if fr:
                    finish = fr
                delta = (choice.get("delta") or {}).get("content")
                if delta is None:
                    
                    delta = (choice.get("message") or {}).get("content")
                if delta:
                    collected.append(delta)
        return "".join(collected), finish, usage

    usages: List[Dict[str, Any]] = []
    raw_text, finish, u0 = _stream_once(max_tokens)
    if u0:
        usages.append(u0)
    
    
    
    if finish == "length" and max_tokens < 32768:
        retry_text, retry_finish, u1 = _stream_once(min(max_tokens * 2, 32768))
        if u1:
            usages.append(u1)  
        if len(retry_text) >= len(raw_text):
            raw_text, finish = retry_text, retry_finish
    text = raw_text
    
    text = re.sub(r"<think>[\s\S]*?</think>\s*", "", text)
    
    text = re.sub(r"<think>[\s\S]*$", "", text)
    usage_sum = None
    if usages:
        usage_sum = {
            "prompt_tokens": sum(int(u.get("prompt_tokens") or 0) for u in usages),
            "completion_tokens": sum(int(u.get("completion_tokens") or 0) for u in usages),
            "total_tokens": sum(int(u.get("total_tokens") or 0) for u in usages),
        }
    return {"text": text.strip(), "imagesUsed": images_used, "model": model,
            "truncated": (finish == "length"), "usage": usage_sum}
