"""来自已归档历史探索的草案；从未把历史通过作为现行规则。"""
from copy import deepcopy

ROLES = {"business": "业务Owner", "finance": "财务规则", "technical": "技术Owner"}
OWNER_NAMES = {"business": ["演示人员049", "演示人员018"], "finance": ["演示人员033"], "technical": ["演示人员049"]}
STEPS = [
    {"id": 1, "title": "发现高价值场景", "roles": ["business"], "fields": [
        ("problem", "实际问题"), ("scope", "纳入与不纳入范围"), ("baseline", "现状基线与数据来源"), ("goal", "目标与衡量方式")]},
    {"id": 2, "title": "确定场景Owner", "roles": list(ROLES), "fields": [
        ("responsibility", "责任与分工"), ("data_owner", "台账维护人及业务专家"), ("backup", "替补与授权范围"), ("dispute", "争议与升级方式")]},
    {"id": 3, "title": "构建业务上下文", "roles": list(ROLES), "fields": [
        ("context", "必要业务上下文"), ("rules", "规则、例外与人工边界"), ("sources", "权威台账及版本来源"), ("missing", "缺失资料的处理方式")]},
    {"id": 4, "title": "设计与验收", "roles": list(ROLES), "fields": [
        ("design", "输入、输出与运行边界"), ("acceptance", "通过标准及阻断错误"), ("acceptance_evidence", "真实案例验收记录与测试依据"), ("handoff", "异常接管与停用方式")]},
    {"id": 5, "title": "上线与持续改进", "roles": list(ROLES), "fields": [
        ("pilot", "试点范围、时间及使用人"), ("launch_evidence", "发布准入、权限与部署验收依据"), ("measurement", "使用、质量、成本及业务效果"), ("review", "复盘与30/90天效益复核安排")]},
]
CATALOG = {'S09': {'title': '产品检测与认证', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}, 'S10': {'title': '品牌豁免服务', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}, 'S20': {'title': '信用卡充值与月度额度', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}, 'S02': {'title': '调用量套餐与资源包', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}, 'S06': {'title': '软件订阅与续费', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}, 'S17': {'title': '合规注册、续费与备案', 'count': 0, 'evidence': [], 'problem': '演示场景：请补充虚构问题与验收条件。', 'context': '仅使用模拟店铺、模拟账号和虚构单据。', 'rules': '场景规则由本次开发任务定义，无历史真实业务记录。', 'risk': '未配置完整测试场景，不执行外部操作。'}}


def initial_documents(code):
    scene = CATALOG[code]
    answers = [
        {"problem": scene["problem"], "scope": "本类付款申请的辅助预审；不自动同意、拒绝或付款。", "baseline": "历史样本数不等于收益基线；补件次数、等待时间及人工核对耗时尚未测量。", "goal": "减少重复核对与补件等待；用误报/漏报、补件次数、处理周期和人工净节时验证。"},
        {"responsibility": "演示人员049、演示人员018共同承担业务结果；演示人员033确认费用和支付口径；演示人员049负责技术实现与稳定性。", "data_owner": "", "backup": "演示人员001为替补；具体可代办或代确认的权限待明确，本页不授予代签。", "dispute": "业务与财务口径有分歧的条目暂不启用，记录依据后由相关Owner共同解决。"},
        {"context": scene["context"], "rules": scene["rules"], "sources": "", "missing": "附件未读取、台账未接入标未核验，不等于申请人未提交。材料或权威数据不足时列出具体待核项并交人工，不推定违规。"},
        {"design": "DeepSeek V4.1 Flash，开启思考、max档；程序核对数量和金额，AI解释疑点。评论最多两项，完整证据另存。", "acceptance": scene["risk"] + " 不允许编造证据、误判已付款或将未核验写成未提供；由Owner补充量化标准与正常/异常样本。", "acceptance_evidence": "", "handoff": "截断、异常或校验失败不发评论、不静默降档；人工接管，技术Owner定位，业务Owner复核。"},
        {"pilot": "", "launch_evidence": "", "measurement": "记录使用率、人工修正、误报/漏报、成本、补件次数、等待时间及人工净节时。", "review": "试点期间定期复盘，上线后30天、90天核对实际效益；复核负责人和日期待明确。"},
    ]
    if code == "S20":
        answers[0]["scope"] = "本类信用卡申请的影子预审，不自动批准、付款或调额。"
        answers[1]["responsibility"] = "演示人员018承担业务结果；演示人员033确认财务/卡管理口径；演示人员049负责技术。"
    return deepcopy([{"revision": 1, "answers": value} for value in answers])
