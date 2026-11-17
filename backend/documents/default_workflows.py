"""Default automation workflow guide content.

The seed is idempotent and never updates existing rows so admin edits survive
backend restarts.
"""

from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker

from documents.models import TrainingPath, TrainingPathStep, WorkflowNode, WorkflowNodeLink


DEFAULT_WORKFLOW_NODES = [
    {
        "slug": "sourcing",
        "title": "选品",
        "summary": "从 AI 选品池和运营经验中确认候选产品方向。",
        "stage": "sourcing",
        "owner_roles": ["运营", "运营主管"],
        "systems": ["AI选品池", "本网站"],
        "manual_action": "查看候选方向,判断价格带、竞争强度、供应稳定性和是否适合当前店铺。",
        "automation_action": "AI 选品池汇总候选产品、关键词和供应线索;该能力仍在打磨中。",
        "inputs": "市场机会、关键词、公司货盘画像、竞品信息。",
        "outputs": "候选产品方向和待开品资料。",
        "pitfalls": "不要只看单个竞品销量;需要同时确认供应、利润和上架可行性。",
        "sort": 10,
        "links": [
            {
                "label": "AI 选品池",
                "url": "/listing-app/index.html#ai-sourcing",
                "link_type": "internal_route",
                "description": "查看候选选品池和周度结果",
                "sort": 10,
                "is_primary": True,
            }
        ],
    },
    {
        "slug": "opening",
        "title": "开品",
        "summary": "填写开品资料并进入飞书、领星 ERP 和后续 Listing 流程。",
        "stage": "opening",
        "owner_roles": ["运营"],
        "systems": ["飞书", "领星ERP", "自动化脚本"],
        "manual_action": "补齐 SKU、产品基础信息、采购/供应信息、店铺和负责人等资料。",
        "automation_action": "开品资料上传飞书后,系统辅助上传领星 ERP,并沉淀后续 Listing 所需主数据。",
        "inputs": "选品结果、产品基础资料、供应资料、负责人和店铺。",
        "outputs": "已开品 SKU、领星 ERP 基础资料、Listing 文案生成输入。",
        "pitfalls": "SKU、店铺和产品规格要一次填准;后续图片、Listing、广告都会复用这些字段。",
        "sort": 20,
        "links": [],
    },
    {
        "slug": "artwork-request",
        "title": "提作图需求",
        "summary": "运营在工作台提交作图需求,美工进入协作流程。",
        "stage": "artwork",
        "owner_roles": ["运营", "美工"],
        "systems": ["运营工作台", "飞书通知"],
        "manual_action": "运营确认卖点、参考图、尺寸需求和优先级,提交给美工。",
        "automation_action": "系统记录作图任务、关联商品资料,并将任务送入美工协作流程。",
        "inputs": "产品资料、卖点、参考图、目标站点、图片规格。",
        "outputs": "作图任务和美工可读的任务材料。",
        "pitfalls": "参考图和核心卖点不清楚会显著增加返工。",
        "sort": 30,
        "links": [
            {
                "label": "运营工作台",
                "url": "/listing-app/index.html",
                "link_type": "internal_route",
                "description": "提交和跟进作图需求",
                "sort": 10,
                "is_primary": True,
            }
        ],
    },
    {
        "slug": "artwork-return",
        "title": "拿到返图",
        "summary": "美工回传图片后,运营确认返图并处理返工。",
        "stage": "artwork",
        "owner_roles": ["运营", "美工"],
        "systems": ["运营工作台", "美工工作台"],
        "manual_action": "美工上传返图;运营检查图片是否覆盖卖点、规格和站点要求。",
        "automation_action": "系统聚合作图结果,让运营在工作台查看返图并继续 Listing。",
        "inputs": "完成图、作图任务、产品卖点。",
        "outputs": "可用于 Listing 的图片素材或返工说明。",
        "pitfalls": "返图确认前不要直接开 Listing;发现规格不符应先返工。",
        "sort": 40,
        "links": [],
    },
    {
        "slug": "listing-create",
        "title": "开 Listing",
        "summary": "用 AI 文案、返图和 SP-API 授权完成新品 Listing。",
        "stage": "listing",
        "owner_roles": ["运营"],
        "systems": ["运营工作台", "Amazon SP-API", "领星ERP"],
        "manual_action": "检查标题、五点、描述、关键词、图片和店铺授权状态后提交。",
        "automation_action": "系统自动分析生成 Listing 文案;店铺授权后可通过 SP-API 上传 Listing。",
        "inputs": "开品资料、AI 文案、返图、店铺授权。",
        "outputs": "Amazon 新品 Listing 和提交记录。",
        "pitfalls": "提交前确认站点、品牌、类目和图片顺序;授权异常时不要重复提交。",
        "sort": 50,
        "links": [
            {
                "label": "Listing 工作台",
                "url": "/listing-app/index.html",
                "link_type": "internal_route",
                "description": "生成文案、检查图片并提交 Listing",
                "sort": 10,
                "is_primary": True,
            }
        ],
    },
    {
        "slug": "ads",
        "title": "调广告",
        "summary": "新品上架后进入广告启动和调优。",
        "stage": "ads",
        "owner_roles": ["运营", "广告"],
        "systems": ["广告自动化", "Amazon Ads"],
        "manual_action": "检查新品广告启动状态,观察曝光、点击、转化和 ACOS。",
        "automation_action": "新品自动开广告;首期指南只提供入口和流程说明。",
        "inputs": "已上架 Listing、广告预算、目标关键词。",
        "outputs": "新品广告活动和后续调优动作。",
        "pitfalls": "新品初期数据波动大,需要结合库存和 Listing 完整度判断。",
        "sort": 60,
        "links": [],
    },
    {
        "slug": "inventory",
        "title": "维护库存",
        "summary": "结合销售、广告和库存水位安排补货与发货。",
        "stage": "inventory",
        "owner_roles": ["运营", "仓库"],
        "systems": ["库存/发货看板", "飞书", "仓库"],
        "manual_action": "维护库存水位,及时提交发货计划并跟进异常。",
        "automation_action": "发货计划提交飞书让仓库发货;首期指南只提供入口和流程说明。",
        "inputs": "销量、库存、发货计划、店铺需求。",
        "outputs": "补货动作、仓库发货安排、库存风险处理。",
        "pitfalls": "广告放量前必须确认可售库存和在途补货。",
        "sort": 70,
        "links": [],
    },
    {
        "slug": "logistics",
        "title": "发货/物流/出库",
        "summary": "处理仓库发货、物流资料、发票资料和出库单。",
        "stage": "logistics",
        "owner_roles": ["运营", "仓库", "物流"],
        "systems": ["飞书", "仓库/物流自动化"],
        "manual_action": "核对发货计划、物流资料、发票资料和出库信息。",
        "automation_action": "自动化物流发票资料、出库单填写等流程在外部系统或飞书中发生;首期指南只提供入口和说明。",
        "inputs": "发货计划、SKU、数量、物流渠道、仓库要求。",
        "outputs": "物流资料、发票资料、出库单和发货进度。",
        "pitfalls": "资料缺失会影响仓库出库和物流时效。",
        "sort": 80,
        "links": [],
    },
]


DEFAULT_TRAINING_PATHS = [
    {
        "slug": "ops-newbie",
        "title": "运营新人",
        "role": "ops_newbie",
        "description": "第一次完整理解选品到开 Listing 的自动化链路。",
        "sort": 10,
        "steps": [
            ("sourcing", "先理解选品池给出的候选方向,再结合利润和供应判断是否进入开品。"),
            ("opening", "按字段补齐开品资料,重点检查 SKU、店铺、规格和负责人。"),
            ("artwork-request", "把卖点、参考图和图片规格讲清楚,减少美工返工。"),
            ("artwork-return", "收到返图后按 Listing 要求检查图片,不合格先返工。"),
            ("listing-create", "检查 AI 文案、图片、类目和授权状态后提交 Listing。"),
        ],
    },
    {
        "slug": "artwork-newbie",
        "title": "美工新人",
        "role": "artwork_newbie",
        "description": "第一次理解作图任务从哪里来、看什么资料、如何返图。",
        "sort": 20,
        "steps": [
            ("artwork-request", "理解运营作图需求从工作台进入,每个任务都关联产品资料和卖点。"),
            ("artwork-request", "在美工工作台查看任务,先确认优先级、图片规格和交付要求。"),
            ("artwork-request", "阅读商品资料、卖点和参考图,有缺失时先反馈再开图。"),
            ("artwork-return", "按要求上传返图,保持图片和任务对应关系清晰。"),
            ("artwork-return", "处理返工时看运营反馈,优先修正规格、卖点表达和平台不合规风险。"),
        ],
    },
]


DEFAULT_ARTWORK_WORKFLOW_NODES = [
    {
        "slug": "artwork-intake",
        "guide_type": "artwork",
        "title": "接收作图需求",
        "summary": "美工从工作台接收运营提交的作图任务。",
        "stage": "artwork",
        "owner_roles": ["美工"],
        "systems": ["美工工作台", "飞书通知"],
        "manual_action": "查看任务优先级、产品资料、卖点、参考图和图片规格。",
        "automation_action": "系统把运营提交的作图需求送入美工任务池,并关联商品资料。",
        "inputs": "作图任务、产品资料、卖点、参考图、目标站点和图片规格。",
        "outputs": "已确认可执行的作图任务。",
        "pitfalls": "需求资料不完整时先反馈,不要带着不确定信息开图。",
        "sort": 10,
        "links": [
            {
                "label": "美工工作台",
                "url": "/listing-app/artwork.html",
                "link_type": "internal_route",
                "description": "查看和处理作图任务",
                "sort": 10,
                "is_primary": True,
            }
        ],
    },
    {
        "slug": "artwork-material-check",
        "guide_type": "artwork",
        "title": "核对素材与规格",
        "summary": "开图前确认素材、卖点表达和平台图片规格。",
        "stage": "artwork",
        "owner_roles": ["美工"],
        "systems": ["美工工作台", "商品资料"],
        "manual_action": "核对产品图、参考图、文案卖点、尺寸比例和站点限制。",
        "automation_action": "系统提供任务关联的产品资料和运营填写的需求说明。",
        "inputs": "产品资料、运营说明、参考图和平台规范。",
        "outputs": "可进入制作的图片方案或补充资料反馈。",
        "pitfalls": "规格、站点和卖点没确认会导致返工。",
        "sort": 20,
        "links": [],
    },
    {
        "slug": "artwork-create-upload",
        "guide_type": "artwork",
        "title": "制作并上传返图",
        "summary": "按任务要求完成图片并上传返图。",
        "stage": "artwork",
        "owner_roles": ["美工"],
        "systems": ["美工工作台", "图片资料库"],
        "manual_action": "完成图片制作,按任务上传返图并保持图片与任务对应清晰。",
        "automation_action": "系统记录返图结果,让运营在工作台继续确认和开 Listing。",
        "inputs": "确认后的任务要求、设计稿和完成图。",
        "outputs": "已上传的返图素材。",
        "pitfalls": "上传时注意版本和任务对应关系,避免运营拿错图。",
        "sort": 30,
        "links": [],
    },
    {
        "slug": "artwork-rework",
        "guide_type": "artwork",
        "title": "处理返工",
        "summary": "根据运营反馈修改图片并重新上传。",
        "stage": "artwork",
        "owner_roles": ["美工"],
        "systems": ["美工工作台", "飞书通知"],
        "manual_action": "阅读返工原因,优先修正规格、卖点表达和合规风险。",
        "automation_action": "系统保留任务与返工记录,便于追踪最终可用图片。",
        "inputs": "运营反馈、原返图、平台规范。",
        "outputs": "更新后的返图版本。",
        "pitfalls": "返工时要对照原需求和反馈点逐项确认,不要只改表面问题。",
        "sort": 40,
        "links": [],
    },
]


def _string_list_text(values) -> str:
    cleaned = [str(value).strip() for value in values or [] if str(value).strip()]
    return " / ".join(cleaned)


def _workflow_node_markdown(item) -> str:
    sections = []
    summary = str(item.get("summary") or "").strip()
    if summary:
        sections.append(summary)

    field_specs = [
        ("负责角色", _string_list_text(item.get("owner_roles"))),
        ("涉及系统", _string_list_text(item.get("systems"))),
        ("人工动作", item.get("manual_action")),
        ("自动化动作", item.get("automation_action")),
        ("输入", item.get("inputs")),
        ("产出", item.get("outputs")),
        ("常见坑", item.get("pitfalls")),
    ]
    for label, value in field_specs:
        clean_value = str(value or "").strip()
        if clean_value:
            sections.append(f"## {label}\n\n{clean_value}")
    return "\n\n".join(sections)


def _ensure_content_markdown_column(engine) -> None:
    inspector = inspect(engine)
    if "workflow_nodes" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("workflow_nodes")}
    if "content_markdown" in columns:
        return

    dialect = engine.dialect.name
    if dialect == "mysql":
        statement = "ALTER TABLE workflow_nodes ADD COLUMN content_markdown TEXT NULL"
    else:
        statement = (
            "ALTER TABLE workflow_nodes "
            "ADD COLUMN content_markdown TEXT NOT NULL DEFAULT ''"
        )
    with engine.begin() as conn:
        conn.execute(text(statement))


def _ensure_guide_type_column(engine) -> None:
    inspector = inspect(engine)
    if "workflow_nodes" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("workflow_nodes")}
    if "guide_type" in columns:
        return

    dialect = engine.dialect.name
    if dialect == "mysql":
        statement = (
            "ALTER TABLE workflow_nodes "
            "ADD COLUMN guide_type VARCHAR(20) NOT NULL DEFAULT 'ops'"
        )
    else:
        statement = (
            "ALTER TABLE workflow_nodes "
            "ADD COLUMN guide_type VARCHAR(20) NOT NULL DEFAULT 'ops'"
        )
    with engine.begin() as conn:
        conn.execute(text(statement))


def ensure_default_workflows(engine) -> None:
    _ensure_content_markdown_column(engine)
    _ensure_guide_type_column(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        existing_nodes = db.query(WorkflowNode).all()
        slug_to_node = {row.slug: row for row in existing_nodes}
        seed_default_nodes = len(existing_nodes) == 0
        for item in [*DEFAULT_WORKFLOW_NODES, *DEFAULT_ARTWORK_WORKFLOW_NODES]:
            node = slug_to_node.get(item["slug"])
            if node is None:
                if not seed_default_nodes:
                    continue
                node = WorkflowNode(
                    slug=item["slug"],
                    guide_type=item.get("guide_type", "ops"),
                    title=item["title"],
                    summary=item["summary"],
                    stage=item["stage"],
                    owner_roles=item["owner_roles"],
                    systems=item["systems"],
                    manual_action=item["manual_action"],
                    automation_action=item["automation_action"],
                    inputs=item["inputs"],
                    outputs=item["outputs"],
                    pitfalls=item["pitfalls"],
                    content_markdown=_workflow_node_markdown(item),
                    sort=item["sort"],
                    is_active=True,
                )
                db.add(node)
                db.flush()
                slug_to_node[item["slug"]] = node
            elif not (node.content_markdown or "").strip():
                node.content_markdown = _workflow_node_markdown(
                    {
                        "summary": node.summary,
                        "owner_roles": node.owner_roles,
                        "systems": node.systems,
                        "manual_action": node.manual_action,
                        "automation_action": node.automation_action,
                        "inputs": node.inputs,
                        "outputs": node.outputs,
                        "pitfalls": node.pitfalls,
                    }
                )
            if seed_default_nodes:
                for link in item.get("links", []):
                    db.add(WorkflowNodeLink(node_id=node.id, **link))

        existing_paths = db.query(TrainingPath).all()
        if len(existing_paths) == 0:
            for item in DEFAULT_TRAINING_PATHS:
                step_node_slugs = [node_slug for node_slug, _ in item["steps"]]
                if any(node_slug not in slug_to_node for node_slug in step_node_slugs):
                    continue
                path = TrainingPath(
                    slug=item["slug"],
                    title=item["title"],
                    role=item["role"],
                    description=item["description"],
                    sort=item["sort"],
                    is_active=True,
                )
                db.add(path)
                db.flush()
                for idx, (node_slug, note) in enumerate(item["steps"], start=1):
                    node = slug_to_node[node_slug]
                    db.add(
                        TrainingPathStep(
                            path_id=path.id,
                            node_id=node.id,
                            training_note=note,
                            sort=idx * 10,
                        )
                    )

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
