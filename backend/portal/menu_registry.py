"""See the collaboration README for environment and data scope."""

from warehouse_storage_fees import availability as storage_fees_availability

PUBLIC_MENUS = [
    ("my_accounts", "我的账号"),
    ("suggestions", "匿名建议"),
    ("attendance_bi", "员工考勤"),
]


TOP_MENUS = [
    
    ("amz",            "亚马逊业务（兼容全量授权）"),
    
    
    ("amz_bi",            "经营驾驶舱"),
    ("amz_person",        "负责人看板"),
    ("amz_merchandising", "店铺经营复盘"),
    
    ("amz_ads",           "广告诊断"),
    
    
    
    
    ("shipping",          "亚马逊·发货审批"),     
    ("weekly_forecast",   "亚马逊·周度预估"),     
    
    ("weekly_forecast_board", "亚马逊·周度预估汇总"),
    ("amz_inventory",     "铺货店铺总览"),
    ("amz_product_ops_bi", "产品经营分析"),
    ("company_insights", "公司经营全景"),
    ("amz_restock_workbench", "产品经营"),
    

    ("restock_tracking", "备货跟踪"),
    ("store_lifecycle", "店铺全周期管理"),
    ("store_lifecycle_manage", "店铺档案管理职责"),
    ("store_lifecycle_finance", "店铺财务数据职责"),
    ("store_lifecycle_ads", "店铺广告数据职责"),
    ("ops_opening", "开品任务"),
    ("monthly_returns", "月度退货分析"),
    ("listing_weekly", "每周Listing异常监控"),
    ("listing_growth", "每周销量增长"),
    ("ops_opening_manage", "开品周计划发布"),
    
    
    
    
    
    
    ("amz_clearance",     "清退平台数据"),
    ("amz_scheduler",     "亚马逊·定时任务"),
    ("tools",          "工具"),
    ("todos",          "我的待办"),
    ("digital_work",   "数字化工作台"),  
    ("supply_chain",   "供应链管理"),
    ("procurement_clearance", "采购清仓管理"),
    ("purchase_negotiation", "采购议价"),
    ("supplier_catalog", "供应商分类库"),
    ("clearance_warehouse", "延长在仓台账"),
    ("warehouse_fees", "月度仓库打包费用"),
    ("online_exam",    "在线考试"),        
    ("admin_center",   "管理"),
    ("hr",             "人事管理"),
    ("account_admin",  "账号分发"),
    ("listing",        "运营工作台"),        
    ("listing_beta",   "商品准备与刊登 B 内测"),  
    ("listing_artwork", "美工工作台"),        
    
    
    
    ("warehouse",      "收货"),
    
    
    ("warehouse_exception", "云仓异常处理"),
    
    
    
    
    
    
    
    
    ("warehouse_qc",   "质检"),
    
    
    
    ("warehouse_inbound", "入库"),
    
    
    
    ("warehouse_admin", "云仓管理"),
    ("warehouse_bi", "仓库 BI"),
    ("shipping_board", "发货看板"),
    ("warehouse_storage_fees", "超期留仓费用"),
    ("warehouse_storage_fees_manage", "超期留仓费用管理（全员数据与核对）"),
    ("approval",       "审批中心"),           
    ("op_log",         "操作日志"),           
    
    
    
    
    
    
    
    ("product_lifecycle", "产品生命全周期"),
    ("logistics_bi_view", "物流 BI（查看）"),
    ("logistics_quote_manage", "物流报价（上传与维护）"),
]


if not storage_fees_availability.ENABLED:
    TOP_MENUS = [(key, label) for key, label in TOP_MENUS if key not in storage_fees_availability.MENU_KEYS]

MENU_LABELS = {k: lbl for k, lbl in TOP_MENUS}
MENU_KEYS = [k for k, _ in TOP_MENUS]
