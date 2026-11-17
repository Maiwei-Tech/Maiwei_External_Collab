
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List
import hashlib
import json
import requests

MAX_LIST = 20          


def _send_ops_card(user_id, card, message_key):
    from config import config
    cfg = config.get('feishu_ops') or {}
    if not cfg.get('enabled') or not cfg.get('app_id') or not cfg.get('app_secret'):
        raise RuntimeError('OPS 通知应用未配置，不回落到其他机器人')
    base = 'https://open.feishu.cn/open-apis'
    response = requests.post(base+'/auth/v3/tenant_access_token/internal',
        json={'app_id':cfg['app_id'],'app_secret':cfg['app_secret']},timeout=15)
    response.raise_for_status()
    data = response.json()
    if data.get('code') != 0 or not data.get('tenant_access_token'):
        raise RuntimeError('OPS 应用身份获取失败')
    headers = {'Authorization':'Bearer '+data['tenant_access_token']}
    response = requests.get(base+'/bot/v3/info/',headers=headers,timeout=15)
    response.raise_for_status()
    bot = response.json()
    if bot.get('code') != 0 or (bot.get('bot') or {}).get('app_name') != '演示人员049的智能助手':
        raise RuntimeError('OPS 机器人名称不匹配，拒绝发送')
    response = requests.post(base+'/im/v1/messages',params={'receive_id_type':'user_id'},
        headers=headers,json={'receive_id':user_id,'msg_type':'interactive',
                              'content':json.dumps(card,ensure_ascii=False),'uuid':message_key},timeout=15)
    response.raise_for_status()
    if response.json().get('code') != 0:
        raise RuntimeError('OPS 批次结果通知发送失败')
    return (response.json().get('data') or {}).get('message_id')


def _card(batch: Dict[str, Any], done: List[Dict[str, Any]],
          need_image: List[Dict[str, Any]], failed: List[Dict[str, Any]]) -> Dict[str, Any]:
    bid = batch.get("id")
    fname = batch.get("file_name") or ""
    total = len(done) + len(need_image) + len(failed)

    head = (f"**批次 #{bid}** {fname}\n"
            f"本轮 {total} 行:**已建成 {len(done) + len(need_image)}** "
            f"(其中 **{len(need_image)} 条待补资料**) · 失败 {len(failed)}")

    els: List[Dict[str, Any]] = [{"tag": "markdown", "content": head}]

    if need_image:
        rows = need_image[:MAX_LIST]
        body = "\n".join(
            f"· `{r.get('msku') or r.get('source_sku')}` — {r.get('shop_name') or ''} "
            f"{r.get('source_sku') or ''}" for r in rows)
        more = f"\n…共 {len(need_image)} 条" if len(need_image) > MAX_LIST else ""
        els += [
            {"tag": "hr"},
            {"tag": "markdown",
             "content": "**⚠ 下面这些已经建成、ASIN 已分配,但还没有主图**\n"
                        "Amazon 会以 18320 压制、前台看不到,**去卖家后台补上合规主图就会转正**:\n\n"
                        + body + more},
        ]

    if failed:
        rows = failed[:10]
        body = "\n".join(
            f"· `{r.get('source_sku')}` {r.get('shop_name') or ''} — "
            f"{(r.get('note') or '')[:80]}" for r in rows)
        more = f"\n…共 {len(failed)} 条" if len(failed) > 10 else ""
        els += [
            {"tag": "hr"},
            {"tag": "markdown", "content": "**✗ 这些没建成,需要处理后重跑**\n\n" + body + more},
        ]

    els.append({"tag": "note", "elements": [{"tag": "plain_text",
                "content": "「已建成」= Amazon 已分配 ASIN。带「待补资料」的还不能卖,"
                           "补完主图后在工作台点「重跑待补图行」或直接在后台改都行。"}]})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "green" if not failed else "orange",
            "title": {"tag": "plain_text",
                      "content": f"✅ 批量建 Listing 跑完 — 建成 {len(done) + len(need_image)} 条"
                                 + (f",{len(need_image)} 条待补资料" if need_image else "")},
        },
        "elements": els,
    }


def notify_batch_done(engine, batch_id: int, log=print) -> bool:
    """跑完一批就发。返回是否真的发出去了。**任何异常都吞掉**,不影响建品。"""
    try:
        from . import store
        from listing.services.artwork_assign import _lookup_designer_user_id

        batch = store.get_batch(engine, batch_id)
        if not batch:
            return False
        rows = store.list_rows(engine, batch_id)
        done = [r for r in rows if r.get("status") == "done"]
        need = [r for r in rows if r.get("status") == "need_image"]
        failed = [r for r in rows if r.get("status") == "failed"]
        if not (done or need or failed):
            return False

        who = (batch.get("uploader") or "").strip()
        if not who:
            log("    ★ 这一批没记上传人,飞书通知跳过")
            return False
        uid = _lookup_designer_user_id(engine, who)
        if not uid:
            log(f"    ★ 上传人「{who}」在 user_ids 里查不到,飞书通知跳过")
            return False

        card = _card(batch, done, need, failed)
        unsubmitted = sum(r.get('status') == 'previewed' for r in rows)
        uncertain = sum(r.get('status') in ('checking','accepted') for r in rows)
        if unsubmitted or uncertain:
            card['elements'].insert(1, {'tag':'markdown','content':
                f'另外：仅预检未提交 {unsubmitted} 行；提交结果待核实 {uncertain} 行（不自动重发）。'})
        message_key = hashlib.sha256(f"bulk:{batch_id}:{batch.get('run_requested_at')}".encode()).hexdigest()[:40]
        _send_ops_card(uid, card, message_key)
        log(f"    √ 已飞书通知 {who}:建成 {len(done)+len(need)} 条"
            f"({len(need)} 条待补资料),失败 {len(failed)} 条")
        return True
    except Exception as exc:                                  # noqa: BLE001
        log(f"    ★ 飞书通知失败(不影响建品结果):{type(exc).__name__}: {exc}")
        return False
