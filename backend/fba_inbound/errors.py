"""把 Amazon 的英文拒绝翻成运营能直接照做的中文。

移植自 `D:\\amz_hijacker` 的 `app/services/fba_errors.py`(只读参考,该项目本身不改),
按门户的异常类型(`SpApiError`)做了适配。

★ 为什么要归并计数:Amazon 对**每个** SKU 各发一条内容相同、只有 SKU 不同的抱怨。
  12 个 SKU 出问题就是 12 行英文。认识的按**规则**归组(一条规则一句话,哪怕原文形状
  不同,比如缺尺寸 / 缺重量);认不出的才用 `_shape()` 把可变部分抹成 `*` 再分组,
  收敛成一句「有 12 个商品……」。

★ 为什么 WARNING 要排到后面:Amazon 经常把 "WARNING: pallet and freight info..."
  放在第一条,真正的 ERROR 在第二条。只读第一条会把真实原因藏起来。
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple, Union

_OPERATION_NAMES = {
    "createInboundPlan": "创建FBA入库计划",
    "listInboundPlans": "读取历史入仓计划",
    "listPrepDetails": "读取商品预处理分类",
    "setPrepDetails": "设置商品预处理分类",
    "getInboundOperationStatus": "查询Amazon处理进度",
    "generatePackingOptions": "生成包装方案",
    "listPackingOptions": "读取包装方案",
    "confirmPackingOption": "确认包装方案",
    "setPackingInformation": "提交装箱信息",
    "generatePlacementOptions": "生成入仓配置方案",
    "listPlacementOptions": "读取入仓配置方案",
    "confirmPlacementOption": "确认入仓配置方案",
    "generateTransportationOptions": "生成运输方案",
    "listTransportationOptions": "读取运输方案",
    "generateDeliveryWindowOptions": "生成送达时间窗口",
    "listDeliveryWindowOptions": "读取送达时间窗口",
    "confirmDeliveryWindowOptions": "确认送达时间窗口",
    "confirmTransportationOptions": "确认运输方案",
    "getShipment": "读取FBA货件",
    "listShipmentBoxes": "读取货箱信息",
    "getLabels": "下载FBA箱标",
}


def status_hint(status_code: Optional[int]) -> str:
    return {
        None: "无法连接 Amazon，请检查网络后重试",
        400: "Amazon 认为提交的数据不正确，请检查 SKU、数量、地址和装箱信息",
        401: "Amazon 授权已失效，请重新授权店铺",
        403: "当前应用或店铺没有 FBA 入库接口权限，请检查 SP-API 角色授权",
        404: "Amazon 找不到对应的店铺、商品或货件数据",
        409: "Amazon 当前状态与本次操作冲突，请稍后重试或在卖家后台检查已有货件",
        429: "Amazon 接口请求过于频繁，请稍后重试",
    }.get(status_code, "Amazon 服务暂时不可用，请稍后重试")




_VARIABLE_PARTS = (
    re.compile(r"msku=[^,)\]\s]+"),
    re.compile(r"\b(?:wf|sh|pl|po|to)[0-9a-f]{6,}[-0-9a-f]*", re.IGNORECASE),
    re.compile(r"'[^']*\d{4}-\d{2}-\d{2}[^']*'"),
    re.compile(r"\[[^\[\]]*\b(?:wf|sh|pl)[0-9a-f]{6,}[^\[\]]*\]", re.IGNORECASE),
    
    
    
    re.compile(r"\b[A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,10}){1,4}\b"),
    
    re.compile(r"\[[^\[\]]{1,300}\]"),
)


def _invalid_mskus(group: Sequence[str], count: int) -> str:
    """点名 Amazon 不认的 SKU —— 运营拿到名字才能去修。"""
    values = []
    for message in group:
        for found in re.findall(r"not valid:\s*\[([^\]]*)\]", message, re.IGNORECASE):
            for value in found.split(","):
                cleaned = value.strip()
                if cleaned and cleaned not in values:
                    values.append(cleaned)
    listed = "、".join(values[:20]) if values else "（Amazon 未列出）"
    more = f" 等 {len(values)} 个" if len(values) > 20 else ""
    return (
        f"Amazon 不认这 {len(values) or count} 个 MSKU：{listed}{more}。\n"
        "常见原因有三个，请按顺序排查："
        "① 该商品在这个站点没有有效 listing（在卖家平台搜这个 MSKU，"
        "搜不到就是它，需要先把商品刊登好）；"
        "② MSKU 列填成了 SKU（内部货号）；"
        "③ 该商品属于别的店铺。\n"
        "注意：FBA 库存里能查到 FNSKU 不代表 listing 还在，两者可以不一致。"
    )


def _removed_products(group: Sequence[str], count: int) -> str:
    """See the collaboration README for environment and data scope."""
    mskus = []
    for message in group:
        for found in re.findall(r"resource '([^']+)'", message, re.IGNORECASE):
            if found not in mskus:
                mskus.append(found)
    codes = list(dict.fromkeys(
        code.upper() for message in group
        for code in re.findall(r"\bFBA_INB_004[23]\b", message, re.IGNORECASE)
    ))
    named = f"涉及 MSKU：{'、'.join(mskus[:10])}。" if mskus else (
        "未取得具体 MSKU（旧记录可能未保存商品明细）。"
        "请在 Amazon 卖家后台上传同一份发货文件，选择“仅显示有错误的 SKU”，"
        "打开该商品的“包装详情”查看原因。"
    )
    more = f"（另有 {len(mskus) - 10} 个未列出）" if len(mskus) > 10 else ""
    return (
        f"Amazon 在本次入仓计划中返回 {count} 条商品拒绝错误（{' / '.join(codes)}）。\n{named}{more}\n"
        "请在对应站点核对这些 MSKU 当前关联的商品/ASIN 是否与发货计划一致。"
        "若 MSKU 已被其他商品使用，不能复用它给当前商品；请为当前商品创建使用新 MSKU 的刊登，"
        "核对新 FNSKU、商品标签，并更新发货计划和装箱数量后重新上传。"
        "若关联关系无误，则按 Amazon 的提示检查刊登状态。不要直接用原表反复重新规划。"
    )


def format_msku_list(mskus: Sequence[str]) -> str:
    shown = []
    for sku in mskus[:10]:
        if shown and len("、".join([*shown, sku])) > 240:
            break
        shown.append(sku)
    result = "、".join(shown)
    if len(mskus) > len(shown):
        result += f"（另有 {len(mskus) - len(shown)} 个）"
    return result


_APPROVAL_REQUIRED = re.compile(
    r"\bFBA_INB_0021\b|Approval is required before this item can be sent to Amazon", re.IGNORECASE
)
_COMPLIANCE_REQUIRED = re.compile(
    r"\bFBA_INB_0249\b|This product is either prohibited, recalled, or requires compliance documentation", re.IGNORECASE
)


def _combined_product_restrictions(issues: Sequence[Tuple[str, int, Sequence[str]]],
                                   *, historical: bool = False,
                                   omitted: Optional[Mapping[str, int]] = None) -> str:
    """一个商品只点名一次，各原因的报错处数仍分别保留。"""
    labels = {"FBA_INB_0021": "商品审批", "FBA_INB_0249": "合规限制"}
    counts = dict.fromkeys(labels, 0)
    unknown = dict.fromkeys(labels, 0)
    products = {}
    for code, count, mskus in issues:
        counts[code] += count
        if not mskus:
            unknown[code] += count
        for msku in mskus:
            causes = products.setdefault(msku, [])
            if labels[code] not in causes:
                causes.append(labels[code])
    summary = "；".join(f"{label}（{code}，共 {counts[code]} 处）" for code, label in labels.items())
    named = ""
    if products:
        named = "涉及 MSKU：" + format_msku_list([
            f"{msku}（{'、'.join(causes)}）" for msku, causes in products.items()
        ]) + "。"
    if any(unknown.values()):
        missing = "原记录未保存具体 MSKU" if historical else "Amazon 未返回具体 MSKU"
        named += missing + " 的报错：" + "、".join(
            f"{labels[code]} {count} 处" for code, count in unknown.items() if count
        ) + "，请在卖家后台查看本批商品的限制详情。"
    if omitted:
        named += "原摘要另有未列出的商品：" + "、".join(
            f"{labels[code]} {count} 个" for code, count in omitted.items() if count
        ) + "。"
    return (
        f"Amazon 暂未接受商品入仓：{summary}。"
        "0249 未指明是禁售、召回还是缺少合规资料。" + named
        + "请在对应店铺和站点的卖家后台查看销售申请、商品合规及账户状况，"
        "按提示申请批准、补资料或申诉；不清楚时联系 Amazon 卖家支持，"
        "审批通过并解除相应限制后再重试当前任务。"
    )


def _product_issues(group: Sequence[str], count: int, *, historical: bool = False) -> str:
    """同一商品的审批与合规原因合并点名，其他限制仍单独解释。"""
    restrictions = [
        ("FBA_INB_0021" if _APPROVAL_REQUIRED.search(message) else "FBA_INB_0249", 1,
         re.findall(r"resource '([^']+)'", message, re.IGNORECASE))
        for message in group if _APPROVAL_REQUIRED.search(message) or _COMPLIANCE_REQUIRED.search(message)
    ]
    if len({code for code, _, _ in restrictions}) > 1:
        return _combined_product_restrictions(restrictions)
    mskus = list(dict.fromkeys(
        sku for message in group for sku in re.findall(r"resource '([^']+)'", message, re.IGNORECASE)
    ))
    missing = "原记录未保存具体 MSKU" if historical else "Amazon 未返回具体 MSKU"
    named = "涉及 MSKU：" + format_msku_list(mskus) if mskus else missing
    if any(_REDUNDANT_PREP.search(message) for message in group):
        return (
            f"Amazon 提示商品有多余的预处理项目（FBA_INB_0074，共 {count} 处）。{named}。"
            "人工创建记录如果只报这个错误，点「重新规划」即可沿用原表和发货地址，重新读取 Amazon 的分类。"
            "如果仍有商品未通过，再到卖家后台核对相应 MSKU 的预处理分类和包装要求。"
        )
    if not mskus:
        named += "，请在卖家后台查看本批商品的限制详情"
    if any(re.search(r"FBA_INB_0050|no fulfillment centers? in the destination country", message, re.IGNORECASE) for message in group):
        return (
            f"Amazon 当前找不到能接收这些商品的目的国仓库（FBA_INB_0050，共 {count} 处）。{named}。"
            "本次返回未说明具体原因。运营请在对应店铺和站点的卖家后台核对商品包装后的长宽高、重量、单位及商品类型；"
            "有误时按实修正，等待 Amazon 目录同步后再重试当前任务。"
            "资料无误仍报错时，请把 MSKU、ASIN 和错误码交给 Amazon 卖家支持核查入仓资格。"
            "若决定暂不发该商品，请同步调整实际装箱和发货计划，再从门户上传新表处理。"
        )
    if any(re.search(r"FBA_INB_0021|Approval is required", message, re.IGNORECASE) for message in group):
        return (
            f"Amazon 要求先通过商品审批（FBA_INB_0021，共 {count} 处）。{named}。"
            "运营请在对应店铺和站点的卖家后台核对这些商品的销售申请及限制，按 Amazon 提示申请销售/入仓批准；"
            "审批通过后再重试当前任务。"
        )
    return (
        f"Amazon 暂不允许商品入仓（FBA_INB_0249，共 {count} 处）：涉及禁售、召回或合规资料要求，"
        f"本次返回未指明具体属于哪一种。{named}。"
        "运营请在对应店铺和站点的卖家后台查看商品合规要求、账户状况及停售原因，按提示补交资料或申诉；"
        "不清楚要求时联系 Amazon 卖家支持，解除限制后再重试当前任务。"
    )


def _storage_volume_exceeded(group: Sequence[str], count: int) -> str:
    """点名库容类目 —— 这是账户容量上限,不是发货计划填错了。

    同一份文件等容量释放后就能过,所以措辞必须让运营知道「不用改数据」。
    """
    categories = []
    for message in group:
        for found in re.findall(
            r"allowed volume for ([A-Z][A-Z_ -]{2,30}?) storage", message
        ):
            cleaned = found.strip()
            if cleaned and cleaned not in categories:
                categories.append(cleaned)
    named = "、".join(categories) if categories else "该"
    scope = f"（{count} 处）" if count > 1 else ""
    return (
        f"这批货超出了本店铺 {named} 类目的入仓容量上限，Amazon 拒绝建货件{scope}。"
        "这不是发货计划填错了，是账户在这个类目的可用库容不够。\n"
        "怎么处理：登录卖家平台，在“库存 → 库存计划 → 库容管理”"
        "（Storage Volume monitor）里看这个类目还剩多少可用体积。"
        "常见做法是拆成两票分批发，或等下个补货周期容量恢复后再发。"
    )


_MISSING_PACKAGE_INFO = re.compile(
    r"\b(dimensions|weight) need to be provided in .{0,4}he manufacturer", re.IGNORECASE
)
_PACKAGE_INFO_TAIL = "到卖家平台把包装长宽高和包装重量补上,等目录刷新后再点「重新规划」。"


def missing_package_info_sentence(what: str, *, count: int, named: str = "") -> str:
    """「没填包装后的尺寸 / 重量」只有这一种写法:这里泛泛地说几处,router 点了名就整句换掉。"""
    if named:
        return f"有 {count} 个商品在 Amazon 上没填「包装后」的{what}:{named}。{_PACKAGE_INFO_TAIL}"
    return f"有 {count} 处商品资料没填「包装后」的{what}(只填商品本身的不算)。{_PACKAGE_INFO_TAIL}"



MISSING_PACKAGE_INFO_SENTENCE = re.compile(
    r"有 \d+ 处商品资料没填「包装后」的[^\n]*?" + re.escape(_PACKAGE_INFO_TAIL)
)


def _missing_package_info(group: Sequence[str], count: int) -> str:
    kinds = {
        "尺寸" if m.group(1).lower().startswith("dim") else "重量"
        for m in map(_MISSING_PACKAGE_INFO.search, group)
        if m
    }
    what = "和".join(k for k in ("尺寸", "重量") if k in kinds)
    return missing_package_info_sentence(what, count=count)


def _box_over_weight_limit(group: Sequence[str], count: int) -> str:
    """点名超重的箱子。`boxId: P1 - B1` 就是提交时我们自己起的 `P1-B{箱号}`,Amazon 回来时中间加了空格。"""
    numbers = []
    limit = ""
    for message in group:
        for found in re.findall(r"boxId:\s*P\d+\s*-\s*B(\d+)", message, re.IGNORECASE):
            if found not in numbers:
                numbers.append(found)
        matched = re.search(r"cannot exceed\s+(\d+(?:\.\d+)?\s*(?:kg|lb))", message, re.IGNORECASE)
        if matched and not limit:
            limit = matched.group(1)
    who = "、".join(f"{n}号箱" for n in numbers) if numbers else f"有 {count} 个箱子"
    return (
        f"{who}超重:装标准尺寸商品的箱子 Amazon 限重 {limit or '23 kg'}。"
        "把超重的箱子拆开重新打包,改好发货计划表后重新上传;"
        "拆完超过 15 kg 的箱子,顶面和侧面都要贴「Heavy Package」标签。"
    )


def address_validation_codes(*values: Any) -> Tuple[str, ...]:
    """只提取地址校验码，不把 details 中的地址、电话或凭证带到提示和日志。"""
    return tuple(dict.fromkeys(
        code.lower() for value in values
        for code in re.findall(r"\bavs_[a-z0-9_]{1,80}\b", str(value or ""), re.IGNORECASE)
    ))[:20]


def _invalid_address(group: Sequence[str], count: int) -> str:
    codes = address_validation_codes(*group)
    fields = [label for code, label in (
        ("avs_uavs_city_details_invalid", "城市"),
        ("avs_uavs_zip_details_invalid", "邮编"),
    ) if code in codes]
    for number, label in (("1", "街道地址第 1 行"), ("2", "街道地址第 2 行")):
        if any(re.search(rf"\baddress{number}\s*:\s*avs_invalid_char_seq\b", value, re.I) for value in group):
            fields.append(label + "（含未通过校验的字符）")
    detail = f"Amazon 标记有问题的字段：{'、'.join(fields)}。" if fields else "Amazon 未指出具体错误字段。"
    if codes:
        detail += f"地址校验码：{'、'.join(codes)}。"
    return (
        "Amazon 未接受本次提交的发货地址。" + detail
        + "请核对实际发货地的国家/地区、省市、街道和邮编；"
        "需要更换地址时，到「FBA 补货入库」选择或维护地址。"
    )



_Explanation = Union[str, None, Callable[[Sequence[str], int], str]]
_REDUNDANT_PREP = re.compile(r"\bFBA_INB_0074\b|one or more types of prep on this item can be removed", re.IGNORECASE)
_MESSAGE_RULES: Tuple[Tuple[Any, _Explanation], ...] = (
    (_REDUNDANT_PREP, _product_issues),
    (
        re.compile(r"The LWA secret token you provided has expired", re.IGNORECASE),
        "Amazon 应用的 LWA 客户端密钥已过期。请联系技术人员在 Amazon 开发者后台"
        "轮换应用密钥并更新服务配置。刷新地址无法恢复接口访问。",
    ),
    (
        re.compile(r"pallet and freight info has not been provided", re.IGNORECASE),
        None,
    ),
    (
        re.compile(r"Expected one of the following prep type lists", re.IGNORECASE),
        "设置商品预处理分类时参数不被 Amazon 接受（{count} 个商品）。"
        "这是程序提交的参数问题，不是你的数据问题，请联系技术人员。",
    ),
    (
        re.compile(r"Prep classification for this SKU was missing", re.IGNORECASE),
        "有 {count} 个商品没有在 Amazon 后台设置“预处理分类”。"
        "请在卖家平台的“管理库存”里为这些商品选择预处理类别后重试。",
    ),
    (
        re.compile(r"cannot be in the past", re.IGNORECASE),
        "提交给 Amazon 的时间点已经过去（{count} 处）。"
        "请重新点击“读取并预览”取得最新日期后再试。",
    ),
    (
        re.compile(r"does not require prepOwner but SELLER was assigned", re.IGNORECASE),
        "有 {count} 个商品不需要预处理，程序却提交了“卖家预处理”。请联系技术人员。",
    ),
    (
        re.compile(r"requires prepOwner but NONE was assigned", re.IGNORECASE),
        "有 {count} 个商品需要指定预处理负责人，程序却提交了“无”。请联系技术人员。",
    ),
    (
        re.compile(r"requires labelOwner but NONE was assigned", re.IGNORECASE),
        "有 {count} 个商品需要指定贴标负责人，程序却提交了“无”。请联系技术人员。",
    ),
    (
        re.compile(r"following MSKUs are not valid", re.IGNORECASE),
        _invalid_mskus,
    ),
    (
        re.compile(r"\bFBA_INB_004[23]\b", re.IGNORECASE),
        _removed_products,
    ),
    (
        re.compile(f"{_APPROVAL_REQUIRED.pattern}|{_COMPLIANCE_REQUIRED.pattern}", re.IGNORECASE),
        _product_issues,
    ),
    (
        re.compile(r"\bFBA_INB_0050\b|no fulfillment centers? in the destination country capable of receiving (?:this|the) product", re.IGNORECASE),
        _product_issues,
    ),
    (
        re.compile(r"Provided address is invalid", re.IGNORECASE),
        _invalid_address,
    ),
    (
        
        
        
        
        _MISSING_PACKAGE_INFO,
        _missing_package_info,
    ),
    (
        re.compile(r"exceeds the allowed volume for .* storage", re.IGNORECASE),
        _storage_volume_exceeded,
    ),
    (
        
        
        re.compile(r"server-side error occurred", re.IGNORECASE),
        "Amazon 那边的服务器临时出错了,不是这票货的数据问题,过十来分钟再试一次。",
    ),
    (
        
        re.compile(r"box containing standard-size units cannot exceed", re.IGNORECASE),
        _box_over_weight_limit,
    ),
    (
        
        
        re.compile(r"must be marked .{0,3}Heavy Package", re.IGNORECASE),
        None,
    ),
)

_HAND_TO_SUPPORT = "处理不了时请把上面这段交给技术人员。"


def display_saved_fba_error(message: Optional[str]) -> Optional[str]:
    """旧记录在读取时翻译；不改数据库，也不编造已丢失的商品名单。"""
    if not message:
        return message
    pattern = re.compile(
        r"Amazon 的说明(?:（共 (?P<count>\d+) 处）)?："
        
        r"(?P<body>(?:(?!Amazon 的说明)[^\[\]\r\n])*)"
        r"\[(?P<code>FBA_INB_(?:004[23]|0021|0249|0050|0074))\]",
        re.IGNORECASE,
    )

    def explain(match):
        code = match.group("code").upper()
        group = [f"{match.group('body')} [{code}]"]
        count = int(match.group("count") or 1)
        if code in {"FBA_INB_0042", "FBA_INB_0043"}:
            return _removed_products(group, count)
        return _product_issues(group, count, historical=True)

    result, replaced = pattern.subn(explain, message)
    
    restriction_pattern = re.compile(
        r"Amazon (?:要求先通过商品审批|暂不允许商品入仓)"
        r"（(?P<code>FBA_INB_(?:0021|0249))，共 (?P<count>\d+) 处）"
        r"[^\r\n]*?(?:审批通过后|解除限制后)再重试当前任务。"
    )
    matches = list(restriction_pattern.finditer(result))
    if len({match.group("code") for match in matches}) > 1:
        issues = []
        omitted = {}
        for match in matches:
            code = match.group("code")
            named = re.search(r"涉及 MSKU：([^。]*)", match.group())
            listed = named.group(1) if named else ""
            more = re.search(r"（另有 (\d+) 个）$", listed)
            if more:
                omitted[code] = omitted.get(code, 0) + int(more.group(1))
                listed = listed[:more.start()]
            issues.append((code, int(match.group("count")), listed.split("、") if listed else []))
        combined = _combined_product_restrictions(issues, historical=True, omitted=omitted)
        first = matches[0].start()
        result = restriction_pattern.sub(lambda match: combined if match.start() == first else "", result)
        replaced += len(matches)
    if replaced and "Amazon 的说明" not in result:
        result = result.replace(_HAND_TO_SUPPORT, "").rstrip()
    return result


def humanize_amazon_messages(messages: Sequence[str]) -> str:
    """把 Amazon 重复的英文拒绝拧成一句可执行的中文。

    有真实原因时丢掉提示性的行,重复的抱怨记数而不是全贴出来,
    不认识的原样保留 Amazon 自己的话**一次**,不静默丢信息。
    """
    texts = [" ".join(str(message).split()) for message in messages if message]
    if not texts:
        return ""
    actionable = [text for text in texts if _explain(text) is not False]
    if not actionable:
        
        return "Amazon 只返回了提示信息，没有说明具体原因，请稍后重试。"

    grouped = {}
    for text in actionable:
        
        
        rule = _find_rule(text)
        grouped.setdefault(rule[0] if rule else _shape(text), []).append(text)

    lines = []
    unexplained = False
    for group in grouped.values():
        explanation = _explain(group[0])
        if callable(explanation):
            
            lines.append(explanation(group, len(group)))
            continue
        if explanation:
            lines.append(explanation.format(count=len(group)))
            continue
        unexplained = True
        suffix = f"（共 {len(group)} 处）" if len(group) > 1 else ""
        lines.append(f"Amazon 的说明{suffix}：{group[0][:300]}")
    if unexplained:
        
        lines.append(_HAND_TO_SUPPORT)
    return "\n".join(lines)


def _find_rule(text: str) -> Optional[Tuple[Any, _Explanation]]:
    for rule in _MESSAGE_RULES:
        if rule[0].search(text):
            return rule
    return None


def _explain(text: str) -> Union[_Explanation, bool]:
    """返回解释;不认识返回 None;是提示性的返回 False。"""
    rule = _find_rule(text)
    if rule is None:
        return None
    return False if rule[1] is None else rule[1]


def _shape(text: str) -> str:
    normalized = text
    for pattern in _VARIABLE_PARTS:
        normalized = pattern.sub("*", normalized)
    return normalized


def humanize_operation_problems(problems: Any) -> str:
    """异步操作的 problems 和同步拒绝走同一套解释。"""
    if not isinstance(problems, list):
        return ""
    messages = []
    for problem in problems:
        if not isinstance(problem, Mapping):
            continue
        message = str(problem.get("message") or "").strip()
        if not message:
            continue
        code = str(problem.get("code") or "").strip()
        if "provided address is invalid" in message.lower():
            message += " " + " ".join(address_validation_codes(problem.get("details")))
        if code.upper() in _CODES_WITH_MSKU_DETAILS and isinstance(problem.get("details"), str):
            message += f" {problem['details']}"
        
        messages.append(f"{message} [{code}]" if code else message)
    return humanize_amazon_messages(messages)


PRODUCT_RESTRICTION_REASONS = {
    "FBA_INB_0021": "该商品需要先取得 Amazon 审批，原入仓请求未通过",
    "FBA_INB_0249": "Amazon 以商品合规限制拒收；未说明是禁售、召回还是缺少合规资料",
    "FBA_INB_0050": "Amazon 表示目的国暂无可接收该商品的仓库；未说明具体原因",
    "FBA_INB_0042": "Amazon 未接受该商品，请核对本店铺 MSKU 与 ASIN 的关联",
    "FBA_INB_0043": "Amazon 未接受该商品，请核对本店铺 MSKU 与 ASIN 的关联",
}

_CODES_WITH_MSKU_DETAILS = {*PRODUCT_RESTRICTION_REASONS, "FBA_INB_0074"}


def product_restriction_problems(problems: Any) -> list[dict]:
    """只保留商品限制码和 MSKU，不保存原始 details 中的地址、凭证等内容。"""
    result = []
    if not isinstance(problems, list):
        return result
    for problem in problems:
        if not isinstance(problem, Mapping):
            continue
        code = str(problem.get("code") or "").upper()
        if code not in PRODUCT_RESTRICTION_REASONS or str(problem.get("severity", "ERROR")).upper() != "ERROR":
            continue
        text = " ".join(str(problem.get(key) or "") for key in ("details", "message"))
        mskus = re.findall(r"resource '([^'\r\n]{1,200})'", text, re.IGNORECASE) or [""]
        for msku in mskus:
            item = {"code": code, "msku": msku}
            if item not in result:
                result.append(item)
    return result


def _is_advisory(message: str) -> bool:
    return message.upper().startswith("WARNING")


def amazon_messages_from_details(details: Any) -> Tuple[str, ...]:
    """从门户 `SpApiError.details` 里挖出 Amazon 的全部错误消息,提示性的排到后面。

    ★ 必须收全:Amazon 会把 "WARNING: ..." 放第一条、真正的 ERROR 放第二条。
      只取第一条会把真实原因藏起来。
    """
    if not isinstance(details, Mapping):
        return ()
    errors = details.get("errors")
    if not isinstance(errors, list):
        return ()
    messages = []
    for entry in errors:
        if not isinstance(entry, Mapping):
            continue
        value = entry.get("message")
        if not isinstance(value, str):
            continue
        cleaned = " ".join(value.split()).strip()[:1000]
        if cleaned:
            code = str(entry.get("code") or "").upper()
            if "provided address is invalid" in cleaned.lower():
                cleaned += " " + " ".join(address_validation_codes(entry.get("details")))
            if code in _CODES_WITH_MSKU_DETAILS:
                if isinstance(entry.get("details"), str):
                    cleaned += f" {entry['details']}"
                cleaned += f" [{code}]"
            elif (
                str(entry.get("code") or "").upper() == "UNAUTHORIZED"
                and isinstance(entry.get("details"), str)
                and "The LWA secret token you provided has expired" in entry["details"]
            ):
                cleaned += f" {entry['details'][:200]}"
            messages.append(cleaned)
    return tuple(sorted(messages, key=_is_advisory))


def _redact(text: str) -> str:
    return re.sub(
        r"(?i)(token|secret|password|authorization)\s*[:=]\s*\S+",
        r"\1=[已隐藏]",
        text,
    )


def human_fba_error(error: BaseException, *, operation: Optional[str] = None) -> str:
    """把 FBA 流程里抛出的任何失败变成给运营看的一句话。"""
    
    from listing.services.sp_api_client import SpApiError

    from .inbound_client import FbaInboundResponseError, FbaNetworkError
    from .plan_parser import FbaPlanValidationError
    from .workflow import FbaWorkflowError

    
    if isinstance(error, (FbaWorkflowError, FbaPlanValidationError, FbaNetworkError)):
        return str(error)
    if isinstance(error, FbaInboundResponseError):
        return f"Amazon 返回了无法识别的数据:{error}"
    if isinstance(error, SpApiError):
        name = (
            _OPERATION_NAMES.get(operation, f"执行 {operation}")
            if operation
            else "执行该操作"
        )
        explained = humanize_amazon_messages(amazon_messages_from_details(error.details))
        if explained:
            return f"Amazon 拒绝{name}。{explained}"
        return f"Amazon 拒绝{name}：{status_hint(error.status_code)}"
    if isinstance(error, Exception):
        message = _redact(" ".join(str(error).split()).strip() or "未提供错误说明")
        return f"系统内部错误（{type(error).__name__}）：{message[:1000]}"
    return "创建任务意外中断，请确认服务仍在运行后重试。"
