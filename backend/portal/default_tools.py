"""Default internal portal tools seeded by explicit empty-database bootstrap.

These rows make small built-in Vue tools discoverable from the database-driven
Tools page. The seed is intentionally idempotent and preserves admin changes
made in Tool Management. A small allowlisted label migration may update an old
default name when the route's product meaning changes.
"""

from sqlalchemy import text


LUNCH_ROULETTE_ROUTE = "/lunch-roulette/index"
PROFIT_CALCULATOR_ROUTE = "/profit-calculator/index"
OPS_TOOLBOX_ROUTE = "/ops-toolbox/index"
DOCUMENT_CENTER_ROUTE = "/document-center/index"
IMAGE_SEARCH_ROUTE = "/image-search/index"
COMPANY_CALENDAR_ROUTE = "/company-calendar/index"
FBA_INBOUND_ROUTE = "/fba-inbound/index"
DOCUMENT_CENTER_OLD_DEFAULT_NAME = "文档中心"
DOCUMENT_CENTER_PREVIOUS_DEFAULT_NAME = "自动化流程指南"
DOCUMENT_CENTER_OLD_DEFAULT_DESCRIPTION = "公司飞书云文档链接集中目录,按类型/分类检索(管理员收录)"



DISC_START_URL = "/#/disc/start"
MBTI_START_URL = "/#/mbti/start"
EXAM_START_URL = "/#/exam/start"


DEFAULT_INTERNAL_TOOLS = [
    {
        "name": "提交数字化需求", "url": None, "iframe_app_id": None,
        "route": "/digital-requests/index", "icon": "ep/notebook", "category": "效率工具",
        "description": "向数字化部门提交需求，在我的需求中跟进进度、补充资料与验收",
        "sort": 88, "pinned_to_menu": False, "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "FBA 发货前检查",
        "url": None, "iframe_app_id": None,
        "route": "/fba-precheck/index", "icon": "ri/search-line",
        "category": "运营工具",
        "description": "上传未装箱的计划表，检查商品编码、包装资料和 Amazon 入仓资格",
        "sort": 96, "pinned_to_menu": False, "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "FBA 税金单上传",
        "url": None, "iframe_app_id": None,
        "route": "/fba-tax-upload/index", "icon": "ri/file-pdf-line",
        "category": "运营工具",
        "description": "批量上传 PDF 到 NAS 的 FBA税金单目录，保留原文件名，同名不覆盖",
        "sort": 97, "pinned_to_menu": False, "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "羽毛球报名",
        "url": None,
        "iframe_app_id": None,
        "route": "/badminton/index",
        "icon": "ri/team-line",
        "category": "公司活动",
        "description": "迈为科技第一届羽毛球赛 · 混双 / 女双",
        "sort": 90,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": True,
    },
    {
        "name": "产品图像搜索",
        "url": None,
        "iframe_app_id": None,
        "route": IMAGE_SEARCH_ROUTE,
        "icon": "ep:picture",
        "category": "AI 工具",
        "description": "上传或粘贴产品图，查找图库中的相似商品",
        "sort": 96,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "今天中午吃什么",
        "url": None,
        "iframe_app_id": None,
        "route": LUNCH_ROULETTE_ROUTE,
        "icon": None,
        "category": "趣味工具",
        "description": "从一大池中国外卖午餐里随机 roll 一个",
        "sort": 90,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": True,
    },
    {
        "name": "毛利计算器",
        "url": None,
        "iframe_app_id": None,
        "route": PROFIT_CALCULATOR_ROUTE,
        "icon": None,
        "category": "运营工具",
        "description": "UK / EU / CA / AU 铺货选品毛利、尾程与 ROI 测算",
        "sort": 91,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "运营工具箱",
        "url": None,
        "iframe_app_id": None,
        "route": OPS_TOOLBOX_ROUTE,
        "icon": None,
        "category": "运营工具",
        "description": "多币种一换多 / 单位换算 / 体积重计费重 / 时区联络对照",
        "sort": 92,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": True,
    },
    {
        "name": "全流程指南",
        "url": None,
        "iframe_app_id": None,
        "route": DOCUMENT_CENTER_ROUTE,
        "icon": None,
        "category": "效率工具",
        "description": "选品到发货的跨系统自动化入口、流程说明和新人培训路径",
        "sort": 93,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": True,
    },
    {
        "name": "公司日历",
        "url": None,
        "iframe_app_id": None,
        "route": COMPANY_CALENDAR_ROUTE,
        "icon": "ri/calendar-line",
        "category": "效率工具",
        "description": "公司作息安排 · 放假 / 调休补班 / 农历节气",
        "sort": 89,
        "pinned_to_menu": True,
        "open_mode": "internal",
        "grant_department_acl": True,
    },
    {
        "name": "DISC 性格测评",
        "url": DISC_START_URL,
        "iframe_app_id": None,
        "route": None,
        "icon": None,
        "category": "招聘工具",
        "description": "候选人 DISC 行为风格测评入口 · 公开链接免登录,新标签打开",
        "sort": 94,
        "pinned_to_menu": False,
        "open_mode": "newtab",
        "grant_department_acl": True,
    },
    {
        "name": "MBTI 性格测评",
        "url": MBTI_START_URL,
        "iframe_app_id": None,
        "route": None,
        "icon": None,
        "category": "招聘工具",
        "description": "候选人 MBTI 十六型性格测评入口 · 公开链接免登录,新标签打开",
        "sort": 94,
        "pinned_to_menu": False,
        "open_mode": "newtab",
        "grant_department_acl": True,
    },
    {
        "name": "招聘考试",
        "url": EXAM_START_URL,
        "iframe_app_id": None,
        "route": None,
        "icon": None,
        "category": "招聘工具",
        "description": "候选人在线笔试答题入口 · 公开链接免登录,新标签打开",
        "sort": 95,
        "pinned_to_menu": False,
        "open_mode": "newtab",
        "grant_department_acl": True,
    },
    {
        
        
        "name": "FBA补货入库",
        "url": None,
        "iframe_app_id": None,
        "route": FBA_INBOUND_ROUTE,
        "icon": "ri/truck-line",
        "category": "运营工具",
        "description": "上传发货计划表，自动在 Amazon 创建 FBA 入仓计划与货件，并取回箱标",
        "sort": 95,
        "pinned_to_menu": False,
        "open_mode": "internal",
        "grant_department_acl": False,
    },
    {
        "name": "FBA 自动服务任务", "url": None, "iframe_app_id": None,
        "route": "/fba-automation/index", "icon": "ri/task-line", "category": "运营工具",
        "description": "查询自动货件、箱标、发票及审批评论，核实远端结果并恢复失败步骤",
        "sort": 96, "pinned_to_menu": False, "open_mode": "internal",
        "grant_department_acl": False,
    }
]


def _insert_ignore_acl_sql(dialect_name: str) -> str:
    if dialect_name == "postgresql":
        return (
            "INSERT INTO tool_dept_acl (tool_id, department_id) "
            "VALUES (:tool_id, :department_id) "
            "ON CONFLICT (tool_id, department_id) DO NOTHING"
        )
    if dialect_name == "sqlite":
        return (
            "INSERT OR IGNORE INTO tool_dept_acl (tool_id, department_id) "
            "VALUES (:tool_id, :department_id)"
        )
    return (
        "INSERT IGNORE INTO tool_dept_acl (tool_id, department_id) "
        "VALUES (:tool_id, :department_id)"
    )


def ensure_default_internal_tools(engine) -> None:
    """Insert missing built-in internal tools and grant configured department ACL."""

    acl_sql = text(_insert_ignore_acl_sql(engine.dialect.name))
    inserted = 0
    with engine.begin() as conn:
        department_ids = [
            row[0] for row in conn.execute(text("SELECT id FROM departments")).fetchall()
        ]
        for item in DEFAULT_INTERNAL_TOOLS:
            route = item["route"]
            should_grant_department_acl = bool(item.get("grant_department_acl", True))
            tool_values = {
                key: value for key, value in item.items() if key != "grant_department_acl"
            }
            
            
            key_col, key_val = ("route", route) if route else ("url", item["url"])
            existing_id = conn.execute(
                text(f"SELECT id FROM tools WHERE {key_col} = :val LIMIT 1"),
                {"val": key_val},
            ).scalar()
            if existing_id is None:
                conn.execute(
                    text("""
                        INSERT INTO tools
                          (name, url, iframe_app_id, route, icon, category, description,
                           sort, pinned_to_menu, open_mode, created_at, updated_at)
                        VALUES
                          (:name, :url, :iframe_app_id, :route, :icon, :category, :description,
                           :sort, :pinned_to_menu, :open_mode, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """),
                    tool_values,
                )
                inserted += 1
            elif route == DOCUMENT_CENTER_ROUTE:
                conn.execute(
                    text("""
                        UPDATE tools
                        SET name = :name,
                            description = CASE
                                WHEN description = :old_description THEN :description
                                ELSE description
                            END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE route = :route
                          AND name IN (:old_name, :previous_name)
                    """),
                    {
                        "route": route,
                        "old_name": DOCUMENT_CENTER_OLD_DEFAULT_NAME,
                        "previous_name": DOCUMENT_CENTER_PREVIOUS_DEFAULT_NAME,
                        "old_description": DOCUMENT_CENTER_OLD_DEFAULT_DESCRIPTION,
                        "name": tool_values["name"],
                        "description": tool_values["description"],
                    },
                )

            tool_id = conn.execute(
                text(f"SELECT id FROM tools WHERE {key_col} = :val LIMIT 1"),
                {"val": key_val},
            ).scalar()
            if tool_id is None:
                continue
            if not should_grant_department_acl:
                continue
            for department_id in department_ids:
                conn.execute(
                    acl_sql,
                    {"tool_id": tool_id, "department_id": department_id},
                )

    if inserted:
        print(f"[portal default tools] seeded {inserted} internal tool(s)")
