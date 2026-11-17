"""See the collaboration README for environment and data scope."""
from typing import NamedTuple


class Item(NamedTuple):
    no: int          
    dim: str         
    sign: int        
    left_zh: str
    left_en: str
    right_zh: str
    right_en: str



ITEMS: list[Item] = [
    Item(1,  "JP", +1, "制定清单", "Makes lists",
                      "依靠记忆", "Relies on memory"),
    Item(2,  "FT", -1, "先怀疑", "Sceptical",
                      "愿意相信", "Wants to believe"),
    Item(3,  "IE", -1, "独处久了会无聊", "Bored by time alone",
                      "需要独处的时间", "Needs time alone"),
    Item(4,  "SN", +1, "接受事情本来的样子", "Accepts things as they are",
                      "总觉得事情可以不是这样", "Unsatisfied with the way things are"),
    Item(5,  "JP", +1, "保持房间整洁", "Keeps a clean room",
                      "东西随手一放", "Just puts stuff wherever"),
    Item(6,  "FT", +1, "觉得说人「像机器」是骂人", "Thinks \"robotic\" is an insult",
                      "追求像机器一样精确的思维", "Strives to have a mechanical mind"),
    Item(7,  "IE", -1, "精力充沛", "Energetic",
                      "平和慢节奏", "Mellow"),
    Item(8,  "SN", +1, "更喜欢做选择题", "Prefers multiple choice tests",
                      "更喜欢写论述题", "Prefers essay answers"),
    Item(9,  "JP", -1, "随性混乱", "Chaotic",
                      "有条理", "Organized"),
    Item(10, "FT", +1, "容易被说中痛处", "Easily hurt",
                      "脸皮厚", "Thick-skinned"),
    Item(11, "IE", -1, "在团队里状态最好", "Works best in groups",
                      "一个人做事状态最好", "Works best alone"),
    
    
    Item(12, "SN", +1, "注意力在当下", "Focused on the present",
                      "注意力在未来", "Focused on the future"),
    Item(13, "JP", +1, "提前很久做计划", "Plans far ahead",
                      "临到头才做计划", "Plans at the last minute"),
    Item(14, "FT", -1, "希望被人尊重", "Wants people's respect",
                      "希望被人喜欢", "Wants their love"),
    Item(15, "IE", +1, "聚会让我累", "Gets worn out by parties",
                      "聚会让我兴奋", "Gets fired up by parties"),
    Item(16, "SN", +1, "融进人群", "Fits in",
                      "显得与众不同", "Stands out"),
    Item(17, "JP", -1, "保留选择余地", "Keeps options open",
                      "定下来就不改", "Commits"),
    Item(18, "FT", -1, "想擅长把东西修好", "Wants to be good at fixing things",
                      "想擅长把人的问题理顺", "Wants to be good at fixing people"),
    Item(19, "IE", -1, "说得多", "Talks more",
                      "听得多", "Listens more"),
    Item(20, "SN", +1, "会讲发生了什么", "Will tell people what happened",
                      "会讲这件事意味着什么", "Will tell people what it meant"),
    Item(21, "JP", +1, "手上的事马上做完", "Gets work done right away",
                      "习惯拖到最后", "Procrastinates"),
    Item(22, "FT", +1, "跟着感觉走", "Follows the heart",
                      "跟着道理走", "Follows the head"),
    Item(23, "IE", +1, "更想待在家", "Stays at home",
                      "更想出门", "Goes out on the town"),
    Item(24, "SN", -1, "想要全局", "Wants the big picture",
                      "想要细节", "Wants the details"),
    Item(25, "JP", -1, "临场发挥", "Improvises",
                      "提前准备", "Prepares"),
    Item(26, "FT", -1, "道德的基础是公正", "Bases morality on justice",
                      "道德的基础是体恤", "Bases morality on compassion"),
    Item(27, "IE", +1, "很难大声喊出来", "Finds it difficult to yell very loudly",
                      "隔老远喊人对我很自然", "Yelling to others far away comes naturally"),
    Item(28, "SN", -1, "偏理论", "Theoretical",
                      "偏实证", "Empirical"),
    Item(29, "JP", +1, "拼命工作", "Works hard",
                      "尽情玩乐", "Plays hard"),
    Item(30, "FT", -1, "面对情绪会不自在", "Uncomfortable with emotions",
                      "重视情绪", "Values emotions"),
    Item(31, "IE", -1, "喜欢在人前表现", "Likes to perform in front of other people",
                      "尽量避开公开发言", "Avoids public speaking"),
    Item(32, "SN", +1, "关心「谁、什么、什么时候」", "Likes to know \"who / what / when\"",
                      "关心「为什么」", "Likes to know \"why\""),
]

ITEM_COUNT = len(ITEMS)          
MIN_VALUE, MAX_VALUE = 1, 5      
NEUTRAL_VALUE = 3


DIMENSION_ORDER = ("IE", "SN", "FT", "JP")


PUBLISHED_CONSTANTS = {"IE": 30, "SN": 12, "FT": 30, "JP": 18}


RAW_MIN, RAW_MAX, RAW_THRESHOLD = 8, 40, 24


BORDERLINE_MARGIN = 2

ITEMS_BY_NO: dict[int, Item] = {it.no: it for it in ITEMS}


DIMENSION_ITEMS: dict[str, list[int]] = {
    dim: [it.no for it in ITEMS if it.dim == dim] for dim in DIMENSION_ORDER
}


POLE_NAMES: dict[str, str] = {
    "E": "外倾", "I": "内倾",
    "S": "实感", "N": "直觉",
    "T": "思考", "F": "情感",
    "J": "判断", "P": "感知",
}








ATTRIBUTION = (
    "结果仅供自我认知与团队沟通参考,不作为招聘、晋升、绩效等人事决策依据;"
    "性格偏好本就会随情境和时间变化,换个时间重测结果可能不同。"
)


def items_for_candidate() -> list[dict]:
    """下发给前端的题目结构 —— 只含题号 + 左右词,**不暴露维度与符号**。

    暴露 dim/sign 等于把「怎么答能得到某个类型」直接告诉作答者。
    """
    return [
        {
            "no": it.no,
            "left": {"zh": it.left_zh, "en": it.left_en},
            "right": {"zh": it.right_zh, "en": it.right_en},
        }
        for it in ITEMS
    ]
