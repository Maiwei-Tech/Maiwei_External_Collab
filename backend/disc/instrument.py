"""DISC 测评固定题库(单一事实源)。

28 组,每组 4 个形容词,逐字移植自上一轮基于权威资料(teamazing.com 的
Marston 28 组形容词版 + 计分键)做出的原型 `DISC性格测试.html`。**形容词文本 +
每个词归属哪个维度(D/I/S/C)是权威部分,原样保留**;本项目按用户要求把应答刻度
从"1–4 强制排序"改为"每词一个 0–100 滑块"(normative 自评),计分见 scoring.py。

`GROUPS[i]` = 第 i+1 组,4 个 (zh, en, dim) 三元组,**按打乱顺序排列**(防止
作答者按列规律作答);维度 dim ∈ {D, I, S, C} 仅供后端计分,**不下发给前端**。
"""


GROUPS: list[list[tuple[str, str, str]]] = [
    [("有魅力的", "Charismatic", "I"), ("果断坚定的", "Assertive", "D"), ("有耐心的", "Patient", "S"), ("善于分析的", "Analytical", "C")],
    [("热情的", "Enthusiastic", "I"), ("果决的", "Decisive", "D"), ("有条不紊的", "Methodical", "C"), ("支持他人的", "Supportive", "S")],
    [("好胜的", "Competitive", "D"), ("可靠的", "Reliable", "S"), ("外向健谈的", "Outgoing", "I"), ("注重细节的", "Detail-oriented", "C")],
    [("独立自主的", "Independent", "D"), ("精确的", "Precise", "C"), ("沉稳的", "Calm", "S"), ("有说服力的", "Persuasive", "I")],
    [("忠诚的", "Loyal", "S"), ("善社交的", "Sociable", "I"), ("有条理的", "Organized", "C"), ("有干劲的", "Driven", "D")],
    [("大胆的", "Bold", "D"), ("鼓舞人心的", "Inspiring", "I"), ("善解人意的", "Understanding", "S"), ("系统化的", "Systematic", "C")],
    [("乐观的", "Optimistic", "I"), ("强势有力的", "Forceful", "D"), ("稳定踏实的", "Steady", "S"), ("精准无误的", "Exact", "C")],
    [("周密彻底的", "Thorough", "C"), ("温和的", "Gentle", "S"), ("健谈的", "Talkative", "I"), ("自信笃定的", "Self-assured", "D")],
    [("坚毅果决的", "Resolute", "D"), ("精力充沛的", "Energetic", "I"), ("一丝不苟的", "Meticulous", "C"), ("值得依靠的", "Dependable", "S")],
    [("令人安心的", "Reassuring", "S"), ("友善的", "Friendly", "I"), ("有掌控力的", "Commanding", "D"), ("严谨的", "Rigorous", "C")],
    [("有亲和力的", "Engaging", "I"), ("有决心的", "Determined", "D"), ("始终如一的", "Consistent", "S"), ("谨慎细心的", "Careful", "C")],
    [("值得信赖的", "Trustworthy", "S"), ("活泼的", "Lively", "I"), ("准确的", "Accurate", "C"), ("有谋略的", "Strategic", "D")],
    [("有权威的", "Authoritative", "D"), ("乐于支持的", "Supportive", "S"), ("外向的", "Outgoing", "I"), ("讲究章法的", "Structured", "C")],
    [("有说服力的", "Persuasive", "I"), ("要求严格的", "Exacting", "C"), ("目标导向的", "Goal-oriented", "D"), ("随和适应的", "Adaptable", "S")],
    [("沉着冷静的", "Calm", "S"), ("热情洋溢的", "Enthusiastic", "I"), ("直截了当的", "Direct", "D"), ("有计划的", "Planned", "C")],
    [("善社交的", "Sociable", "I"), ("可靠的", "Reliable", "S"), ("有影响力的", "Impactful", "D"), ("系统化的", "Systematic", "C")],
    [("充满活力的", "Vibrant", "I"), ("自信的", "Self-confident", "D"), ("周密的", "Thorough", "C"), ("稳健的", "Steady", "S")],
    [("稳定一致的", "Consistent", "C"), ("积极乐观的", "Upbeat", "I"), ("有耐心的", "Patient", "S"), ("坚定不退让的", "Unyielding", "D")],
    [("爱冒险的", "Adventurous", "D"), ("友好的", "Friendly", "S"), ("自律的", "Disciplined", "C"), ("善于激励的", "Motivating", "I")],
    [("坚韧不拔的", "Tenacious", "D"), ("注重细节的", "Detailed", "C"), ("善解人意的", "Understanding", "S"), ("善于表达的", "Expressive", "I")],
    [("忠诚的", "Loyal", "S"), ("有冲劲的", "Dynamic", "D"), ("热心的", "Warm", "I"), ("有逻辑的", "Logical", "C")],
    [("镇定的", "Composed", "S"), ("凭直觉行动的", "Intuitive", "D"), ("精确的", "Precise", "C"), ("神采奕奕的", "Radiant", "I")],
    [("平易近人的", "Inviting", "I"), ("坚定不移的", "Steadfast", "S"), ("大胆的", "Bold", "D"), ("细致的", "Detailed", "C")],
    [("稳定的", "Stable", "S"), ("活泼的", "Lively", "I"), ("周密的", "Thorough", "C"), ("不循常规的", "Unconventional", "D")],
    [("意志坚定的", "Determined", "D"), ("信任他人的", "Trusting", "S"), ("准确的", "Accurate", "C"), ("容易兴奋的", "Excitable", "I")],
    [("有干劲的", "Driven", "D"), ("生动活跃的", "Animated", "I"), ("可靠的", "Reliable", "S"), ("谨慎的", "Careful", "C")],
    [("有说服力的", "Persuasive", "I"), ("发号施令的", "Commanding", "D"), ("随和的", "Adaptable", "S"), ("有条理的", "Methodical", "C")],
    [("系统化的", "Systematic", "C"), ("有耐心的", "Patient", "S"), ("热情的", "Enthusiastic", "I"), ("强势的", "Forceful", "D")],
]

GROUP_COUNT = len(GROUPS)  


TYPE_NAMES: dict[str, str] = {
    "D": "支配型(老虎)",
    "I": "影响型(孔雀)",
    "S": "稳健型(考拉)",
    "C": "谨慎型(猫头鹰)",
}


def groups_for_candidate() -> list[dict]:
    """下发给前端的题目结构 —— 只含 no + 形容词文本,**不暴露维度**。"""
    return [
        {"no": i + 1, "items": [{"zh": zh, "en": en} for (zh, en, _dim) in group]}
        for i, group in enumerate(GROUPS)
    ]
