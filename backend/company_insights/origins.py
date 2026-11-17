"""Research hypotheses for non-electric product families, not market validation.

Only catalog evidence is observed. Customer jobs, value and adjacencies are
explicit hypotheses; neither a title match nor shop coverage proves demand.
"""
from __future__ import annotations

import re
from datetime import date

from .calendar import market_calendar, relevant_events

METHOD_SOURCES = [
    {"title": "用户任务：JTBD", "url": "https://www.christenseninstitute.org/theory/jobs-to-be-done/"},
    {"title": "需求与价值：Value Proposition Canvas", "url": "https://www.strategyzer.com/library/the-value-proposition-canvas"},
]
PRODUCT_REFERENCES = {
    "storage": [{"title": "OXO 可调抽屉整理件", "url": "https://www.oxo.com/adjustable-deep-drawer-organizer.html"}],
    "travel": [{"title": "Eagle Creek Pack-It旅行整理系列", "url": "https://eaglecreek.com/collections/pack-it-organization"}],
    "garden": [{"title": "Gardener’s Supply 植物固定夹", "url": "https://www.gardeners.com/products/plant-support-clips"}],
}



FAMILIES = [
    dict(id="dressup", category="装扮配件", seed="成人主题装扮配件套装",
         keywords=("装扮", "海盗", "costume", "pirate", "fancy dress"),
         user="参加主题派对的成人", scene="派对前快速准备造型", job="用较少搭配时间，完成清楚可辨的主题形象",
         pain="配件分散购买，风格或尺寸不一致", value="按主题配齐、清楚展示实物和适用尺寸",
         extensions=[("同需求", "生日/婚礼拍照道具", "从个人造型延伸到多人合照"), ("同能力", "活动配件分装收纳袋", "复用多件套组合、包装与图片表达能力")],
         checks="核对主题/图案授权、成人与儿童定位及尺寸退货原因", season="主题派对可全年；万圣节/圣诞题材需单独看当地需求", calendar="Halloween Christmas costume"),
    dict(id="hosting", category="聚会与布置", seed="可重复使用的桌旗与拍照背景布",
         keywords=("桌旗", "背景布", "table runner", "photo backdrop", "party banner"),
         user="筹办家庭聚会的主人", scene="生日、节日聚餐前布置空间", job="用有限预算快速形成协调的聚会氛围",
         pain="布置件风格不统一、尺寸不合、清理麻烦", value="明确尺寸和组合示例，便于收纳并重复使用",
         extensions=[("同需求", "餐桌装饰/座位卡套件", "从背景延伸到整桌布置"), ("跨场景", "日常餐桌布艺", "检验聚会美观需求能否延伸到日常家居")],
         checks="核对材质、洗护、色差和实际布置尺寸", season="全年聚会；节庆款与日常款分开测试", calendar="Christmas Easter Thanksgiving table runner"),
    dict(id="storage", category="家居收纳", seed="抽屉分隔板与布艺收纳袋",
         keywords=("收纳袋", "分隔板", "收纳盒", "drawer divider", "storage bag", "storage bags", "drawer organizer"),
         user="整理衣物和小物的家庭用户", scene="抽屉杂乱、换季整理", job="把物品分区并在需要时迅速找到",
         pain="空间尺寸不匹配、隔板移动、收纳后看不见内容", value="尺寸可选、分区清楚、取用方便",
         extensions=[("同需求", "衣柜/床底收纳", "扩大整理空间"), ("跨场景", "旅行衣物分装", "把分区取用需求迁移到行李箱")],
         checks="核对内外尺寸、承重、面料和包装体积", season="全年需求假设；换季是待验证的场景", calendar="storage bag"),
    dict(id="cleaning", category="手动清洁", seed="超细纤维清洁布与替换拖布",
         keywords=("清洁布", "拖布", "拖把头", "cleaning cloth", "cleaning cloths", "mop pad", "mop pads", "mop head", "mop heads"),
         user="负责家庭日常清洁的人", scene="桌面/地面脏污和清洁耗材更换", job="较省力地清洁表面，避免残留和刮伤",
         pain="吸水差、掉毛、不适配原工具", value="明确适用表面、尺寸与替换兼容关系",
         extensions=[("同需求", "缝隙刷/手动刮水器", "覆盖同一次清洁中的不同位置"), ("跨场景", "汽车内饰清洁布", "迁移表面清洁需求，重新验证材质适配")],
         checks="核对吸水/掉毛、洗护寿命、兼容型号和表面划伤", season="全年清洁；季节提升尚无验证", calendar="microfiber cleaning"),
    dict(id="travel", category="旅行整理", seed="行李分装袋与透明洗漱包",
         keywords=("洗漱包", "行李分装", "打包袋", "packing cube", "packing cubes", "toiletry bag", "toiletry bags", "travel organizer"),
         user="短途出行或度假的成人", scene="出发前打包和旅途中取用", job="把衣物洗护用品分区，便于查找和整理",
         pain="散乱、渗漏、箱包空间利用差", value="分区明确、尺寸兼容行李箱、易清洁",
         extensions=[("同需求", "旅行鞋袋/洗衣袋", "区分干净与待洗物"), ("跨场景", "健身房洗漱收纳", "验证同一人群的日常往返场景")],
         checks="核对拉链、缝线、防漏实测；不把透明等同于安检合规", season="旅游档期按国家和目的地核实，不统一套用北半球暑期", calendar="beach travel"),
    dict(id="kitchen", category="厨房与餐桌", seed="手动烘焙裱花袋与裱花嘴",
         keywords=("裱花", "piping bag", "piping bags", "piping tips"),
         user="家庭烘焙的人", scene="聚餐前制作和装饰糕点", job="方便地完成糕点造型和装饰",
         pain="工具不适配、清理麻烦、储存占空间", value="尺寸与使用方式明确，易洗易收纳",
         extensions=[("同需求", "蛋糕模具/烘焙工具收纳", "组织同一烘焙过程中的小工具"), ("跨场景", "聚会食品防护罩", "从准备糕点扩展到聚会供餐，另验新需求")],
         checks="核对食品接触材质、耐温范围和清洗方式", season="日常烘焙；节庆聚餐提升需验证", calendar="Christmas baking"),
    dict(id="craft", category="手工与缝纫", seed="刺绣衬纸与缝纫整理配件",
         keywords=("刺绣衬", "刺绣套件", "刺绣工具", "缝纫针", "绣线", "绣绷", "水溶纸",
                   "embroidery stabilizer", "embroidery paper", "embroidery kit", "embroidery kits",
                   "sewing kit", "sewing kits", "sewing machine needles", "sewing needles", "sewing accessories"),
         excludes=("儿童", "kids", "children"),
         user="家庭手作爱好者", scene="制作衣物图案、手工礼物或修补", job="更容易地固定材料、完成稳定的手工作品",
         pain="材料移位、操作说明不清、规格选择困难", value="规格说明和操作示例清楚，材料表现稳定",
         extensions=[("同需求", "绣线/工具整理", "减少准备和收尾时间"), ("跨场景", "纸艺/礼物包装工具", "复用小配件套装能力，重新验证材料和人群")],
         checks="核对衬纸适配工艺、溶解/清除条件及说明；不含电动缝纫工具", season="全年兴趣；节日礼物制作窗口需验证", calendar="Christmas craft gift"),
    dict(id="garden", category="园艺小配件", seed="植物固定夹与园艺绑带",
         keywords=("植物夹", "园艺绑带", "植物固定", "plant clip", "plant clips", "plant tie", "plant ties", "garden tie", "garden ties"),
         user="阳台/庭院种植者", scene="植株生长时固定茎蔓和标记", job="支撑植物且减少损伤，方便维护",
         pain="固定太紧伤茎、户外老化、标记不清", value="规格适配、便于调整、说明耐候条件",
         extensions=[("同需求", "植物标签/支撑配件", "覆盖种植维护环节"), ("跨场景", "家庭线材整理带", "复用可调整固定结构，验证材质和承载差异")],
         checks="核对植株适用尺寸、耐候和包装数量；不延伸农药/电动工具", season="南北半球种植季相反，需再核对气候区", calendar="garden plant spring"),
    dict(id="fitness", category="非电运动配件", seed="阻力带与运动头带",
         keywords=("阻力带", "弹力带", "运动头带", "resistance band", "exercise band", "sports headband"),
         user="居家或健身房锻炼的成人", scene="训练前准备和训练中辅助", job="方便携带训练配件并保持使用舒适",
         pain="阻力标注不清、打滑、头带不适", value="规格明确、稳定性和舒适性可验证",
         extensions=[("同需求", "训练配件收纳包", "组织整套训练物品"), ("跨场景", "徒步速干头巾", "迁移吸汗舒适需求，验证新场景")],
         checks="核对断裂/滑脱、阻力标定和皮肤接触材料，不作医疗功效承诺", season="全年训练；户外场景按目的地季节核实", calendar="sports summer"),
    dict(id="pet", category="宠物日用配件", seed="宠物拾便袋收纳器与手动梳毛手套",
         keywords=("拾便", "梳毛手套", "pet grooming glove", "poop bag", "poop bags", "dog waste bag", "dog waste bags"),
         user="日常照顾犬猫的主人", scene="遛宠和家庭清洁整理", job="方便处理日常照料中的卫生与收纳",
         pain="外出忘带耗材、取用麻烦、毛发难清", value="便携取用、适配尺寸、使用说明清楚",
         extensions=[("同需求", "遛宠随行收纳包", "组织同一次外出的用品"), ("跨场景", "家居手动除毛刷", "从宠物照料延伸到家具清洁")],
         checks="核对皮肤适用性、小件脱落、耐用性；不涉及饲料/药品/电器", season="全年照料；不同毛型及户外气候需分开验证", calendar="pet grooming"),
    dict(id="office", category="办公与学习整理", seed="长尾夹与桌面文件分隔件",
         keywords=("长尾夹", "文件夹", "回形针", "binder clip", "binder clips", "paper clip", "file organizer"), excludes=("花盒", "gift box"),
         user="办公室或居家学习的成人", scene="文件归类、桌面整理和任务标记", job="让资料有序且容易取用",
         pain="分类不清、小件易丢、夹具尺寸不合", value="规格可辨、组合数量合理、整理示例清楚",
         extensions=[("同需求", "标签/文件收纳套件", "完善归类取用"), ("跨场景", "手工材料分装", "复用小件分类与包装能力")],
         checks="核对夹持规格、边缘和耐用性；开学人群不由办公标题推定", season="全年办公；各国开学日期另行核实", calendar="office organizer"),
    dict(id="bath", category="卫浴与洗衣配件", seed="洗衣网袋与手动排水口滤网",
         keywords=("洗衣袋", "洗衣网", "排水口", "laundry bag", "laundry bags", "drain strainer", "drain catcher"),
         user="负责衣物清洗和卫浴整理的人", scene="洗衣分类、拦截毛发和清理", job="保护衣物或减少日常清理负担",
         pain="网袋破损、拉链勾衣、滤网尺寸不合", value="尺寸适配、结构可靠、便于清理",
         extensions=[("同需求", "衣物分类/晾晒小配件", "覆盖洗护前后环节"), ("跨场景", "旅行待洗衣物袋", "迁移干净/待洗分离需求")],
         checks="核对尺寸、材质和清洗寿命；不含电热/消毒电器", season="全年洗护，不预设季节增长", calendar="laundry bag"),
]

POWERED = re.compile(r"带电|电动|充电|电池|电热|电暖|电源|电子|发光|灯串|加热|电线|蓝牙|无线耳|"
                     r"\b(?:electric\w*|battery|batteries|rechargeable|usb|led|bluetooth|heated|powered)\b", re.I)


def _matches(term: str, value: str) -> bool:
    return bool(re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", value, re.I)) if term.isascii() else term in value


def build_origins(rows: list[dict], sites: list[str], today: date, *, truncated=False) -> dict:
    """Aggregate only provided, ACL-filtered rows. No global catalog lookup."""
    products = {}
    blocked = set()
    for row in rows:
        sku = str(row.get("local_sku") or "").strip()
        if not sku:
            continue
        title = " ".join(str(row.get(key) or "") for key in ("local_name", "name"))
        if POWERED.search(title):
            blocked.add(sku)
        product = products.setdefault(sku, {"sku": sku, "names": [], "sids": set(), "offers": 0})
        product["names"].append(title.strip())
        product["sids"].add(str(row["sid"]))
        product["offers"] += 1
    calendars = {site: market_calendar(site, today) for site in sorted(set(sites))}
    families = []
    for family in FAMILIES:
        matched = []
        for sku, product in products.items():
            if sku in blocked:
                continue
            name = next((name for name in product["names"]
                         if any(_matches(k, name) for k in family["keywords"])
                         and not any(_matches(k, name) for k in family.get("excludes", ()))), None)
            if name:
                matched.append({"sku": sku, "name": name, "shops": len(product["sids"]), "offers": product["offers"],
                                "powerStatus": "标题初筛，实物与规格待核对"})
        matched.sort(key=lambda row: (-row["shops"], row["sku"]))
        contexts = []
        for site, calendar in calendars.items():
            events = relevant_events(family["calendar"], "", calendar["events"])
            contexts.append({"site": site, **calendar["context"], "events": [
                {key: event[key] for key in ("title", "date", "prepareBy", "planningStatus", "source")}
                for event in events[:3]]})
        families.append({key: value for key, value in family.items() if key not in ("keywords", "calendar", "excludes")} | {
            "status": "可见货盘有线索" if matched else "探索方向，未匹配可见货盘",
            "matchedProducts": len(matched), "anchors": matched[:6], "contexts": contexts,
            "references": [{**reference, "reviewedOn": "2026-10-26"} for reference in PRODUCT_REFERENCES.get(family["id"], [])],
            "extensions": [{"relation": relation, "product": product, "reason": reason}
                           for relation, product, reason in family["extensions"]]})
    return {"asOf": today.isoformat(), "families": families, "sources": METHOD_SOURCES,
            "catalogProducts": len(products), "screenedOut": len(blocked), "truncated": truncated,
            "notes": ["原点产品指便于验证一个需求并向外延伸的起点；不是全公司唯一产品，也不是已验证爆款。",
                      "首批12个研究产品族，分别从非电产品出发；覆盖方向有限，不是Amazon完整类目树。",
                      "用户、场景、需求、价值及延伸关系均为研究假设；只有SKU、名称和可见店铺覆盖来自当前在售货盘。",
                      "标题初筛会排除显式电气词，未匹配不证明无电；只研究非电种子，录入候选前须核对实物和规格。",
                      "按本地SKU去重；同一SKU可涉及多个需求族，族计数不可相加。店铺覆盖多不等于需求强或利润好。",
                      "没有匹配只说明当前账号范围/本次样本没有线索，不代表公司从未经营或市场没有需求。",
                      "先核对目标国家关键词、竞品评价、采购/物流成本与退货原因，再小批试销复盘；不自动建品或采购。"]}
