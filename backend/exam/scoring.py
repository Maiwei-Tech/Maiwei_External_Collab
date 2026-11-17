"""考试逻辑:乱序生成 + 自动判分。

- shuffle_questions: 给候选人生成 question_order(题目随机)+ option_orders(每题 ABCD 重排)
- shuffle_options_for_render: 把数据库的 options 按指定排列输出给前端
- map_displayed_to_real_key: 把候选人选的「显示位置 ABCD」翻译回数据库的真实 ABCD
- auto_grade: 自动判分客观题
"""
import random
from typing import Dict, List, Tuple, Optional


def shuffle_questions(question_ids: List[int], seed: Optional[int] = None) -> List[int]:
    """打乱题目 id 列表。"""
    rng = random.Random(seed)
    out = list(question_ids)
    rng.shuffle(out)
    return out


def gen_option_orders(question_options: Dict[int, list], seed: Optional[int] = None) -> Dict[int, List[int]]:
    """对每个题(有 options 的),生成一个 ABCD 索引重排。

    返回 {question_id: [2, 0, 3, 1]} 的意思是:
      显示给候选人的 A 位置 = 数据库 options 索引 2 的项
      显示给候选人的 B 位置 = 数据库 options 索引 0 的项
      ...
    """
    rng = random.Random(seed)
    out: Dict[int, List[int]] = {}
    for qid, opts in question_options.items():
        if not opts or not isinstance(opts, list):
            out[qid] = []
            continue
        n = len(opts)
        order = list(range(n))
        rng.shuffle(order)
        out[qid] = order
    return out



KEY_TO_INDEX = {k: i for i, k in enumerate("ABCDEFGHIJ")}
INDEX_TO_KEY = {i: k for i, k in enumerate("ABCDEFGHIJ")}


def shuffle_options_for_render(opts: list, order: List[int]) -> list:
    """把 db 里的 options 按 order 重排,并重新分配 key A/B/C/D."""
    if not opts or not order:
        return opts
    out = []
    for new_idx, old_idx in enumerate(order):
        if old_idx >= len(opts):
            continue
        item = dict(opts[old_idx])
        item["key"] = INDEX_TO_KEY.get(new_idx, str(new_idx))
        item["_origin_key"] = opts[old_idx].get("key")  
        out.append(item)
    return out


def map_displayed_key_to_real(displayed_key: str, options_in_db: list, order: List[int]) -> Optional[str]:
    """候选人选了显示的 'A' (即第 0 位),翻译回数据库的真实 key.

    显示位置 displayed_key='A' → new_idx=0 → old_idx = order[0] → opts[old_idx].key
    """
    if not displayed_key or not order:
        return None
    new_idx = KEY_TO_INDEX.get(displayed_key.upper())
    if new_idx is None or new_idx >= len(order):
        return None
    old_idx = order[new_idx]
    if old_idx >= len(options_in_db):
        return None
    return options_in_db[old_idx].get("key")


def auto_grade_objective(real_answer_key: Optional[str], correct_key: Optional[str]) -> Optional[bool]:
    """单题判分。返回 None 表示主观题或没答案规则可判."""
    if not correct_key:
        return None  
    if not real_answer_key:
        return False
    return real_answer_key.upper() == correct_key.upper()


RULE_TYPES = {"single_choice", "multi_choice"}
AI_TYPES = {"fill_blank", "subjective"}


def map_displayed_keys_to_real(displayed_keys: list, options_in_db: list, order: List[int]) -> set:
    """多选:候选人勾的多个显示键 → 真实 key 集合。"""
    out = set()
    for dk in (displayed_keys or []):
        rk = map_displayed_key_to_real(dk, options_in_db, order)
        if rk:
            out.add(rk)
    return out


def classify_multi_choice(selected_real: set, correct_keys) -> str:
    """多选三态:full=全对 / partial=漏选(正确项的非空真子集、无错选)/ none=含错选或未选。"""
    correct = set(correct_keys or [])
    selected = set(selected_real or [])
    if not correct or not selected:
        return "none"
    if selected == correct:
        return "full"
    if selected < correct:  
        return "partial"
    return "none"  


def grade_multi_choice(selected_real: set, correct_keys) -> bool:
    """多选全对给分:作答集合 == 正确集合(都非空)。"""
    return classify_multi_choice(selected_real, correct_keys) == "full"
