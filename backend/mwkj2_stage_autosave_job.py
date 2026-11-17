
"""今日清单「过期动作自动入账」定时任务(独立脚本)。

每天早上 8:35 调用一次:把最新备货快照里"动作日期早于昨天"的采购/发货动作
自动保存进 restock_stage_action_log + 回写 ops_actual_advice。

- 记录人 created_by = 该行对应店铺的运营(operator_name),不是登录人。
- 发货计划(sku_details)优先于采购计划(erp_purchase_plans);动作日期严格早于昨天才写。
- 幂等:只处理 ops_actual_advice 为空(未保存过)的行,重复跑不会重复写。
- 只写业务库这两处(restock 表 + 动作日志),不消费队列、不注册 scheduler、不发飞书。
"""
import os
import sys
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "mwkj2_api"))


def main() -> int:
    from config import config
    from db_url import build_main_db_url
    import database

    database.init_db(build_main_db_url(config["database"], charset=False))
    try:
        import inventory_router as ir

        res = ir._run_stage_autosave(date.today(), dry_run=False)
        fix = ir._correct_shipped_to_arrived(date.today(), dry_run=False)
        print("[stage-autosave] %s snapshot=%s saved=%s arrived_fixed=%s" % (
            date.today(), res.get("snapshot_date"), res.get("saved"), fix.get("fixed")))
        return 0
    except Exception as exc:  
        print("[stage-autosave] FAILED: %r" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
