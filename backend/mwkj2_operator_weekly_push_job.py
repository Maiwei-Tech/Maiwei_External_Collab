
"""See the collaboration README for environment and data scope."""
import calendar
import os
import sys
import traceback
from datetime import date, datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "mwkj2_api"))

RISK_CODES = {"warning", "remediation_1", "remediation_2", "elimination"}
LADDER = ["normal", "warning", "remediation_1", "remediation_2", "elimination"]
LADDER_LABELS = ["正常", "预警", "整改1", "整改2", "淘汰"]
CONSEQUENCES = {
    "warning": "再有一周利润有效下降 → 暂停上新，进入整改第1周",
    "remediation_1": "本周利润仍降 → 整改第2周；两周整改无效 → 列入淘汰名单",
    "remediation_2": "本周利润仍降 → 列入淘汰名单，由管理层执行",
    "elimination": "已列入淘汰候选，等待管理层执行",
}
HEADER_TEMPLATE = {
    "warning": "orange", "remediation_1": "red", "remediation_2": "red",
    "elimination": "carmine", "observe": "blue", "relaxed": "green", "normal": "green",
}


def _money(v):
    return "¥" + format(round(float(v or 0)), ",")


def _md(text):
    return {"tag": "div", "text": {"tag": "lark_md", "content": text}}


def _fields(pairs):
    return {"tag": "div", "fields": [
        {"is_short": True, "text": {"tag": "lark_md", "content": f"**{k}**\n{v}"}}
        for k, v in pairs
    ]}


def build_operator_card(row, as_of_str, portal_url=""):
    """一位运营的周状态交互卡片。风险者压力版,达标向好者正反馈版。"""
    gov = row.get("governance") or {}
    a = row.get("absolute") or {}
    name = row.get("operator_name")
    code = gov.get("code") or "normal"
    label = gov.get("label") or "正常"
    risk = code in RISK_CODES
    streak = int(gov.get("streak") or 0)

    elements = []

    target, mtd = a.get("current_target"), a.get("mtd")
    if target is not None and mtd is not None:
        as_of_d = date.fromisoformat(as_of_str)
        days_left = calendar.monthrange(as_of_d.year, as_of_d.month)[1] - as_of_d.day
        gap = float(target) - float(mtd)
        if gap > 0:
            pairs = [("本月进度", f"{_money(mtd)} / {_money(target)}"),
                     ("还差", f"<font color='red'>**{_money(gap)}**</font>"),
                     ("距月底结算", f"**{days_left} 天**")]
            if a.get("required_daily") is not None:
                pairs.append(("需日均",
                              f"{_money(a['required_daily'])}(当前 {_money(a.get('recent_daily'))})"))
            elements.append(_fields(pairs))
        else:
            elements.append(_fields([
                ("本月进度", f"{_money(mtd)} / {_money(target)}"),
                ("结果", "<font color='green'>**已达标，保持住**</font>")]))
    else:
        elements.append(_md("本月:观察期，无利润目标(第 5 周起考核)"))

    
    policy = row.get("policy") or {}
    if policy.get("action") and policy.get("action") not in ("正常经营", "观察"):
        color = "red" if policy.get("tone") == "bad" else "orange"
        elements.append(_md(
            f"<font color='{color}'>**【{policy.get('status')}】{policy.get('action')}**</font>"))

    if streak or risk:
        idx = LADDER.index(code) if code in LADDER else 0
        dots = "".join(("🔴" if i == idx else "🟠") if i <= idx else "⚪"
                       for i in range(len(LADDER)))
        steps = 4 - idx
        ladder_text = "已在淘汰候选" if steps <= 0 else f"距淘汰名单还有 **{steps} 步**"
        parts = [f"{dots}  {ladder_text}"]
        if streak:
            parts.append(f"利润连降 **{streak}** 周")
        elements.append(_md("状态阶梯:" + " · ".join(parts) +
                            f"\n({' → '.join(LADDER_LABELS)})"))
    if risk and CONSEQUENCES.get(code):
        elements.append(_md(f"<font color='red'>**{CONSEQUENCES[code]}**</font>"))

    if a.get("next_target"):
        extra = (f" · 预测 {_money(a['next_projected_profit'])}"
                 if a.get("next_projected_profit") is not None else "")
        elements.append(_md(f"**下月目标** M{a.get('next_assess_month')} = "
                            f"{_money(a['next_target'])}{extra}"))

    talking = str(row.get("talking_point") or "")
    if "建议：" in talking:
        elements.append({"tag": "hr"})
        elements.append(_md(f"💡 **建议**:{talking.split('建议：')[-1]}"))

    if portal_url:
        elements.append({"tag": "action", "actions": [{
            "tag": "button", "type": "primary" if risk else "default",
            "text": {"tag": "plain_text", "content": "查看 12 周明细与考核指南"},
            "url": f"{portal_url}/#/amz/weekly-trend",
        }]})
    elements.append({"tag": "note", "elements": [{
        "tag": "plain_text",
        "content": f"数据截至 {as_of_str} · 状态由系统按自然周自动判定 · 演示人员049的智能助手",
    }]})

    icon = "⚠️ " if risk else "✅ "
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": HEADER_TEMPLATE.get(code, "green"),
            "title": {"tag": "plain_text", "content": f"{icon}周趋势考核 · {name} · {label}"},
        },
        "elements": elements,
    }


def _resolve_uid(db, full_name):
    from auth.models import User
    from feishu.user_map import get_feishu_uid

    users = db.query(User).filter(User.full_name == full_name, User.is_active.is_(True)).all()
    if len(users) != 1:
        return None
    return get_feishu_uid(users[0].username)


def _is_scheduled_run(now: datetime) -> bool:
    return now.weekday() == 0 and now.hour == 8 and 30 <= now.minute <= 45


def main(*, force: bool = False, preview_to: str = "") -> int:
    now = datetime.now()
    if not preview_to and not force and not _is_scheduled_run(now):
        print(f"[operator-weekly-push] {now:%Y-%m-%d %H:%M} 非周一 08:35 时段，跳过初始启动")
        return 0

    from config import config
    from db_url import build_main_db_url
    import database

    database.init_db(build_main_db_url(config["database"], charset=False))
    db = database.SessionLocal()
    try:
        from auth.models import User
        from feishu.service import send_card
        from feishu.ops_client import EXPECTED_BOT_NAME, get_ops_client
        from mwkj2_api import inventory_router as ir

        ops_client = get_ops_client()
        portal_url = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
        print(f"[operator-weekly-push] sender={EXPECTED_BOT_NAME}")

        admin = (db.query(User)
                 .filter(User.is_active.is_(True), User.role.has(code="admin"))
                 .first())
        data = ir.puhuo_watchlist.__wrapped__(person=None, current_user=admin, db=db)
        rows, as_of = data.get("operators") or [], data.get("as_of")

        if preview_to:
            sample = next((r for r in rows
                           if (r.get("governance") or {}).get("code") in RISK_CODES), rows[0])
            card = build_operator_card(sample, as_of, portal_url)
            card["header"]["title"]["content"] = (
                f"【预览·样例={sample.get('operator_name')}】"
                + card["header"]["title"]["content"])
            uid = _resolve_uid(db, preview_to)
            if not uid:
                print(f"[operator-weekly-push] 预览失败:未解析到 {preview_to} 的飞书 user_id")
                return 1
            result = send_card(uid, card, client=ops_client)
            print(f"[operator-weekly-push] preview→{preview_to} ok={result.get('ok')} "
                  f"detail={result.get('message_id') or result.get('error')}")
            return 0 if result.get("ok") else 1

        sent = skipped = 0
        for r in rows:
            name = r.get("operator_name")
            uid = _resolve_uid(db, name)
            if not uid:
                print(f"[operator-weekly-push] 跳过 {name}: 未解析到飞书 user_id")
                skipped += 1
                continue
            try:
                result = send_card(uid, build_operator_card(r, as_of, portal_url),
                                   client=ops_client)
                if not result.get("ok"):
                    raise RuntimeError(result.get("error") or "飞书返回发送失败")
                sent += 1
            except Exception as exc:
                print(f"[operator-weekly-push] 发送失败 {name}: {exc!r}")
                skipped += 1
        print(f"[operator-weekly-push] {now:%Y-%m-%d} sent={sent} skipped={skipped}")
        return 0
    except Exception as exc:
        print(f"[operator-weekly-push] FAILED: {exc!r}\n{traceback.format_exc()}")
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    args = sys.argv[1:]
    preview = args[args.index("--preview") + 1] if "--preview" in args and args.index("--preview") + 1 < len(args) else ""
    raise SystemExit(main(force="--force" in args, preview_to=preview))
