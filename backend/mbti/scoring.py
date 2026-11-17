"""OEJTS 1.2 计分 —— 逐字实现官方计分键。

官方公式形如 `IE = 30 - Q3 - Q7 - ... + Q27 - Q31`,即

    raw[dim] = 常数[dim] + Σ (sign_i × value_i)

常数**不硬编码**,由 `dimension_constants()` 从符号表算出(= 6 × 反向题数,因为
`-Q ≡ +(6-Q)`);test_scoring 再断言它等于官方公布的 30/12/30/18。符号表与常数
互为校验 —— 任何一处抄错都会当场暴露。

由此每维恒落在 8..40(8 题 × 1..5),阈值 24:**大于** 24 取维度名的第二个字母
(高位),否则取第一个(低位)。维度名本身就是「低位→高位」,故不需要另一张字母表。

判为「接近临界」的维度(|raw − 24| ≤ 2)会在结果里标出来:MBTI 最实际的毛病就是
分数卡在阈值附近时重测会翻字母,与其假装没有,不如把它明说。
"""
from mbti.instrument import (
    DIMENSION_ITEMS,
    DIMENSION_ORDER,
    ITEMS_BY_NO,
    MAX_VALUE,
    MIN_VALUE,
    NEUTRAL_VALUE,
    RAW_MIN,
    RAW_MAX,
    RAW_THRESHOLD,
    BORDERLINE_MARGIN,
)


def dimension_constants() -> dict[str, int]:
    """公式常数 = 6 × 该维度反向题数(`-Q` 等价于 `+(6-Q)`)。"""
    return {
        dim: 6 * sum(1 for no in DIMENSION_ITEMS[dim] if ITEMS_BY_NO[no].sign < 0)
        for dim in DIMENSION_ORDER
    }


def normalize(answers: dict) -> dict[int, int]:
    """把外部传入的作答表洗成 `{题号: 1..5}`,脏值一律丢弃(不抛异常)。

    题号未知、分值越界、非数字 —— 全部当作「没答」。
    """
    clean: dict[int, int] = {}
    for key, value in (answers or {}).items():
        try:
            no = int(key)
            val = int(value)
        except (TypeError, ValueError):
            continue
        if no not in ITEMS_BY_NO:
            continue
        if val < MIN_VALUE or val > MAX_VALUE:
            continue
        clean[no] = val
    return clean


def raw_scores(answers: dict) -> dict[str, int]:
    """四维原始分。缺答的题按中性 3 折算(见 compute 的说明)。"""
    clean = normalize(answers)
    constants = dimension_constants()
    return {
        dim: constants[dim] + sum(
            ITEMS_BY_NO[no].sign * clean.get(no, NEUTRAL_VALUE)
            for no in DIMENSION_ITEMS[dim]
        )
        for dim in DIMENSION_ORDER
    }


def derive(raw: dict[str, int]) -> dict:
    """由四维原始分推出字母、类型码、两极百分比与临界标记。

    单独抽出来,是为了**结果端点直接从库里存的 raw 复算**:百分比 / 类型码都是 raw
    的纯函数,存两份迟早对不上。
    """
    letters: dict[str, str] = {}
    percentages: dict[str, int] = {}
    borderline: dict[str, bool] = {}
    for dim in DIMENSION_ORDER:
        low, high = dim[0], dim[1]
        score = raw[dim]
        
        letters[dim] = high if score > RAW_THRESHOLD else low
        high_pct = round((score - RAW_MIN) / (RAW_MAX - RAW_MIN) * 100)
        percentages[high] = high_pct
        percentages[low] = 100 - high_pct
        borderline[dim] = abs(score - RAW_THRESHOLD) <= BORDERLINE_MARGIN

    return {
        "letters": letters,
        "type_code": "".join(letters[dim] for dim in DIMENSION_ORDER),
        "percentages": percentages,
        "borderline": borderline,
    }


def compute(answers: dict) -> dict:
    """算出四维原始分、四字母类型、两极百分比与临界标记。

    **全函数**:缺答的题按中性 3 折算,并如实回报 `answered`。
    「未答满 32 题不许交卷」是路由层的闸(见 `router.submit_test`),不是这里的职责 ——
    compute 保持可用,是为了让 HR 能查看半途而废的记录。
    """
    raw = raw_scores(answers)
    return {"answered": len(normalize(answers)), "raw": raw, **derive(raw)}
