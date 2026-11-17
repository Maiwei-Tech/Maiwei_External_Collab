
"""See the collaboration README for environment and data scope."""
import json
import requests
import logging
import random
import os
import re
import sys
import time  
from time import sleep  
from listing.db import get_db_engine  
from listing.services.copy_language import copy_language_meta, requires_french_copy, with_copy_language_instruction
import base64  


APP_ID = os.environ.get("FEISHU_APP_ID", "")
APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "")
APP_TOKEN = os.environ.get("FEISHU_APP_TOKEN", "")
TABLE_ID = os.environ.get("FEISHU_TABLE_ID", "tbl1fpJc59sbAOtn")
VIEW_ID = os.environ.get("FEISHU_VIEW_ID", "vewlZe5ntX")
FEISHU_BASE_URL = "https://open.feishu.cn/open-apis/bitable/v1/apps"




ITEM_HIGHLIGHTS_FEISHU_FIELD = os.environ.get("ITEM_HIGHLIGHTS_FEISHU_FIELD", "")


TOKEN_EXPIRE_TIME = 7200
TOKEN_REFRESH_BUFFER = 300
GLOBAL_TOKEN = {
    "token": None,
    "expire_at": 0
}





APINEBULA_API_KEY = os.environ.get("APINEBULA_API_KEY", "")
APINEBULA_BASE_URL = os.environ.get("APINEBULA_BASE_URL", "https://api.yhlxj.ai/v1")
APINEBULA_CHAT_URL = APINEBULA_BASE_URL.rstrip("/") + "/chat/completions"






_APINEBULA_FALLBACK_BASES = [
    "https://apinebula.ai/v1",      
    "https://api.yhlxj.ai/v1",      
    "https://apinebula.com/v1",     
]


def _apinebula_chat_urls() -> list:
    """按优先级去重返回候选 chat 端点:当前配置的排第一,其余作兜底。"""
    seen, out = set(), []
    for base in [APINEBULA_BASE_URL] + _APINEBULA_FALLBACK_BASES:
        u = str(base or "").rstrip("/") + "/chat/completions"
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out

MODEL_NAME = os.environ.get("APINEBULA_MODEL_NAME", "claude-opus-5-5")

COPY_MODEL_NAME = os.environ.get("APINEBULA_COPY_MODEL_NAME", "claude-opus-5-5")
REASONING_EFFORT = os.environ.get("APINEBULA_REASONING_EFFORT", "medium")  
MAX_OUTPUT_TOKENS = int(os.environ.get("APINEBULA_MAX_TOKENS", "8192"))
APINEBULA_TIMEOUT = int(os.environ.get("APINEBULA_TIMEOUT", "300"))
SEND_IMAGE_TO_MODEL = os.environ.get("APINEBULA_SEND_IMAGE", "1") != "0"  


COMPETITOR_MAX_ASINS = 10           
COMPETITOR_MAX_BULLETS = 5          
COMPETITOR_DESC_MAX_CHARS = 800     
COMPETITOR_MAX_REVIEWS = 3          


COPY_SHARED_RUN_WORDS = 8           
COPY_JACCARD_THRESHOLD = 0.6        


SITE_TO_API_COUNTRY = {
    "US": "US", "UK": "GB", "GB": "GB", "DE": "DE", "FR": "FR",
    "IT": "IT", "ES": "ES", "AU": "AU", "JP": "JP", "CA": "CA",
}




TITLE_MAX_CHARS = 75
ITEM_HIGHLIGHTS_MAX_CHARS = 125     





BULLET_MAX_CHARS = 255              
BULLET_MIN_CHARS = 10               
BULLET_MIN_COUNT = 3                
DESCRIPTION_MAX_CHARS = 2000


SEARCH_TERMS_MAX_CHARS = 200
SEARCH_TERMS_MAX_BYTES = 250

TITLE_BANNED_CHARS = list("!$?_{}^¬¦~#<>|*;")
TITLE_MAX_WORD_REPEAT = 2           





_PERSONA_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS listing_copy_persona (
    developer VARCHAR(64) NOT NULL PRIMARY KEY,
    site VARCHAR(8) NULL,
    system_instruction MEDIUMTEXT NOT NULL,
    enabled TINYINT NOT NULL DEFAULT 1,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运营专家文案 system_instruction'
"""


def ensure_persona_table_and_seed():
    """运维显式建表/灌种子；定时任务和请求路径均不调用。"""
    try:
        from listing.services.copy_persona_seed import PERSONA_SEED, PERSONA_SITE
    except Exception as e:
        print(f"  > ⚠️ 专家 prompt 种子导入失败(将只用 DB 现有行):{e}")
        PERSONA_SEED, PERSONA_SITE = {}, {}
    conn = get_db_engine().raw_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(_PERSONA_TABLE_DDL)
            for name, instr in (PERSONA_SEED or {}).items():
                cur.execute(
                    "INSERT IGNORE INTO listing_copy_persona (developer, site, system_instruction) VALUES (%s, %s, %s)",
                    (name, (PERSONA_SITE or {}).get(name), instr),
                )
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"  > ⚠️ 专家 prompt 建表/播种失败(将只用 DB 现有行):{e}")
    finally:
        conn.close()


def load_persona_map():
    """从 listing_copy_persona 读 {运营: system_instruction}(enabled=1)。失败返回空 dict(全走默认指令)。"""
    m = {}
    try:
        conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT developer, system_instruction FROM listing_copy_persona WHERE enabled = 1")
                for dev, instr in cur.fetchall():
                    if dev and instr:
                        m[str(dev)] = instr
        finally:
            conn.close()
        print(f"  > 🎭 专家 prompt 已加载:{len(m)} 个运营(DB listing_copy_persona)")
    except Exception as e:
        print(f"  > ⚠️ 读取专家 prompt 失败,全走默认指令:{e}")
    return m


def load_persona_site_map():
    """See the collaboration README for environment and data scope."""
    m = {}
    try:
        conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT developer, site FROM listing_copy_persona WHERE enabled = 1")
                for dev, site in cur.fetchall():
                    if dev and site and str(site).strip():
                        m[str(dev)] = str(site).strip().upper()
        finally:
            conn.close()
    except Exception as e:
        print(f"  > ⚠️ 读取运营站点配置失败,回落文本推断:{e}")
    return m




COMMON_METHODOLOGY_BASE = """

# ===== 文案生成方法论(强制遵守:A9 → AI/Alexa 时代) =====

## 零、底层逻辑:从「关键词匹配」到「AI 讲给用户听」
A9 时代靠堆词、堆重复关键词、无限叠属性词;但现在 AI(Alexa/语音购物)会把你的产品「讲给用户听」。
AI 重视的是【自然语言 + 结构化内容】,不是关键词堆砌。所以整篇文案必须能让 AI 清楚地解释:
这个产品是什么、适合谁、解决什么问题。堆词对 AI 无效,自然语言和清晰结构才有效。

## 一、字段分工(亚马逊 2026-07-27 新规核心)
- **【全文不写品牌】**:标题、Item Highlights、五点、描述一律不要添加任何品牌名(自有品牌与任何品牌词都不写),不要凭空编造品牌。
- **标题(Title,≤75 字符)= 保身份**:让 AI 一眼能把产品讲清楚。
- **Item Highlights(≤125 字符)= 保点击**:一句自然语言写出 材质/场景/核心利益点/适合人群/差异优势。可搜索,展示在搜索结果标题下方与详情页,写成正常人能读懂的完整句子,不是关键词拼盘。
- **五点(Bullets)= 保转化**:每条像在回答一个具体购买问题,承接 Item Highlights,不要重复标题。
- **描述(Description)= AI 重点学习区**:文本容量最大,是 AI 重点学习区域,负责展开场景、使用过程、竞品对比与补充信息。

## 二、标题写作要求(品名 + 核心差异点 + 使用场景/目标人群)
- 核心结构:**品名 + 核心差异点 + 使用场景/目标人群**,让 AI 更好收录和识别。
- 不堆词、不堆重复关键词、不无限叠属性词;用自然语言把「这是什么 + 关键差异 + 给谁用/什么场景」讲清楚。
- 必须一次性写到 ≤75 字符(含空格),不要写长再依赖截断;开头不要放品牌名。
- 标题里不要放:Best、Premium、High Quality、Gift for Men Women、Multiple Use、重复主词、无意义形容词。
- 标题塞不下的材质/场景/兼容性,优先放进 Item Highlights,再溢出到五点和描述。

## 三、Item Highlights 写作要求(保点击)
- 不是标题垃圾桶,不要把删掉的词原样堆进来,要重组成一句完整、可搜索、能促成点击的自然语言句子。
- 推荐写法:材质 + 使用场景 + 核心利益点 / 兼容性 + 解决的问题 + 适合人群。
- 反例(禁止):Waterproof, Portable, Lightweight, Travel, Home, Office, Gift
- 正例:Lightweight waterproof design for travel, home storage, and everyday outdoor use.
- 【必填字段】Item Highlights 绝对不能留空,必须输出 [HIGHLIGHTS_START]/[HIGHLIGHTS_END] 块。

## 四、五点写作要求(每条都在回答一个具体问题)
- 不要写空泛的营销语言,每一条都像在回答消费者的一个具体问题。
- 推荐结构(逐条):**这是什么 —— 解决什么问题 —— 有什么功能 —— 适合谁/哪里用 —— 为什么更好**。
- 每条五点清晰对应【一个使用场景或一个痛点】,堆词对 AI 无效。
- 关键动作:多看自己产品与竞品的评论,提炼【高频问题 / 高频使用场景 / 高频用户表达】,把这些真实用户语言自然埋进五点里——这往往是 AI 最重视的内容。

## 五、产品描述写作要求(AI 重点学习区,做好四件事)
不要写成参数表、功能清单、形容词合集。描述区文本容量最大,是 AI 重点学习区域,重点做四件事:
1. **场景分段**:按不同使用场景分段铺开,让 AI 学到产品在哪些场景下被使用。
2. **使用过程描述**:描述实际使用流程/步骤/体验,而不是只罗列功能。
3. **与竞品对比差异化**:讲清为什么选我、和传统方案/同类产品的差异。
4. **补充信息**:解释、补充标题和五点没写完的规格、卖点、注意事项。

## 六、COSMO + Rufus 双引擎(配合上面结构同时优化)
- COSMO(语义/常识图谱):写出产品的【使用场景、互补品、关联需求】,自然嵌入「什么人 + 什么场景 + 什么问题 + 什么结果」的语义链,用自然语言长尾语义,不堆纯关键词。
- Rufus(AI 导购):文案要能回答用户在 Rufus 中可能提出的问题("Is this suitable for X?" / "Can I use it for Y?" / "How long does it last?" / "What's the difference between A and B?"),五点与描述主动答疑,带对比性语言与适用人群明示。

## 七、Listing 字段结构与字符数强制要求
最终文案必须严格按照以下结构输出,标记必须原样保留,不要翻译、不要修改、不要删除:

[TITLE_START]
标题内容(品名 + 核心差异点 + 使用场景/目标人群),≤75 字符(含空格)
[TITLE_END]

[HIGHLIGHTS_START]
Item Highlights 内容(一句自然语言:材质/场景/核心利益点),≤125 字符(含空格)
[HIGHLIGHTS_END]

[BULLETS_START]
1. 五点1(这是什么—解决什么问题—有什么功能—适合谁/哪里用—为什么更好),≤255 字符
2. 五点2,≤255 字符
3. 五点3,≤255 字符
4. 五点4,≤255 字符
5. 五点5,≤255 字符
[BULLETS_END]

[DESCRIPTION_START]
描述内容(场景分段 / 使用过程 / 竞品对比 / 补充信息),≤2000 字符(★ <br> 标签本身也算字符)
[DESCRIPTION_END]

字符数按实际输出字符计算,包含空格。所有字段必须宁可精简,也不能超出字符限制。

## 七之二、描述必须用 <br> 分行(2026-07-28 真机实测结论,不是风格建议)

真机验证(getListingsItem + 详情页 innerText 对照):
  <br>            → **真的换行**
  <p>             → **不换行**。19~22 个 <p> 渲染出来仍是一整坨,文字间连空格都没有
  <b> / <strong>  → **被 Amazon 剥掉**,字还在但不粗
  纯换行符 \\n     → **不保留**

所以描述**只能**用 <br> 分段:段内换行写 <br>,段间空行写 <br><br>。
禁止 <p> / <div> / <ul> / <li> / markdown / * / - 列表符 —— 它们要么不生效要么被剥。
描述里也禁止出现「Product Description」「Product Feature」这类模板抬头行和任何 emoji。

## 七之三、夸大与不可验证宣称(会被投诉、可能下架)

判断标准只有一条:**这句话能不能被验证**。不能验证的改成客观描述。

禁止:
  保证式    guaranteed / guarantee / money back / risk-free / lifetime warranty / lasts forever
  绝对化    will not slip / won't slide / never slips / will never / completely eliminates /
            instantly removes / zero effort / maintenance-free / fits all / works on any
  比较级    best in class / world's best / #1 / top rated / unbeatable / unmatched /
            superior to / outperforms
  促销词    free shipping / best price / cheapest / best seller / limited time / as seen on TV
  受监管    waterproof / antibacterial / medical grade / FDA approved / hypoallergenic /
            non-toxic / food grade / BPA free / organic / eco-friendly / biodegradable /
            sustainable / chemical-free / insect repellent(没有检测报告一律不写)

例外:**免责语境是好文案,要保留**。
  「The holder does not make the device waterproof」「requires no permanent modifications」
  这是安全提示不是宣称。

改写口径:molding securely → stretchy fit;will not slide down → stays comfortably in place;
highly elastic → stretchy fabric blend;breathable → lightweight / open-weave;
lasting comfort → comfortable feel。
"""


METHODOLOGY_TAIL_NO_ST = """本次【不要】输出后台搜索词(Search Terms)块。用户已提供目标关键词(Search Terms)作为生成依据,你只需围绕这些关键词把标题、Item Highlights、五点、描述写好即可。

# ===== 方法论结束 =====
"""


METHODOLOGY_TAIL_WITH_ST = f"""本次【必须】额外输出后台搜索词(Search Terms)块,追加在描述块之后:

[SEARCH_TERMS_START]
后台搜索词,全部小写、空格分隔、≤{SEARCH_TERMS_MAX_CHARS} 字符(含空格)
[SEARCH_TERMS_END]

## 八、后台搜索词写作要求(本次没有现成关键词库,需要你自己推导)
1. 从品名、产品图片、竞品标题/五点/描述/高赞评论中,反推真实买家会怎么搜这个产品(而不是卖家怎么描述)。
2. 全部小写,用空格分隔;不要逗号、不要引号、不要编号、不要换行、不要分类标题。
3. ≤{SEARCH_TERMS_MAX_CHARS} 字符(含空格),宁可少写也不能超。
4. 不要重复标题和 Item Highlights 里已经出现过的词(前台已收录,后台词是补位不是复读)。
5. 严禁出现任何品牌名、商标、竞品品牌、ASIN(B0 开头 10 位)、竞品型号。
6. 不写主观宣传词(best / cheap / top / new / hot 等),不写错别字变体,同一个词单复数只保留一种。
7. 优先覆盖:同义词与别称、使用场景、目标人群、材质与规格、搭配用途、长尾组合。
8. 语言与站点保持一致(法国站写法语词、德国站写德语词,以此类推)。

# ===== 方法论结束 =====
"""


def build_common_methodology(need_search_terms: bool = False) -> str:
    """根据本次是否需要 AI 生成后台搜索词,拼出对应版本的方法论。"""
    tail = METHODOLOGY_TAIL_WITH_ST if need_search_terms else METHODOLOGY_TAIL_NO_ST
    return COMMON_METHODOLOGY_BASE + tail



COMMON_METHODOLOGY = COMMON_METHODOLOGY_BASE + METHODOLOGY_TAIL_NO_ST







_EXPLICIT_SITE_MARKERS = [
    ("amazon uk", "UK"), ("amazon co uk", "UK"), ("amazon.co.uk", "UK"),
    ("united kingdom", "UK"), ("英国站", "UK"), ("英式英语", "UK"), ("英式英文", "UK"),
    ("amazon au", "AU"), ("amazon.com.au", "AU"), ("澳洲站", "AU"), ("澳大利亚站", "AU"),
    ("australian english", "AU"), ("澳洲", "AU"), ("澳大利亚", "AU"),
    ("amazon us", "US"), ("amazon.com", "US"), ("united states", "US"),
    ("美国站", "US"), ("american english", "US"), ("美语", "US"),
    ("amazon de", "DE"), ("德国站", "DE"), ("amazon.de", "DE"),
    ("amazon france", "FR"), ("法国站", "FR"), ("amazon.fr", "FR"),
    ("amazon italy", "IT"), ("意大利站", "IT"), ("amazon spain", "ES"), ("西班牙站", "ES"),
    ("amazon japan", "JP"), ("日本站", "JP"),
]


def detect_listing_language_and_site(system_instruction: str) -> dict:
    text = (system_instruction or "").strip().lower()

    rules = [
        {
            "patterns": [
                "amazon france", "amazon fr", "france", "français", "francais",
                "法语", "法国", "法文", "listing amazon france", "en français", "en francais"
            ],
            "lang_code": "fr",
            "lang_name_zh": "法语",
            "lang_name_native": "français",
            "site_code": "FR",
            "site_name_zh": "法国站",
            "site_name_native": "Amazon FR",
        },
        {
            "patterns": [
                "amazon germany", "amazon de", "germany", "deutsch", "german",
                "德语", "德国", "德文", "auf deutsch"
            ],
            "lang_code": "de",
            "lang_name_zh": "德语",
            "lang_name_native": "Deutsch",
            "site_code": "DE",
            "site_name_zh": "德国站",
            "site_name_native": "Amazon DE",
        },
        {
            "patterns": [
                "amazon italy", "amazon it", "italy", "italiano",
                "意大利语", "意大利", "意文", "in italiano"
            ],
            "lang_code": "it",
            "lang_name_zh": "意大利语",
            "lang_name_native": "italiano",
            "site_code": "IT",
            "site_name_zh": "意大利站",
            "site_name_native": "Amazon IT",
        },
        {
            "patterns": [
                "amazon spain", "amazon es", "spain", "español", "espanol",
                "西班牙语", "西班牙", "西文", "en español", "en espanol"
            ],
            "lang_code": "es",
            "lang_name_zh": "西班牙语",
            "lang_name_native": "español",
            "site_code": "ES",
            "site_name_zh": "西班牙站",
            "site_name_native": "Amazon ES",
        },
        {
            "patterns": [
                "amazon japan", "amazon jp", "japan", "japanese",
                "日语", "日本", "日文", "日本語"
            ],
            "lang_code": "ja",
            "lang_name_zh": "日语",
            "lang_name_native": "日本語",
            "site_code": "JP",
            "site_name_zh": "日本站",
            "site_name_native": "Amazon JP",
        },
        {
            
            
            
            
            
            "patterns": [
                "amazon us", "amazon.com", "united states", "american english",
                "美语", "美国"
            ],
            "lang_code": "en",
            "lang_name_zh": "英语",
            "lang_name_native": "English",
            "site_code": "US",
            "site_name_zh": "美国站",
            "site_name_native": "Amazon US",
        },
        {
            "patterns": [
                "amazon uk", "amazon co uk", "united kingdom", "british english",
                "uk", "英国站", "英国", "英式英语", "英式英文"
            ],
            "lang_code": "en",
            "lang_name_zh": "英语",
            "lang_name_native": "English",
            "site_code": "UK",
            "site_name_zh": "英国站",
            "site_name_native": "Amazon UK",
        },
        {
            "patterns": [
                "amazon au", "australia", "australian english",
                "澳洲", "澳大利亚", "澳大利亚站", "澳洲站"
            ],
            "lang_code": "en",
            "lang_name_zh": "英语",
            "lang_name_native": "English",
            "site_code": "AU",
            "site_name_zh": "澳洲站",
            "site_name_native": "Amazon AU",
        },
    ]

    
    
    
    
    
    by_site = {r["site_code"]: r for r in rules}
    for marker, site_code in _EXPLICIT_SITE_MARKERS:
        if marker in text and site_code in by_site:
            return by_site[site_code]

    for rule in rules:
        for pattern in rule["patterns"]:
            if pattern in text:
                return rule

    if re.search(r"\b(fr|français|francais)\b", text):
        return {
            "lang_code": "fr",
            "lang_name_zh": "法语",
            "lang_name_native": "français",
            "site_code": "FR",
            "site_name_zh": "法国站",
            "site_name_native": "Amazon FR",
        }

    if re.search(r"\b(de|deutsch|german)\b", text):
        return {
            "lang_code": "de",
            "lang_name_zh": "德语",
            "lang_name_native": "Deutsch",
            "site_code": "DE",
            "site_name_zh": "德国站",
            "site_name_native": "Amazon DE",
        }

    return {
        "lang_code": "en",
        "lang_name_zh": "英语",
        "lang_name_native": "English",
        "site_code": "UK",
        "site_name_zh": "英国站",
        "site_name_native": "Amazon UK",
    }


def map_site_to_api_country(language_meta: dict) -> str:
    site = (language_meta or {}).get("site_code", "US")
    return SITE_TO_API_COUNTRY.get(site, "US")





ASIN_URL_PATTERN = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|product|gp/offer-listing)/([A-Z0-9]{10})",
    re.IGNORECASE
)
ASIN_BARE_PATTERN = re.compile(r"\b(B0[A-Z0-9]{8})\b", re.IGNORECASE)


def extract_asins(raw: str, max_count: int = COMPETITOR_MAX_ASINS) -> list:
    """See the collaboration README for environment and data scope."""
    if not raw:
        return []

    asins = []
    seen = set()

    for m in ASIN_URL_PATTERN.finditer(raw):
        a = m.group(1).upper()
        if a not in seen:
            seen.add(a)
            asins.append(a)

    
    for m in ASIN_BARE_PATTERN.finditer(raw):
        a = m.group(1).upper()
        if a not in seen:
            seen.add(a)
            asins.append(a)

    return asins[:max_count]


def fetch_competitor_details(asins: list, api_country: str = "US") -> list:
    """See the collaboration README for environment and data scope."""
    if not asins:
        return []

    out = []
    for asin in asins[:COMPETITOR_MAX_ASINS]:
        try:
            from listing.services.competitor_scraper import fetch_product_details as _scrape
            d = _scrape(asin, api_country)
            if isinstance(d, dict) and (d.get("product_title") or "").strip():
                out.append(d)
        except Exception as e:
            print(f"  > ⚠️ 自研爬虫抓 {asin}({api_country})失败:{type(e).__name__}: {str(e)[:100]}")

    if out:
        
        
        
        print(f"  > [scraper] 自研爬虫取到 {len(out)}/{len(asins[:COMPETITOR_MAX_ASINS])} 个竞品详情")
    return out


def build_competitor_reference(details_list: list) -> str:
    """把竞品 data 整理成给 AI 的参考文本:标题 / 五点 / 描述 / 高赞评论关注点。"""
    if not details_list:
        return ""

    blocks = []
    for idx, d in enumerate(details_list, start=1):
        if not isinstance(d, dict):
            continue

        title = (d.get("product_title") or "").strip()
        bullets = d.get("about_product") or []
        desc = (d.get("product_description") or "").strip()
        asin = d.get("asin", "N/A")

        lines = [f"【竞品{idx} ASIN: {asin}】"]

        if title:
            lines.append(f"标题: {title}")

        if isinstance(bullets, list) and bullets:
            lines.append("五点描述:")
            for b in bullets[:COMPETITOR_MAX_BULLETS]:
                b = (b or "").strip()
                if b:
                    lines.append(f"- {b}")

        if desc:
            lines.append(f"描述: {desc[:COMPETITOR_DESC_MAX_CHARS]}")

        reviews = d.get("top_reviews") or []
        rev_titles = []
        if isinstance(reviews, list):
            for r in reviews[:COMPETITOR_MAX_REVIEWS]:
                if isinstance(r, dict):
                    rt = (r.get("review_title") or "").strip()
                    if rt:
                        rev_titles.append(rt)
        if rev_titles:
            lines.append("高赞评论关注点: " + " / ".join(rev_titles))

        
        if len(lines) > 1:
            blocks.append("\n".join(lines))

    return "\n\n".join(blocks)


def extract_competitor_brands(details_list: list) -> list:
    """从竞品 data 提取品牌/制造商,用于后续在我们的文案里强删。"""
    brands = set()
    for d in details_list or []:
        if not isinstance(d, dict):
            continue

        byline = (d.get("product_byline") or "").strip()
        if byline:
            cand = byline
            m = re.search(r"visit the\s+(.+?)(?:\s+store)?$", cand, re.IGNORECASE)
            if m:
                cand = m.group(1)
            cand = re.sub(r"^(?:brand|by|marca|marque|marke)\s*[:：]?\s*", "", cand, flags=re.IGNORECASE)
            cand = cand.strip().rstrip(".")
            if cand:
                brands.add(cand)

        info = d.get("product_information")
        if isinstance(info, dict):
            for k in ("Brand", "Brand Name", "Manufacturer", "品牌", "制造商",
                      "Marke", "Marque", "Marca", "Hersteller"):
                v = info.get(k)
                if v and str(v).strip().lower() not in ("", "unknown", "n/a", "na"):
                    brands.add(str(v).strip())

    out = []
    for b in brands:
        b = b.strip()
        if len(b) >= 2 and not b.isdigit():
            out.append(b)
    return out


def _content_tokens(text: str) -> list:
    """去掉字段标记块后,取正文的小写单词序列(支持拉丁带重音字符)。"""
    body = re.sub(r"\[[A-Z_]+_(?:START|END)\]", " ", text or "")
    return re.findall(r"[0-9A-Za-zÀ-ÿ]+", body.lower())


def detect_copy_similarity(generated_copy: str, competitor_reference: str,
                           jaccard_threshold: float = COPY_JACCARD_THRESHOLD,
                           shared_run_words: int = COPY_SHARED_RUN_WORDS) -> tuple:
    """检测生成文案与竞品是否雷同。返回 (是否雷同, 原因, 相似度分值)。"""
    gen_toks = _content_tokens(generated_copy)
    comp_toks = _content_tokens(competitor_reference)
    if not gen_toks or not comp_toks:
        return False, "", 0.0

    gen_set, comp_set = set(gen_toks), set(comp_toks)
    inter = len(gen_set & comp_set)
    union = len(gen_set | comp_set) or 1
    jaccard = inter / union

    
    comp_seq = " " + " ".join(comp_toks) + " "
    n = shared_run_words
    if len(gen_toks) >= n:
        for i in range(len(gen_toks) - n + 1):
            gram = " " + " ".join(gen_toks[i:i + n]) + " "
            if gram in comp_seq:
                return True, f"存在≥{n}词连续雷同片段", max(jaccard, 0.99)

    if jaccard >= jaccard_threshold:
        return True, f"整体词汇重合率过高(Jaccard={jaccard:.2f})", jaccard

    return False, "", jaccard



















from listing.services.trademark_blocklist import SEED as _TRADEMARK_SEED  # noqa: E402

_tm_re_cache = {}


def _tm_phrase_regex(phrase):
    """与门户 trademark_blocklist._phrase_regex 同口径:ASCII 词边界 + 词内空格/连字符可变(能匹配 'Star Wars')。"""
    key = str(phrase or "").strip().lower()
    rx = _tm_re_cache.get(key)
    if rx is not None:
        return rx
    tokens = [re.escape(t) for t in re.split(r"[\s\-]+", key) if t]
    body = r"[\s\-]+".join(tokens)
    rx = re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)
    _tm_re_cache[key] = rx
    return rx


def find_brand_hits(textval, words):
    """See the collaboration README for environment and data scope."""
    if not textval:
        return []
    from listing.services.trademark_blocklist import find_hits as _fh
    return _fh(str(textval), list(words or []))


_TRADEMARK_WORDS_CACHE = None


def load_trademark_blocklist():
    """SEED + listing_trademark_blocklist 动态表(同 mwkj 库),去重后缓存(每次运行只查一次)。
    DB 失败回退纯 SEED(离线也能拦)。"""
    global _TRADEMARK_WORDS_CACHE
    if _TRADEMARK_WORDS_CACHE is not None:
        return _TRADEMARK_WORDS_CACHE
    words = list(_TRADEMARK_SEED)
    try:
        import pymysql
        conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT word FROM listing_trademark_blocklist")
                for row in cur.fetchall():
                    if row and row[0]:
                        words.append(str(row[0]))
        finally:
            conn.close()
    except Exception as e:
        print(f"  > ⚠️ 商标黑名单动态表读取失败,仅用内嵌 SEED:{e}")
    seen, out = set(), []
    for w in words:
        k = str(w or "").strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(str(w).strip())
    _TRADEMARK_WORDS_CACHE = out
    print(f"  > 🛡️ 商标黑名单已加载:{len(out)} 词(SEED {len(_TRADEMARK_SEED)} + 动态表)")
    return out



RISK_CLAIM_WORDS = [
    "waterproof", "water-proof", "fireproof", "flameproof", "fire-resistant",
    "bulletproof", "shatterproof", "unbreakable", "indestructible",
    "antibacterial", "anti-bacterial", "antimicrobial", "anti-microbial", "sterilize", "sterilizing",
    "kills germs", "kills bacteria", "kills viruses", "antiviral", "disinfect", "disinfecting",
    "medical grade", "medical-grade", "FDA approved", "FDA-approved", "CE certified", "UL certified",
    "hypoallergenic", "non-toxic", "nontoxic", "food grade", "food-grade",
    "mosquito proof", "mosquito-proof", "anti-mosquito", "mosquito repellent", "insect repellent",
    "bug proof", "bug-proof", "pest control", "cures", "heals", "prevents disease", "chemical-free",
]
_risk_re_cache = {}


def _risk_regex(phrase):
    key = str(phrase or "").strip().lower()
    rx = _risk_re_cache.get(key)
    if rx is not None:
        return rx
    tokens = [re.escape(t) for t in re.split(r"[\s\-]+", key) if t]
    body = r"[\s\-]+".join(tokens)
    rx = re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)
    _risk_re_cache[key] = rx
    return rx


def detect_risk_claims(textval):
    """扫成品里的高风险强宣称词,返回命中列表(去重)。只告警不删。"""
    body = re.sub(r"\[[A-Z_]+_(?:START|END)\]", " ", textval or "")
    hits, seen = [], set()
    for w in RISK_CLAIM_WORDS:
        if w.lower() in seen:
            continue
        if _risk_regex(w).search(body):
            seen.add(w.lower())
            hits.append(w)
    return hits



_KW_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "with", "of", "to", "in", "on", "by", "your", "our",
    "is", "are", "this", "that", "pcs", "pc", "set", "sets", "pack", "packs", "kit", "kits",
    "multi", "size", "sizes", "new", "premium", "best",
}


_ST_EXTRA_STOPWORDS = {
    "en": {"you", "it", "its", "from", "at", "as", "be", "can", "will", "more", "than", "when",
           "use", "using", "used", "each", "also", "while", "into", "any", "all", "not", "but",
           "they", "them", "their", "have", "has", "make", "makes", "made", "keep", "keeps",
           "which", "who", "what", "how", "one", "two", "over", "out", "up", "down", "just"},
    "de": {"der", "die", "das", "und", "oder", "für", "mit", "von", "zu", "im", "in", "auf",
           "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "ist", "sind", "sich",
           "auch", "nicht", "bei", "aus", "als", "wie", "sie", "ihr", "ihre", "kann", "wird",
           "werden", "durch", "oder", "sowie", "dass", "man"},
    "fr": {"le", "la", "les", "un", "une", "des", "du", "de", "et", "ou", "pour", "avec", "dans",
           "sur", "au", "aux", "est", "sont", "ce", "cette", "ces", "vos", "votre", "plus", "que",
           "qui", "par", "pas", "son", "sa", "ses", "vous", "nous", "tout", "tous", "sans", "aussi"},
    "es": {"el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "y", "o", "para",
           "con", "en", "por", "es", "son", "su", "sus", "que", "más", "como", "una", "lo", "al",
           "se", "no", "muy", "también", "todo", "toda"},
    "it": {"il", "lo", "la", "i", "gli", "le", "un", "una", "uno", "di", "del", "della", "dei",
           "delle", "e", "o", "per", "con", "in", "su", "da", "sono", "che", "più", "come", "non",
           "si", "al", "alla", "anche", "tutto", "tutti"},
}


def clean_keyword_pool(raw_keywords, brand_words):
    """喂 AI 前清洗关键词库(方法论:原始词表不能直接写文案):
      1) 用商标黑名单剔除品牌词(治「Search Terms 里混进 Lego/Dyson/Nike 竞品牌」);
      2) 去重 + 规整空格。
    跨品类/弱相关词无法确定性判定,交给 AI 结合品名+竞品参考;强宣称词不在此剥离,见 A4 输出端审计。
    返回 (cleaned_text, report)。"""
    raw = (raw_keywords or "").strip()
    if not raw:
        return "", {"removed_brands": [], "replaced_brands": [], "kept_words": 0}
    
    
    from listing.services.trademark_blocklist import substitute as _sub
    text_val, changes = _sub(raw, list(brand_words or []))
    replaced = [c for c in changes if c["replacement"]]
    removed_brands = [c["word"] for c in changes if not c["replacement"]]
    seen, out = set(), []
    for w in text_val.split():
        lw = w.lower()
        if lw in seen:
            continue
        seen.add(lw)
        out.append(w)
    return " ".join(out), {"removed_brands": removed_brands, "replaced_brands": replaced,
                           "kept_words": len(out)}


def title_covers_keywords(copy_text, cleaned_keywords):
    """A5 best-effort:Title 是否覆盖了关键词库核心词(至少 1 个非停用词 token)。
    关键词库为空 / 标题解析不到 → 视为通过(不误判、不干预)。"""
    core = [w.lower() for w in (cleaned_keywords or "").split()
            if w.lower() not in _KW_STOPWORDS and len(w) >= 3]
    if not core:
        return True
    title = _extract_copy_block(copy_text, "[TITLE_START]", "[TITLE_END]").lower()
    if not title:
        return True
    for t in core[:6]:  
        if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", title):
            return True
    return False


def scrub_competitor_traces(text: str, asins=None, brands=None, blocklist_words=None) -> str:
    """确定性兜底:从最终文案中强删竞品 ASIN、竞品品牌、以及第三方商标黑名单命中的品牌词(A3 双闸)。"""
    if not text:
        return text

    out = text

    
    for a in (asins or []):
        if a:
            out = re.sub(re.escape(a), "", out, flags=re.IGNORECASE)
    
    out = re.sub(r"\bB0[A-Z0-9]{8}\b", "", out, flags=re.IGNORECASE)

    
    for b in (brands or []):
        b = (b or "").strip()
        if len(b) < 2:
            continue
        out = re.sub(rf"\b{re.escape(b)}\b", "", out, flags=re.IGNORECASE)

    
    
    
    
    if blocklist_words:
        from listing.services.trademark_blocklist import substitute as _sub
        out, _ = _sub(out, list(blocklist_words), for_prose=True)

    
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"[ \t]+([,.;:!?])", r"\1", out)
    out = re.sub(r"\(\s+", "(", out)
    out = re.sub(r"\s+\)", ")", out)
    out = re.sub(r"\(\s*\)", "", out)  
    return out


def _banned_words_clause(engine=None) -> str:
    """给生成 prompt 的违禁词条款 = 静态硬禁词 + **台账里真实被拦过的词**。

    静态表是「我们以为它会写什么」,台账是「它实际写了什么」—— 后者才是反馈闭环。
    engine 传不进来(定时任务里不一定有)也不影响,静态部分照样生效。
    """
    from listing.services import copy_audit as _ca
    words = _ca.prompt_banned_words()
    seen: list = []
    if engine is not None:
        try:
            from listing.services.bulk_build import learning as _L
            seen = [w for w, _n in _L.banned_words_seen(engine, top=25)]
        except Exception:                                         # noqa: BLE001
            seen = []
    extra = [w for w in seen if w.lower() not in {x.lower() for x in words}]
    line = (f"【违禁词·硬要求】以下词/短语**绝对不许**出现在标题、Item Highlights、五点、描述里"
            f"(Amazon 会以合规问题拒收或下架):{', '.join(words)}。\n")
    if extra:
        line += (f"  ★ 这些是我们**实际被拦过**的词,尤其注意:{', '.join(extra)}。\n")
    line += ("  遇到想表达「效果好/最佳/保证/包治」的地方,一律改成**可验证的客观描述**"
             "(写尺寸、材质、用法、适用场景),而不是换一个近义的夸词。\n")
    return line


def build_generation_prompt(product_name: str, language_meta: dict,
                            keyword_pool=None, competitor_reference: str = "",
                            force_rewrite: bool = False,
                            need_search_terms: bool = False) -> str:
    lang_native = language_meta["lang_name_native"]
    site_native = language_meta["site_name_native"]
    lang_zh = language_meta["lang_name_zh"]

    rewrite_note = ""
    if force_rewrite:
        rewrite_note = (
            "\n⚠️ 上一版文案与竞品内容高度雷同,本次必须彻底重写:\n"
            "- 不得复用竞品的句式、措辞、卖点排列顺序;\n"
            "- 用完全不同的表达方式和结构重新组织内容;\n"
            "- 绝对不得出现任何竞品品牌名、商标、型号、ASIN 编号。\n"
        )

    competitor_block = ""
    if competitor_reference:
        competitor_block = (
            f"\n以下是同类竞品在亚马逊上的真实 Listing 信息(仅供参考,严禁逐字照抄、严禁使用竞品品牌名/商标):\n"
            f"{competitor_reference}\n"
            f"参考用途:\n"
            f"1. 学习竞品如何描述卖点、使用场景、规格、适用人群,提炼出本产品应覆盖的卖点与关键词方向。\n"
            f"2. 重点从竞品的高赞评论中提炼【高频问题 / 高频使用场景 / 高频用户表达】,把这些真实用户语言自然埋进五点和描述里(AI 最重视真实用户语言)。\n"
            f"3. 找出竞品文案未覆盖或表达不足的买家关注点,在我们文案里补强并做差异化。\n"
            f"4. 必须输出全新原创文案,不得抄袭竞品句子;严禁出现任何竞品品牌名、商标、型号、ASIN 编号(如 B0 开头的 10 位编码)。\n"
            f"5. 注意:竞品标题可能是旧规(A9)的长堆词标题(>75 字符),不要模仿其长度与堆词,本产品标题必须 ≤ {TITLE_MAX_CHARS} 字符且用自然语言;\n"
            f"   竞品塞在长标题里的材质/场景词,在我们这里要拆出来放进 Item Highlights(≤{ITEM_HIGHLIGHTS_MAX_CHARS} 字符)。\n"
        )

    keyword_block = ""
    kw_text = ""
    if keyword_pool:
        if isinstance(keyword_pool, (list, tuple)):
            kw_text = " ".join(str(k) for k in keyword_pool).strip()
        else:
            kw_text = str(keyword_pool).strip()

    if kw_text:
        keyword_block = (
            f"\n以下是本产品的目标关键词(Search Terms),请务必【围绕这些关键词】来生成文案:\n"
            f"{kw_text}\n"
            f"使用要求:\n"
            f"1. 标题、Item Highlights 与五点描述要自然融入这些关键词及其语义(符合 COSMO 场景语义),不要生硬堆砌、不要逐字罗列。\n"
            f"2. 覆盖这些关键词代表的使用场景、人群、卖点,可适当补充同义词与长尾扩展,保持 {lang_native}。\n"
            f"3. 与本产品明显无关的词可忽略,不要硬塞。\n"
            f"4. 标题空间有限(≤{TITLE_MAX_CHARS}字符),只放最核心的 1-2 个关键词,采用「品名 + 核心差异点 + 使用场景/目标人群」结构;\n"
            f"   其余关键词与场景词优先放进 Item Highlights(≤{ITEM_HIGHLIGHTS_MAX_CHARS}字符,可搜索),再溢出到五点和描述。\n"
        )
    elif need_search_terms:
        
        keyword_block = (
            f"\n【本次额外任务:自行推导关键词与后台搜索词】\n"
            f"本产品在系统里【没有现成的目标关键词(Search Terms)】,请你自己完成关键词工作:\n"
            f"1. 先根据品名、产品图片、竞品标题/五点/描述/高赞评论,推导出 {site_native} 真实买家会用的搜索词(用买家语言,不是卖家话术);\n"
            f"2. 把其中最核心的 1-2 个词自然写进标题(≤{TITLE_MAX_CHARS} 字符),其余写进 Item Highlights、五点与描述;\n"
            f"3. Item Highlights(亮点)必须由你自行提炼,不能留空,≤{ITEM_HIGHLIGHTS_MAX_CHARS} 字符,写成一句可读的自然语言;\n"
            f"4. 最后单独输出 [SEARCH_TERMS_START]/[SEARCH_TERMS_END] 块,放【不与标题重复】的补位词:\n"
            f"   全部小写、空格分隔、无逗号、≤{SEARCH_TERMS_MAX_CHARS} 字符(含空格),不含任何品牌名/商标/ASIN/主观宣传词;\n"
            f"5. 后台搜索词优先覆盖:同义词与别称、使用场景、目标人群、材质规格、搭配用途、长尾组合,语言保持 {lang_native}。\n"
        )

    parts = [
        f"我的产品是:{product_name}。\n",
        rewrite_note,
        f"请严格按照 system_instruction 中的要求生成该产品的亚马逊Listing文案。\n",
        f"输出语言必须为:{lang_native}({lang_zh})。\n",
        f"目标站点为:{site_native}。\n",
        f"请不要输出与目标语言无关的其他语种内容。\n",
        f"【重要】整篇文案(标题、Item Highlights、五点、描述)都不要添加任何品牌名,不要凭空编造品牌,标题开头不要放品牌。\n",
        f"【重要】现在是 AI/Alexa 时代,不要堆词,要用自然语言把产品讲清楚(是什么、适合谁、解决什么问题)。\n",
        competitor_block,
        keyword_block,
        f"必须严格控制字符数:\n",
        f"标题 ≤ {TITLE_MAX_CHARS} 字符(含空格),采用「品名 + 核心差异点 + 使用场景/目标人群」结构,一次性写到位,不要超长。\n",
        f"Item Highlights ≤ {ITEM_HIGHLIGHTS_MAX_CHARS} 字符(含空格,可搜索,一句自然语言:材质/场景/核心利益点,负责吸引点击,必填不可省略)。\n",
        f"五点描述必须为 5 条,每条 {BULLET_MIN_CHARS}–{BULLET_MAX_CHARS} 字符(亚马逊官方 GX5L8BF8GLMML6CX 的硬性区间),"
        f"结构必须是「小标题 + 冒号 + 描述」,每条对应一个使用场景/痛点,内容覆盖「这是什么—解决什么问题—有什么功能—适合谁/哪里用—为什么更好」。\n",
        "五点和描述必须表达完整句意并以句末标点收尾；超长时重写为较短的完整句子，不能截掉单词、句尾或仅补句号。\n",
        f"标题禁止出现这些字符:{''.join(TITLE_BANNED_CHARS)};同一个词在标题里最多出现 {TITLE_MAX_WORD_REPEAT} 次。\n",
        
        
        
        _banned_words_clause(),
        
        
        
        
        
        f"标题、Item Highlights、五点里禁止任何 HTML 标签与 JS(官方 G200390640)。\n",
        f"描述 ≤ {DESCRIPTION_MAX_CHARS} 字符(★ <br> 标签本身也计入字符数),做好:场景分段 / "
        f"使用过程描述 / 竞品对比差异化 / 补充标题和五点未写完的信息。\n",
        f"【描述排版·硬要求】描述**必须**用 <br> 分段:段内换行写 <br>,段间空行写 <br><br>。\n"
        f"  禁止 <p>/<div>/<ul>/<li>/markdown/*/- 列表符 —— 实测 <p> 在详情页根本不换行,\n"
        f"  <b>/<strong> 会被 Amazon 剥掉,纯换行符不保留。只有 <br> 有效。\n"
        f"  描述里禁止出现「Product Description」「Product Feature」这类模板抬头行,禁止 emoji。\n",
        f"必须使用以下固定标记输出:\n",
        f"[TITLE_START]/[TITLE_END]\n",
        f"[HIGHLIGHTS_START]/[HIGHLIGHTS_END]\n",
        f"[BULLETS_START]/[BULLETS_END]\n",
        f"[DESCRIPTION_START]/[DESCRIPTION_END]\n",
    ]

    if need_search_terms:
        parts.append(
            f"[SEARCH_TERMS_START]/[SEARCH_TERMS_END]"
            f"(本次【必须】输出,≤{SEARCH_TERMS_MAX_CHARS} 字符,全部小写、空格分隔、无逗号)\n"
        )
    else:
        parts.append(
            "本次【无需】生成后台搜索词,请不要输出 [SEARCH_TERMS_START]/[SEARCH_TERMS_END] 块。\n"
        )

    parts.append(
        "如果 system_instruction 中有更具体的格式、结构、合规要求,请优先遵守;但字符数限制不能突破。"
    )

    return "".join(parts)


def build_compliance_prompt(original_copy: str, language_meta: dict,
                            need_search_terms: bool = False) -> str:
    lang_native = language_meta["lang_name_native"]
    site_native = language_meta["site_name_native"]

    st_rule = (
        f"原文包含 [SEARCH_TERMS_START]/[SEARCH_TERMS_END] 后台搜索词块,"
        f"必须原样保留该块,内容仍需全部小写、空格分隔、≤{SEARCH_TERMS_MAX_CHARS} 字符,"
        f"且不得出现任何品牌名、商标、ASIN。\n"
        if need_search_terms else
        f"Search Terms 关键词 ≤ {SEARCH_TERMS_MAX_CHARS} 字符。\n"
    )

    return (
        f"这是我的亚马逊 {site_native} 产品文案,请严格检查是否存在侵权风险、合规风险、违禁词风险。\n"
        f"如果检测到任何风险,请帮我修改并生成【安全合规版】完整文案。\n"
        f"输出语言必须保持为:{lang_native}。\n"
        f"只返回修改后的最终文案本身,不要输出任何分析、备注、解释、标题说明。\n"
        f"必须严格控制字符数:\n"
        f"标题 ≤ {TITLE_MAX_CHARS} 字符(含空格,亚马逊新规硬性要求)。\n"
        f"Item Highlights ≤ {ITEM_HIGHLIGHTS_MAX_CHARS} 字符(含空格),该块必须保留不能删。\n"
        f"五点描述必须为 5 条,每条 ≤ {BULLET_MAX_CHARS} 字符。\n"
        f"描述 ≤ {DESCRIPTION_MAX_CHARS} 字符。\n"
        "五点和描述必须是完整句子；缩短时重新组织句子，不要截词、留下半句或仅补句号。\n"
        f"{st_rule}"
        f"如果原文中包含 [TITLE_START]/[TITLE_END]、[HIGHLIGHTS_START]/[HIGHLIGHTS_END]、"
        f"[BULLETS_START]/[BULLETS_END]、[DESCRIPTION_START]/[DESCRIPTION_END]、"
        f"[SEARCH_TERMS_START]/[SEARCH_TERMS_END] 标记块,"
        f"必须原样保留这些标记,不要删除、不要翻译标记本身、不要重命名。\n"
        f"如果无任何风险,直接返回原文即可,但仍必须满足字符数限制。\n\n"
        f"{original_copy}"
    )


def build_compliance_system_instruction(language_meta: dict) -> str:
    lang_native = language_meta["lang_name_native"]
    site_native = language_meta["site_name_native"]
    return (
        f"你是 {site_native} 资深合规审核专家。"
        f"你只输出合规后的 {lang_native} Listing文案本身,"
        f"不添加任何中文分析、备注、说明、前缀、后缀。"
        f"必须保留所有字段标记块(包括 Item Highlights 与 Search Terms 块,如果原文有)。"
        f"标题必须≤{TITLE_MAX_CHARS}字符,"
        f"Item Highlights必须≤{ITEM_HIGHLIGHTS_MAX_CHARS}字符,"
        f"每条五点必须≤{BULLET_MAX_CHARS}字符,"
        f"描述必须≤{DESCRIPTION_MAX_CHARS}字符,"
        f"Search Terms必须≤{SEARCH_TERMS_MAX_CHARS}字符。"
    )


def get_default_system_instruction(language_meta: dict) -> str:
    site_native = language_meta["site_name_native"]
    lang_native = language_meta["lang_name_native"]
    return f"你是{site_native}高级运营专家,请撰写专业的{lang_native}Listing文案。"





SEARCH_TERMS_PATTERN = re.compile(
    r"\[SEARCH_TERMS_START\](.*?)\[SEARCH_TERMS_END\]",
    re.DOTALL | re.IGNORECASE
)
























def _db_text(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in {"none", "nan", "null", "nat", "n/a", "na"}:
        return None
    return s


def _extract_copy_block(text, start_tag, end_tag):
    if not text:
        return ""
    pattern = re.compile(
        rf"{re.escape(start_tag)}(.*?){re.escape(end_tag)}",
        re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def _replace_copy_block(text, start_tag, end_tag, new_content):
    """把已存在的标记块内容替换掉;块不存在时返回 None。"""
    if not text:
        return None
    pattern = re.compile(
        rf"({re.escape(start_tag)})(.*?)({re.escape(end_tag)})",
        re.DOTALL | re.IGNORECASE,
    )
    if not pattern.search(text):
        return None

    def _repl(m):
        return f"{m.group(1)}\n{new_content}\n{m.group(3)}"

    return pattern.sub(_repl, text, count=1)


def _insert_copy_block(text, start_tag, end_tag, content, after_tag=None):
    """在 after_tag 之后插入一个新的标记块;找不到锚点则追加到末尾。"""
    block = f"\n\n{start_tag}\n{content}\n{end_tag}"
    if after_tag:
        idx = (text or "").upper().find(after_tag.upper())
        if idx >= 0:
            pos = idx + len(after_tag)
            return (text[:pos] + block + text[pos:]).strip()
    return ((text or "").rstrip() + block).strip()




_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)
_MD_BOLD2_RE = re.compile(r"__(.+?)__", re.S)
_MD_HEADER_RE = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*")


def _strip_markdown(s):
    if not s:
        return ""
    s = _MD_BOLD_RE.sub(r"\1", s)
    s = _MD_BOLD2_RE.sub(r"\1", s)
    s = s.replace("**", "")
    s = _MD_HEADER_RE.sub("", s)
    return s.strip()


def parse_ai_listing_copy(final_copy: str, fallback_search_terms: str = "") -> dict:
    """从 AI 生成的文案中解析出标题/Item Highlights/五点/描述/后台搜索词等结构化字段(已剥 markdown)。"""
    title = _strip_markdown(_extract_copy_block(final_copy, "[TITLE_START]", "[TITLE_END]"))
    item_highlights = _strip_markdown(_extract_copy_block(final_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]"))
    bullets_raw = _extract_copy_block(final_copy, "[BULLETS_START]", "[BULLETS_END]")
    description = _strip_markdown(_extract_copy_block(final_copy, "[DESCRIPTION_START]", "[DESCRIPTION_END]"))
    st_block = _extract_copy_block(final_copy, "[SEARCH_TERMS_START]", "[SEARCH_TERMS_END]")

    bullet_lines = []
    for line in bullets_raw.splitlines():
        line = _strip_markdown(re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip())
        if line:
            bullet_lines.append(line)

    return {
        "title": title,
        "item_highlights": item_highlights,
        "bullets": "\n".join(bullet_lines),
        "description": description,
        
        "search_terms": _db_text(st_block) or _db_text(fallback_search_terms),
        "full_copy": final_copy,
    }


def sync_ai_listing_copy_to_db(
    product_data: dict,
    final_copy: str,
    language_meta: dict,
    competitor_asins=None,
    competitor_brands=None,
    target_keywords: str = "",
    search_terms_generated: bool = False,
    only_if_missing: bool = False,
    sync_legacy: bool = False,
    source: str = "xbot_ai_copy_generation",
    actor: str = "",
):
    """事务保存成品文案；可同步旧队列，并在保存前保护已有文案。"""
    import pymysql

    sku = _db_text(product_data.get("sku"))
    record_id = _db_text(product_data.get("record_id")) or sku
    if not sku:
        raise ValueError("落库缺少必要字段:SKU 为空")

    competitor_asins = competitor_asins or []
    competitor_brands = competitor_brands or []
    parsed = parse_ai_listing_copy(final_copy, fallback_search_terms=target_keywords)
    competitor_asin_str = ",".join(competitor_asins)[:160]

    raw_json = {
        "source": source,
        "record_id": record_id,
        "sku": sku,
        "product_data": product_data,
        "language_meta": language_meta,
        "competitor_asins": competitor_asins,
        "competitor_brands": competitor_brands,
        "target_keywords": target_keywords,
        "search_terms_generated_by_ai": bool(search_terms_generated),
        "parsed": parsed,
    }
    raw_json_str = json.dumps(raw_json, ensure_ascii=False, default=str)

    conn = get_db_engine().raw_connection()
    try:
        with conn.cursor() as cursor:
            if only_if_missing:
                
                cursor.execute(
                    "SELECT final_title FROM listing_product_master WHERE sku = %s FOR UPDATE",
                    (sku,),
                )
                master = cursor.fetchone()
                cursor.execute(
                    "SELECT id FROM listing_copy_versions WHERE sku = %s "
                    "AND is_current = 1 AND TRIM(COALESCE(title, '')) <> '' LIMIT 1",
                    (sku,),
                )
                if (master and str(master[0] or "").strip()) or cursor.fetchone():
                    conn.rollback()
                    return False
            
            cursor.execute(
                """
                UPDATE listing_copy_versions
                SET is_current = 0
                WHERE sku = %s
                """,
                (sku,),
            )

            
            cursor.execute(
                """
                INSERT INTO listing_copy_versions (
                    sku, version_no, source_type, source_record_id, is_current,
                    copy_status, title, item_highlights, bullets, description, keywords,
                    google_copy, safe_copy, competitor_asin, raw_json,
                    created_by, source_updated_at
                )
                VALUES (
                    %(sku)s,
                    COALESCE(
                        (
                            SELECT max_version + 1
                            FROM (
                                SELECT COALESCE(MAX(version_no), 0) AS max_version
                                FROM listing_copy_versions
                                WHERE sku = %(sku)s
                            ) AS version_pick
                        ),
                        1
                    ),
                    'ai', %(source_record_id)s, 1,
                    '已生成', %(title)s, %(item_highlights)s, %(bullets)s, %(description)s, %(keywords)s,
                    %(google_copy)s, %(safe_copy)s, %(competitor_asin)s, CAST(%(raw_json)s AS JSON),
                    %(created_by)s, NOW()
                )
                ON DUPLICATE KEY UPDATE
                    is_current = 1,
                    copy_status = VALUES(copy_status),
                    title = VALUES(title),
                    item_highlights = VALUES(item_highlights),
                    bullets = VALUES(bullets),
                    description = VALUES(description),
                    keywords = VALUES(keywords),
                    google_copy = VALUES(google_copy),
                    safe_copy = VALUES(safe_copy),
                    competitor_asin = VALUES(competitor_asin),
                    raw_json = VALUES(raw_json),
                    created_by = VALUES(created_by),
                    source_updated_at = NOW()
                """,
                {
                    "sku": sku,
                    "source_record_id": record_id,
                    "title": parsed["title"],
                    "item_highlights": parsed["item_highlights"],
                    "bullets": parsed["bullets"],
                    "description": parsed["description"],
                    "keywords": parsed["search_terms"],
                    "google_copy": final_copy,
                    "safe_copy": final_copy,
                    "competitor_asin": competitor_asin_str,
                    "raw_json": raw_json_str,
                    "created_by": actor or _db_text(product_data.get("developer")),
                },
            )

            
            cursor.execute(
                """
                INSERT INTO listing_product_master (
                    sku, product_name, developer, listing_status,
                    final_title, final_item_highlights, final_bullets, final_description, search_terms,
                    competitor_asin, fs_record_id, source_json, source_synced_at
                )
                VALUES (
                    %(sku)s, %(product_name)s, %(developer)s, 'copy_ready',
                    %(title)s, %(item_highlights)s, %(bullets)s, %(description)s, %(keywords)s,
                    %(competitor_asin)s, %(record_id)s, CAST(%(source_json)s AS JSON), NOW()
                )
                ON DUPLICATE KEY UPDATE
                    product_name = COALESCE(VALUES(product_name), product_name),
                    developer = CASE WHEN JSON_EXTRACT(source_json, '$.artwork_deadline_transfer') IS NOT NULL
                                     THEN developer ELSE COALESCE(VALUES(developer), developer) END,
                    listing_status = 'copy_ready',
                    final_title = VALUES(final_title),
                    final_item_highlights = VALUES(final_item_highlights),
                    final_bullets = VALUES(final_bullets),
                    final_description = VALUES(final_description),
                    search_terms = VALUES(search_terms),
                    competitor_asin = VALUES(competitor_asin),
                    fs_record_id = COALESCE(fs_record_id, VALUES(fs_record_id)),
                    source_json = JSON_MERGE_PATCH(COALESCE(source_json, JSON_OBJECT()), VALUES(source_json)),
                    source_synced_at = NOW()
                """,
                {
                    "sku": sku,
                    "product_name": _db_text(product_data.get("product_name")),
                    "developer": _db_text(product_data.get("developer")),
                    "title": parsed["title"],
                    "item_highlights": parsed["item_highlights"],
                    "bullets": parsed["bullets"],
                    "description": parsed["description"],
                    "keywords": parsed["search_terms"],
                    "competitor_asin": competitor_asin_str,
                    "record_id": None if product_data.get("_queue_source") == "master" else record_id,
                    "source_json": raw_json_str,
                },
            )

            
            cursor.execute(
                """
                INSERT INTO listing_product_events (
                    sku, event_type, source_key, actor,
                    event_title, event_detail, occurred_at
                )
                VALUES (
                    %(sku)s, 'AI_GENERATE', %(source_key)s, %(actor)s,
                    %(event_title)s, CAST(%(event_detail)s AS JSON), NOW()
                )
                ON DUPLICATE KEY UPDATE
                    actor = VALUES(actor),
                    event_title = VALUES(event_title),
                    event_detail = VALUES(event_detail),
                    occurred_at = NOW()
                """,
                {
                    "sku": sku,
                    "source_key": f"ai_copy:{record_id}",
                    "actor": actor or _db_text(product_data.get("developer")) or "xbot",
                    "event_title": (
                        "AI Listing 文案生成完成(含 AI 自动生成的后台搜索词)"
                        if search_terms_generated else
                        "AI Listing 文案生成并回填完成"
                    ),
                    "event_detail": raw_json_str,
                },
            )

        if sync_legacy and not mark_copy_done_in_db(
            sku, final_copy,
            search_terms=parsed["search_terms"] if search_terms_generated else None,
            item_highlights=parsed["item_highlights"], conn=conn,
        ):
            raise RuntimeError(f"SKU={sku}: fs_data writeback did not match a row")
        conn.commit()
        print(f"✅ SKU:{sku} AI 文案已成功落库到 listing_copy_versions/listing_product_master/listing_product_events")
        return True

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def limit_text_chars(text: str, max_chars: int) -> str:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip()


def limit_title_chars(text: str, max_chars: int) -> str:
    """标题/Item Highlights 专用截断:超限时在最后一个完整单词处截断,避免断在半个单词上。"""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    
    last_space = truncated.rfind(" ")
    if last_space >= int(max_chars * 0.6):
        truncated = truncated[:last_space]
    return truncated.rstrip(" ,;:-–—.")


def enforce_listing_char_limits(full_copy: str) -> str:
    """Limit compact headings; retain full bullets/description for operator editing.

    Creation validates copy before submission. Never manufacture sentence endings
    or discard wording to make generated prose fit the length budget.
    """
    if not full_copy:
        return full_copy

    def limit_tag_block(text, start_tag, end_tag, max_chars, label, limiter=limit_text_chars):
        pattern = re.compile(
            rf"({re.escape(start_tag)})(.*?)({re.escape(end_tag)})",
            re.DOTALL | re.IGNORECASE
        )

        def repl(match):
            content = match.group(2).strip()
            limited = limiter(content, max_chars)
            if len(content) > max_chars:
                print(f"  > 🔧 {label} 超限截断: {len(content)} → {len(limited)} 字符")
            return f"{match.group(1)}\n{limited}\n{match.group(3)}"

        return pattern.sub(repl, text)

    full_copy = limit_tag_block(
        full_copy,
        "[TITLE_START]",
        "[TITLE_END]",
        TITLE_MAX_CHARS,
        "标题",
        limiter=limit_title_chars
    )

    
    full_copy = limit_tag_block(
        full_copy,
        "[HIGHLIGHTS_START]",
        "[HIGHLIGHTS_END]",
        ITEM_HIGHLIGHTS_MAX_CHARS,
        "Item Highlights",
        limiter=limit_title_chars
    )

    
    return full_copy


def clean_search_terms(raw_terms: str, max_chars: int = SEARCH_TERMS_MAX_CHARS,
                       blocklist_words=None) -> str:
    """后台搜索词清洗:剔品牌/商标 → 去 ASIN → 去标点 → 小写 → 去重 → 按 max_chars 截断。"""
    if not raw_terms:
        return ""

    cleaned = str(raw_terms)

    
    
    
    
    
    if blocklist_words:
        from listing.services.trademark_blocklist import substitute as _sub
        cleaned, _tm_changes = _sub(cleaned, list(blocklist_words))
        for _c in _tm_changes:
            
            
            
            print(f"  > [商标] 搜索词 {_c['word']} -> "
                  f"{_c['replacement'] or '(删除,无通用替代词)'}")

    
    cleaned = re.sub(r"\bB0[A-Z0-9]{8}\b", " ", cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"[^\w\s\-]", " ", cleaned, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()

    seen = set()
    deduped_words = []
    for w in cleaned.split(" "):
        w = w.strip("-")
        if not w:
            continue
        if w in seen:
            continue
        seen.add(w)
        deduped_words.append(w)

    result_words = []
    current_len = 0
    for w in deduped_words:
        add_len = len(w) if not result_words else len(w) + 1
        if current_len + add_len > max_chars:
            break
        result_words.append(w)
        current_len += add_len

    return " ".join(result_words)


def extract_and_normalize_search_terms(full_copy: str, blocklist_words=None) -> tuple:
    """取出 [SEARCH_TERMS] 块 → 清洗 → 写回文案。返回 (新文案, 清洗后的后台词)。"""
    if not full_copy:
        return full_copy, ""

    match = SEARCH_TERMS_PATTERN.search(full_copy)
    if not match:
        print("  > ⚠️ 文案中未检测到 [SEARCH_TERMS_START]/[SEARCH_TERMS_END] 标记块")
        return full_copy, ""

    raw_block = match.group(1).strip()
    cleaned_terms = clean_search_terms(
        raw_block, max_chars=SEARCH_TERMS_MAX_CHARS, blocklist_words=blocklist_words
    )

    print(f"  > 🔧 Search Terms 清洗: 原始 {len(raw_block)} 字符 → 清洗后 {len(cleaned_terms)} 字符")

    def _repl(m):
        return f"[SEARCH_TERMS_START]\n{cleaned_terms}\n[SEARCH_TERMS_END]"

    new_copy = SEARCH_TERMS_PATTERN.sub(_repl, full_copy)

    return new_copy, cleaned_terms


def build_search_terms_from_copy(full_copy: str, blocklist_words=None, language_meta=None,
                                 max_chars: int = SEARCH_TERMS_MAX_CHARS) -> str:
    """兜底:模型没输出后台搜索词块时,从成品文案(标题/亮点/五点/描述)里按词频提炼一版。"""
    lang = (language_meta or {}).get("lang_code", "en")
    stop = set(_KW_STOPWORDS) | _ST_EXTRA_STOPWORDS.get("en", set()) | _ST_EXTRA_STOPWORDS.get(lang, set())

    parts = []
    for s_tag, e_tag in (
        ("[TITLE_START]", "[TITLE_END]"),
        ("[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]"),
        ("[BULLETS_START]", "[BULLETS_END]"),
        ("[DESCRIPTION_START]", "[DESCRIPTION_END]"),
    ):
        blk = _extract_copy_block(full_copy, s_tag, e_tag)
        if blk:
            parts.append(blk)

    text = " ".join(parts)
    if not text.strip():
        return ""

    if blocklist_words:
        for b in find_brand_hits(text, blocklist_words):
            text = _tm_phrase_regex(b).sub(" ", text)

    tokens = re.findall(r"[0-9A-Za-zÀ-ÿ]+", text.lower())
    freq, order = {}, []
    for t in tokens:
        if len(t) < 3 or t.isdigit() or t in stop:
            continue
        if t not in freq:
            freq[t] = 0
            order.append(t)
        freq[t] += 1

    if not order:
        return ""

    idx_map = {w: i for i, w in enumerate(order)}
    ranked = sorted(order, key=lambda w: (-freq[w], idx_map[w]))

    return clean_search_terms(" ".join(ranked), max_chars=max_chars, blocklist_words=blocklist_words)


def ensure_item_highlights(full_copy: str, max_chars: int = ITEM_HIGHLIGHTS_MAX_CHARS) -> tuple:
    """保证成品里一定有 Item Highlights(亮点)块。缺失时用五点1/描述首句压一句补上。
    返回 (新文案, item_highlights 文本)。"""
    highlights = " ".join(_extract_copy_block(full_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]").split())

    if highlights:
        limited = limit_title_chars(highlights, max_chars)
        if limited != highlights:
            replaced = _replace_copy_block(full_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]", limited)
            if replaced:
                full_copy = replaced
        return full_copy, limited

    
    source = ""
    bullets_raw = _extract_copy_block(full_copy, "[BULLETS_START]", "[BULLETS_END]")
    for line in bullets_raw.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip()
        if line:
            source = line
            break

    if not source:
        desc = _extract_copy_block(full_copy, "[DESCRIPTION_START]", "[DESCRIPTION_END]")
        if desc:
            source = re.split(r"(?<=[.!?。!?])\s+", desc.strip())[0]

    if not source:
        source = _extract_copy_block(full_copy, "[TITLE_START]", "[TITLE_END]")

    source = " ".join((source or "").split())
    if not source:
        return full_copy, ""

    highlights = limit_title_chars(source, max_chars)
    replaced = _replace_copy_block(full_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]", highlights)
    if replaced:
        full_copy = replaced
    else:
        full_copy = _insert_copy_block(
            full_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]", highlights, after_tag="[TITLE_END]"
        )
    print(f"  > 🩹 模型未输出 Item Highlights,已自动补齐({len(highlights)} 字符)")
    return full_copy, highlights


def upsert_search_terms_block(full_copy: str, terms: str) -> str:
    """把后台搜索词块写进文案(有则替换,无则追加到描述块之后)。"""
    if not terms:
        return full_copy
    replaced = _replace_copy_block(full_copy, "[SEARCH_TERMS_START]", "[SEARCH_TERMS_END]", terms)
    if replaced:
        return replaced
    return _insert_copy_block(
        full_copy, "[SEARCH_TERMS_START]", "[SEARCH_TERMS_END]", terms, after_tag="[DESCRIPTION_END]"
    )



def get_tenant_access_token():
    url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    payload = {"app_id": APP_ID, "app_secret": APP_SECRET}

    resp = requests.post(url, json=payload, timeout=10)
    data = resp.json()

    if data.get("code") != 0:
        raise RuntimeError(f"获取 token 失败: {data}")

    token = data["tenant_access_token"]
    GLOBAL_TOKEN["token"] = token
    GLOBAL_TOKEN["expire_at"] = time.time() + TOKEN_EXPIRE_TIME - TOKEN_REFRESH_BUFFER
    print(f"✅ 成功获取新Token,剩余有效期: {int(GLOBAL_TOKEN['expire_at'] - time.time())}秒")
    return token


def get_valid_tenant_token():
    current_time = time.time()
    if not GLOBAL_TOKEN["token"] or current_time >= GLOBAL_TOKEN["expire_at"]:
        return get_tenant_access_token()
    return GLOBAL_TOKEN["token"]


def query_records_with_copy(token: str):
    url = f"{FEISHU_BASE_URL}/{APP_TOKEN}/tables/{TABLE_ID}/records/search"

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }

    all_records = []
    page_token = None
    page_num = 0
    PAGE_SIZE = 500

    while True:
        page_num += 1

        params = {"page_size": PAGE_SIZE}
        if page_token:
            params["page_token"] = page_token

        body = {
            "view_id": VIEW_ID,
            "filter": {
                "conjunction": "and",
                "conditions": [
                    {
                        "field_name": "文案状态",
                        "operator": "is",
                        "value": ["未生成"],
                    },
                    {
                        "field_name": "SKU",
                        "operator": "doesNotContain",
                        "value": ["-"],
                    }
                ]
            }
        }

        MAX_RETRY = 3
        data = None
        for retry in range(MAX_RETRY):
            try:
                resp = requests.post(url, params=params, json=body, headers=headers, timeout=15)
                data = resp.json()
                break
            except requests.exceptions.RequestException as e:
                print(f"  > ⚠️ 第 {page_num} 页查询异常(第{retry+1}次):{e}")
                if retry < MAX_RETRY - 1:
                    sleep(2)
                    continue
                raise

        if data.get("code") != 0:
            if data.get("code") == 99991663:
                print(f"  > ⚠️ Token过期,刷新后重试第 {page_num} 页...")
                token = get_tenant_access_token()
                headers["Authorization"] = f"Bearer {token}"
                page_num -= 1
                continue
            raise RuntimeError(f"查询记录失败: {data}")

        payload = data.get("data", {}) or {}
        items = payload.get("items", []) or []
        all_records.extend(items)

        has_more = payload.get("has_more", False)
        page_token = payload.get("page_token")

        print(f"  > 📄 第 {page_num} 页拉到 {len(items)} 条,累计 {len(all_records)} 条,has_more={has_more}")

        if not has_more or not page_token:
            break

    print(f"✅ 分页查询完成,共 {len(all_records)} 条记录")
    return all_records


def sku_has_dash_suffix(fields: dict) -> bool:
    sku_val = fields.get("SKU")
    sku_text = None

    if isinstance(sku_val, list) and sku_val:
        first = sku_val[0]
        if isinstance(first, dict) and "text" in first:
            sku_text = first["text"]
        elif isinstance(first, str):
            sku_text = first
    elif isinstance(sku_val, str):
        sku_text = sku_val

    if not sku_text:
        return False

    if "-" in sku_text:
        tail = sku_text.split("-")[-1]
        if tail.isdigit():
            return True

    return False


def fetch_and_process_records(token, args):
    print("正在查询多维表格:文案状态=未生成 的记录……")

    FALLBACK_DATA = [{
        "record_id": "recTESTID",
        "sku": "DEMO-SKU-8519dd85",
        "product_name": "厨房水龙头过滤器",
        "developer": "演示人员036",
        "amazon_link_1": "https://www.amazon.co.uk/dp/B0DEMO5D84",
        "image_link": "http://googleusercontent.com/image_collection/image_retrieval/some_id_string",
        "search_terms_input": "kitchen faucet filter tap water filter faucet water purifier sink water filter",
        "competitor_links": "https://www.amazon.co.uk/dp/B0DEMO8BC4 https://www.amazon.co.uk/dp/B0DEMOC798",
    }]

    try:
        records = query_records_with_copy(token)
    except Exception as e:
        print(f"❌ 飞书查询失败: {e}. 正在使用模拟数据进行演示。")
        return FALLBACK_DATA

    print(f"原始共查询到 {len(records)} 条记录。")

    filtered_records = []
    for item in records:
        record_id = item.get("record_id")
        fields = item.get("fields", {}) or {}

        if sku_has_dash_suffix(fields):
            print(f"Record {record_id} 被丢弃(SKU 带 -数字 后缀)")
            continue

        def get_field_text(field_name, default="N/A"):
            val = fields.get(field_name)
            
            if isinstance(val, list) and val:
                parts = []
                for seg in val:
                    if isinstance(seg, dict) and "text" in seg:
                        parts.append(seg["text"])
                    elif isinstance(seg, str):
                        parts.append(seg)
                if parts:
                    return "".join(parts)
            return val or default

        def get_link(field_name, default="N/A"):
            val = fields.get(field_name)
            if isinstance(val, list) and val and isinstance(val[0], dict) and "link" in val[0]:
                return val[0]["link"]
            return default

        def get_field_urls(field_name):
            """竞品链接可能是 URL 字段(含 link)或文本,统一拼成一个字符串。"""
            val = fields.get(field_name)
            parts = []
            if isinstance(val, list):
                for v in val:
                    if isinstance(v, dict):
                        if v.get("link"):
                            parts.append(v["link"])
                        elif v.get("text"):
                            parts.append(v["text"])
                    elif isinstance(v, str):
                        parts.append(v)
            elif isinstance(val, str):
                parts.append(val)
            return " ".join(parts)

        developer = fields.get("开发人")
        if isinstance(developer, list) and developer and "name" in developer[0]:
            developer = developer[0]["name"]
        elif isinstance(developer, str):
            developer = developer
        else:
            developer = "N/A"

        
        
        ref_link_1 = get_field_urls("Amazon参考链接1")
        ref_link_2 = get_field_urls("Amazon参考链接2")
        competitor_links = " ".join(x for x in (ref_link_1.strip(), ref_link_2.strip()) if x)

        record_data = {
            "record_id": record_id,
            "sku": get_field_text("SKU"),
            "product_name": get_field_text("品名"),
            "developer": developer,
            "amazon_link_1": get_link("Amazon参考链接1"),
            "image_link": get_field_text("图片链接"),
            "search_terms_input": get_field_text("Search Terms", default=""),  
            "competitor_links": competitor_links,                                   
        }
        filtered_records.append(record_data)

    print(f"\n过滤后剩余 {len(filtered_records)} 条待处理记录。")
    return filtered_records





def _build_image_content_part(image_url):
    """下载产品图 → base64 → OpenAI 兼容的 image_url(data URI)。失败返回 None(降级纯文本)。"""
    if not image_url or image_url == "N/A":
        return None
    try:
        response = requests.get(image_url, timeout=10, stream=True)
        response.raise_for_status()
        mime_type = response.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
        if "image" not in mime_type:
            print(f"  > ⚠️ URL 资源类型不是图片 ({mime_type}),跳过图片处理。")
            return None
        b64 = base64.b64encode(response.content).decode("ascii")
        return {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}}
    except requests.exceptions.RequestException as e:
        print(f"  > ❌ 图片下载失败: {e}. 模型将只依赖文本描述。")
        return None
    except Exception as e:
        print(f"  > ❌ 图片处理错误: {e}")
        return None


def _apinebula_chat(messages, temperature=None, max_tokens=None, label="模型调用",
                    model=None, response_format=None, timeout=None, require_stop=False):
    """调 APINebula(OpenAI 兼容)对话接口:带 reasoning_effort(思考强度)+ 退避重试。
    成功返回模型文本;失败返回 None。渠道不支持 reasoning_effort 时自动去参重试一次。
    model 可覆盖通道默认 MODEL_NAME；文案生成/合规显式传 COPY_MODEL_NAME。
    require_stop=True 时仅接受 finish_reason=stop，供不得使用截断结果的业务检查调用。"""
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {APINEBULA_API_KEY}",
    }
    payload = {
        "model": model or MODEL_NAME,
        "messages": messages,
        "max_tokens": max_tokens if max_tokens is not None else MAX_OUTPUT_TOKENS,
    }
    if REASONING_EFFORT:
        payload["reasoning_effort"] = REASONING_EFFORT   
    if temperature is not None:
        payload["temperature"] = temperature
    if response_format is not None:
        payload["response_format"] = response_format

    MAX_RETRIES = 3
    dropped_reasoning = False
    dropped_response_format = False
    
    
    _urls = _apinebula_chat_urls()
    _url_idx = 0
    
    for attempt in range(MAX_RETRIES + len(_urls) - 1):
        try:
            resp = requests.post(_urls[_url_idx], headers=headers, json=payload,
                                 timeout=timeout if timeout is not None else APINEBULA_TIMEOUT)
            code = resp.status_code

            if code == 200:
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    print(f"  > ❌ {label}:返回无 choices:{str(data)[:300]}")
                    return None
                choice = choices[0]
                if require_stop and str(choice.get("finish_reason") or "").strip().lower() != "stop":
                    reason = str(choice.get("finish_reason") or "missing")[:80]
                    print(f"  > ❌ {label}:非正常结束 finish_reason={reason}")
                    return None
                content = ((choice.get("message") or {}).get("content") or "").strip()
                if not content:
                    print(f"  > ❌ {label}:返回内容为空:{str(data)[:300]}")
                    return None
                return content

            
            if code == 400 and "reasoning_effort" in payload and not dropped_reasoning:
                print(f"  > ⚠️ {label}:HTTP 400,疑似不支持 reasoning_effort,去参重试。{resp.text[:200]}")
                payload.pop("reasoning_effort", None)
                dropped_reasoning = True
                continue

            
            
            if code == 400 and "response_format" in payload and not dropped_response_format:
                print(f"  > ⚠️ {label}:HTTP 400,疑似不支持 response_format,去参重试。{resp.text[:200]}")
                payload.pop("response_format", None)
                dropped_response_format = True
                continue

            
            if code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                wait = (2 ** (attempt + 1)) + random.uniform(0, 1)
                print(f"  > ⚠️ {label}:HTTP {code},等待 {wait:.1f}s 重试")
                sleep(wait)
                continue

            print(f"  > ❌ {label} 失败:HTTP {code}:{resp.text[:300]}")
            return None

        except requests.exceptions.RequestException as e:
            
            if _url_idx < len(_urls) - 1:
                _url_idx += 1
                print(f"  > ⚠️ {label} 连不上({type(e).__name__}),切换域名 → {_urls[_url_idx]}")
                continue
            if attempt < MAX_RETRIES - 1:
                wait = (2 ** (attempt + 1)) + random.uniform(0, 1)
                print(f"  > ⚠️ {label} 请求异常:{e},等待 {wait:.1f}s 重试")
                sleep(wait)
                continue
            print(f"  > ❌ {label} 请求异常,{len(_urls)} 个域名都不可用:{e}")
            return None
        except Exception as e:
            print(f"  > ❌ {label} 处理异常:{e}")
            return None

    return None



def generate_listing_copy(product_data: dict, system_instruction: str, language_meta: dict,
                          keyword_pool=None, competitor_reference: str = "",
                          force_rewrite: bool = False, need_search_terms: bool = False):
    product_name = product_data.get("product_name", "未知产品")
    developer = product_data.get("developer", "N/A")
    image_url = product_data.get("image_link")
    language_meta = copy_language_meta(language_meta, developer)
    system_instruction = with_copy_language_instruction(system_instruction, developer)

    product_text = build_generation_prompt(
        product_name, language_meta, keyword_pool, competitor_reference,
        force_rewrite, need_search_terms
    )

    
    image_part = _build_image_content_part(image_url) if SEND_IMAGE_TO_MODEL else None
    if image_part:
        user_content = [{"type": "text", "text": product_text}, image_part]
    else:
        user_content = product_text

    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": user_content},
    ]

    st_note = "(含后台搜索词自动生成)" if need_search_terms else ""
    print(
        f"\n=== 【第一步:生成原始文案】{st_note} Record ID: {product_data['record_id']} "
        f"(专家: {developer}, 语言: {language_meta['lang_name_zh']}, 站点: {language_meta['site_name_native']}) ==="
    )
    print(f"  > 调用 {COPY_MODEL_NAME} 生成文案(思考强度={REASONING_EFFORT}{'·带产品图' if image_part else '·纯文本'})...")

    listing_text = _apinebula_chat(messages, label="生成原始文案", model=COPY_MODEL_NAME)

    
    if not listing_text and image_part:
        print("  > ⚠️ 带图生成失败,降级为纯文本重试一次")
        messages[1]["content"] = product_text
        listing_text = _apinebula_chat(messages, label="生成原始文案(纯文本降级)", model=COPY_MODEL_NAME)

    if not listing_text:
        return None

    print(f"  > ✅ 原始文案生成成功 (字符数: {len(listing_text)})")
    return listing_text



def check_amazon_listing_compliance(original_copy: str, record_id: str, language_meta: dict,
                                    need_search_terms: bool = False):
    if not original_copy or not record_id:
        print(f"❌ Record ID: {record_id} 文案为空,跳过合规检查")
        return None

    compliance_prompt = build_compliance_prompt(original_copy, language_meta, need_search_terms)
    compliance_system_instruction = build_compliance_system_instruction(language_meta)

    messages = [
        {"role": "system", "content": compliance_system_instruction},
        {"role": "user", "content": compliance_prompt},
    ]

    print(
        f"\n=== 【第二步:合规检查】 Record ID: {record_id} "
        f"(语言: {language_meta['lang_name_zh']}, 站点: {language_meta['site_name_native']}) ==="
    )
    print(f"  > 调用 {COPY_MODEL_NAME} 合规检查(思考强度={REASONING_EFFORT})...")

    compliance_result = _apinebula_chat(messages, temperature=0.2, label="合规检查", model=COPY_MODEL_NAME)
    
    
    
    
    
    
    
    
    
    
    if compliance_result:
        
        
        
        
        
        _has_block = any(t in compliance_result
                         for t in ("[TITLE_START]", "[BULLETS_START]", "[DESCRIPTION_START]"))
        if not _has_block and any(t in (original_copy or "")
                                  for t in ("[TITLE_START]", "[BULLETS_START]",
                                            "[DESCRIPTION_START]")):
            
            
            
            
            
            print(f"  > ⚠️ 合规检查返回的不是文案({len(compliance_result)} 字符、"
                  f"标记块全没了,多半是拒答/追问)—— 退回第一步的原始文案,"
                  f"由本地出厂体检和商标闸继续把关")
            return original_copy
        print(f"  > ✅ 合规检查完成,生成安全版文案 (字符数: {len(compliance_result)})")
    return compliance_result



def update_record(record_id: str, final_copy: str, item_highlights: str = "") -> bool:
    token = get_valid_tenant_token()
    update_url = f"{FEISHU_BASE_URL}/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}"

    fields = {
        "谷歌生成文案": final_copy,
        "文案状态": "已生成",
        "是否": "是"
    }
    
    
    if ITEM_HIGHLIGHTS_FEISHU_FIELD and item_highlights:
        fields[ITEM_HIGHLIGHTS_FEISHU_FIELD] = item_highlights

    update_body = {"fields": fields}

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "Feishu-OpenAPI-Python/1.0"
    }

    print(f"\n=== 【第三步:最终回填】 Record ID: {record_id} ===")
    MAX_RETRY = 3
    for retry in range(MAX_RETRY):
        try:
            resp = requests.put(update_url, json=update_body, headers=headers, timeout=15)
            update_data = resp.json()

            if update_data.get("code") == 0:
                print(f"  > ✅ 回填成功(文案 {len(final_copy)} 字符)")
                return True

            if update_data.get("code") == 99991663:
                print(f"  > ⚠️ Token过期,强制刷新后重试...")
                get_tenant_access_token()
                token = GLOBAL_TOKEN["token"]
                headers["Authorization"] = f"Bearer {token}"
                continue

            print(f"  > ❌ 回填失败: {update_data}")
            return False

        except requests.exceptions.RequestException as e:
            print(f"  > ⚠️ 回填请求异常(第{retry+1}次):{e}")
            if retry < MAX_RETRY - 1:
                sleep(2)
                continue
            return False

    return False






def read_pending_copy_records_from_db(*, skus=None):
    """See the collaboration README for environment and data scope."""
    import pymysql
    limit = 0
    try:
        limit = max(0, int(os.environ.get("COPY_GEN_LIMIT", "0") or 0))
    except (TypeError, ValueError):
        limit = 0
    selected_skus = None
    if skus is not None:
        if not isinstance(skus, (list, tuple)) or not skus or any(
            not isinstance(sku, str) or not sku.strip() for sku in skus
        ):
            raise ValueError("skus must be a non-empty list of exact SKU strings")
        selected_skus = list(dict.fromkeys(sku.strip() for sku in skus))
    sku_filter = (
        " AND sku IN (" + ",".join("%s" for _ in selected_skus) + ")"
        if selected_skus else ""
    )
    sql = (
        "SELECT record_id, sku, product_name, developer, "
        "       amazon_ref1, amazon_ref2, image_link, search_terms "
        "FROM fs_data "
        
        
        
        
        
        
        
        
        
        
        
        
        
        "WHERE (copy_status IN ('未生成', '立即生成') OR copy_status IS NULL) "
        "  AND sku IS NOT NULL AND TRIM(sku) <> '' "
        
        
        "  AND sku NOT LIKE '%-%' "
        
        
        
        
        
        "  AND NOT EXISTS ("
        "        SELECT 1 FROM listing_product_master m "
        "         WHERE m.sku = fs_data.sku COLLATE utf8mb4_0900_ai_ci "
        "           AND m.final_title IS NOT NULL AND TRIM(m.final_title) <> '' "
        "  ) "
        "  AND NOT EXISTS (SELECT 1 FROM listing_copy_versions cv "
        "      WHERE cv.sku = fs_data.sku COLLATE utf8mb4_0900_ai_ci "
        "        AND cv.is_current = 1 AND TRIM(COALESCE(cv.title, '')) <> '') "
        + sku_filter + " ORDER BY id DESC"
        + (" LIMIT %d" % limit if limit else "")
    )
    records = []
    try:
        conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                
                if selected_skus:
                    cur.execute(sql.replace("'%-%'", "'%%-%%'"), tuple(selected_skus))
                else:
                    cur.execute(sql)
                cols = [d[0] for d in cur.description]
                for r in cur.fetchall():
                    row = dict(zip(cols, r))
                    sku = (row.get("sku") or "").strip()
                    if not str(row.get("developer") or "").strip():
                        cur.execute("SELECT developer FROM listing_product_master WHERE sku = %s LIMIT 1", (sku,))
                        developers = cur.fetchall()
                        if developers and requires_french_copy(developers[0][0]):
                            row["developer"] = developers[0][0]
                    ref1 = (row.get("amazon_ref1") or "").strip()
                    ref2 = (row.get("amazon_ref2") or "").strip()
                    records.append({
                        "record_id":          row.get("record_id") or sku,
                        "sku":                sku,
                        "product_name":       (row.get("product_name") or "N/A"),
                        "developer":          (row.get("developer") or "N/A"),
                        "amazon_link_1":      ref1 or "N/A",
                        "image_link":         (row.get("image_link") or "N/A"),
                        "search_terms_input": (row.get("search_terms") or ""),
                        
                        
                        
                        
                        
                        
                        
                        "competitor_links":   " ".join(x for x in (ref1, ref2) if x),
                        "_queue_source": "fs_data",
                    })
                remaining = max(0, limit - len(records)) if limit else None
                if remaining != 0:
                    
                    master_sql = """
                        SELECT m.sku, m.product_name, m.developer, m.main_image_url,
                               m.search_terms, m.competitor_asin
                        FROM listing_product_master m
                        WHERE TRIM(COALESCE(m.final_title, '')) = ''
                          AND TRIM(COALESCE(m.product_name, '')) <> ''
                          AND TRIM(COALESCE(m.developer, '')) <> ''
                          AND TRIM(m.sku) <> '' AND m.sku NOT LIKE '%-%'
                          AND EXISTS (SELECT 1 FROM listing_product_events e
                              WHERE e.sku = m.sku AND e.event_type = 'LINGXING_UPLOAD')
                          AND NOT EXISTS (SELECT 1 FROM fs_data f
                              WHERE f.sku COLLATE utf8mb4_0900_ai_ci = m.sku)
                          AND NOT EXISTS (SELECT 1 FROM listing_copy_versions cv
                              WHERE cv.sku = m.sku AND cv.is_current = 1
                                AND TRIM(COALESCE(cv.title, '')) <> '')
                    """
                    master_sql += sku_filter.replace("AND sku", "AND m.sku")
                    master_sql += " ORDER BY m.created_at DESC, m.sku"
                    if remaining is not None:
                        master_sql += " LIMIT %d" % remaining
                    if selected_skus:
                        cur.execute(master_sql.replace("'%-%'", "'%%-%%'"), tuple(selected_skus))
                    else:
                        cur.execute(master_sql)
                    cols = [d[0] for d in cur.description]
                    for result in cur.fetchall():
                        row = dict(zip(cols, result))
                        records.append({
                            "record_id": "master:" + row["sku"],
                            "sku": row["sku"], "product_name": row["product_name"],
                            "developer": row["developer"],
                            "amazon_link_1": row.get("competitor_asin") or "N/A",
                            "competitor_links": row.get("competitor_asin") or "",
                            "image_link": row.get("main_image_url") or "N/A",
                            "search_terms_input": row.get("search_terms") or "",
                            "_queue_source": "master",
                        })
        finally:
            conn.close()
        master_count = sum(r["_queue_source"] == "master" for r in records)
        print(f"从 fs_data 捞到待生成文案记录:{len(records) - master_count} 条; 主表漏单:{master_count} 条")
    except Exception as e:
        print(f"❌ 从 fs_data 读待生成记录失败:{e}")
        raise
    return records


_FS_DATA_COLUMNS_CACHE = None


def get_fs_data_columns():
    """读一次 fs_data 表结构并缓存,用于「有这列才写」的动态写回(避免未知字段直接报错)。"""
    global _FS_DATA_COLUMNS_CACHE
    if _FS_DATA_COLUMNS_CACHE is not None:
        return _FS_DATA_COLUMNS_CACHE
    cols = set()
    try:
        import pymysql
        conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW COLUMNS FROM fs_data")
                for row in cur.fetchall():
                    if row and row[0]:
                        cols.add(str(row[0]).strip().lower())
        finally:
            conn.close()
    except Exception as e:
        print(f"  > ⚠️ 读取 fs_data 表结构失败,写回将只用最小字段集:{e}")
    _FS_DATA_COLUMNS_CACHE = cols
    return cols


def mark_copy_done_in_db(sku, final_copy, search_terms=None, item_highlights=None, *, conn=None):
    """成品文案写回 fs_data.google_copy,并把 copy_status→'已生成'、is_flag→'是'
    (队列标志,避免下轮重复生成)。
    新增:若本次由 AI 生成了后台搜索词/亮点,且 fs_data 里有对应列,则一并回写
    (search_terms / item_highlights),让下次跑或人工复核时能直接看到。
    结构化字段已由 sync_ai_listing_copy_to_db 落 listing_*,此处只更队列状态与原表字段。"""
    import pymysql
    sku = (sku or "").strip()
    if not sku:
        print("  > ❌ 写回失败:SKU 为空")
        return False

    cols = get_fs_data_columns()

    set_parts = ["google_copy = %s", "copy_status = '已生成'", "is_flag = '是'"]
    params = [final_copy]
    extra_note = []

    
    
    
    
    _parsed_fs = parse_ai_listing_copy(final_copy)
    if _parsed_fs.get("description") and (not cols or "final_description" in cols):
        set_parts.append("final_description = %s")
        params.append(_parsed_fs["description"])
        extra_note.append("final_description")
    if _parsed_fs.get("bullets") and (not cols or "final_bullets" in cols):
        set_parts.append("final_bullets = %s")
        params.append(_parsed_fs["bullets"])
        extra_note.append("final_bullets")
    if _parsed_fs.get("title") and (not cols or "final_title" in cols):
        set_parts.append("final_title = %s")
        params.append(_parsed_fs["title"])
        extra_note.append("final_title")

    
    if search_terms and (not cols or "search_terms" in cols):
        set_parts.append("search_terms = %s")
        params.append(search_terms)
        extra_note.append("search_terms")

    
    if item_highlights and "item_highlights" in cols:
        set_parts.append("item_highlights = %s")
        params.append(item_highlights)
        extra_note.append("item_highlights")

    if not cols or "synced_at" in cols:
        set_parts.append("synced_at = NOW()")

    sql = f"UPDATE fs_data SET {', '.join(set_parts)} WHERE sku = %s"
    params.append(sku)

    owns_connection = conn is None
    try:
        if owns_connection:
            conn = get_db_engine().raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                affected = cur.rowcount
            if owns_connection:
                conn.commit()
        finally:
            if owns_connection:
                conn.close()
        if affected:
            note = f",同时回写 {'+'.join(extra_note)}" if extra_note else ""
            print(f"  > ✅ 文案写回 fs_data 成功 SKU={sku}(copy_status→已生成,{len(final_copy)} 字符{note})")
            return True
        print(f"  > ⚠️ fs_data 无匹配行(SKU={sku}),文案已落 listing_* 但队列状态未更新")
        return False
    except Exception as e:
        print(f"  > ❌ 文案写回 fs_data 失败 SKU={sku}:{e}")
        return False



def _harden_stdout_encoding() -> None:
    """See the collaboration README for environment and data scope."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass  


def run_copy_gen_job(*, skus=None, write_back=True):
    _harden_stdout_encoding()
    print(
        f"🔍 代理环境检查: HTTP_PROXY={os.environ.get('HTTP_PROXY')}, "
        f"HTTPS_PROXY={os.environ.get('HTTPS_PROXY')}"
    )

    
    if not APINEBULA_API_KEY:
        print("❌ APINEBULA_API_KEY 未配置(scheduler 进程需设此环境变量),本次文案生成跳过")
        return {"skipped": "no_apinebula_key"}
    persona_map = load_persona_map()
    persona_site_map = load_persona_site_map()   
    processed_records = read_pending_copy_records_from_db(skus=skus)
    if not processed_records:
        print("❌ 无有效记录可处理,流程结束")
        return {"total_records": 0, "update_success": 0, "failed": 0}

    total_records = len(processed_records)
    gen_success = 0
    check_success = 0
    update_success = 0
    blank_skipped = 0     
    competitor_fetched = 0
    rewrite_triggered = 0
    st_generated_count = 0   
    highlights_patched = 0   
    skipped_existing = 0
    generated_copies = []

    for product_data in processed_records:
        record_id = product_data.get("record_id")
        developer_name = product_data.get("developer")
        sku = product_data.get("sku")

        raw_system_instruction = persona_map.get(developer_name)
        
        language_meta = (_language_meta_for_country(persona_site_map.get(developer_name))
                         or detect_listing_language_and_site(raw_system_instruction or ""))
        language_meta = copy_language_meta(language_meta, developer_name)

        
        target_keywords = (product_data.get("search_terms_input", "") or "").strip()

        blocklist_words = load_trademark_blocklist()

        
        
        
        
        
        
        
        
        sif_words = ""
        try:
            from listing.services import sif_keywords as _sifk
            
            _refs = [u.strip() for u in re.split(r"[\s,]+",
                                                 str(product_data.get("competitor_links", "") or ""))
                     if _sifk.is_supported_url(u.strip())][:2]
            if _refs:
                _r = _sifk.fetch_keywords(_refs)
                _hit = [v for v in _r.values() if v.get("keywords")]
                if _hit:
                    sif_words = " ".join(_hit[0]["keywords"])
                    print(f"  > 🌐 SIF 竞品真实流量词 {len(_hit[0]['keywords'])} 个:{sif_words[:90]}")
        except Exception as _e:                                   # noqa: BLE001
            print(f"  > ⚠️ SIF 取词跳过(不影响生成):{type(_e).__name__}: {_e}")
        if sif_words:
            _sif_clean, _sif_rep = clean_keyword_pool(sif_words, blocklist_words)
            if _sif_rep["removed_brands"]:
                print(f"  > 🧽 SIF 词剔除品牌 {_sif_rep['removed_brands']}")
            if _sif_clean:
                target_keywords = (target_keywords + " " + _sif_clean).strip()

        
        if target_keywords:
            target_keywords, kw_report = clean_keyword_pool(target_keywords, blocklist_words)
            if kw_report["removed_brands"]:
                print(f"  > 🧽 关键词库剔除品牌词 {len(kw_report['removed_brands'])} 个:"
                      f"{kw_report['removed_brands']}(剩 {kw_report['kept_words']} 词)")

        
        need_search_terms = not bool(target_keywords.strip()) or requires_french_copy(developer_name)
        if need_search_terms:
            reason = "开发人固定法语" if requires_french_copy(developer_name) else "数据库无 Search Terms"
            print(f"  > 🆕 {reason} → 本次由 AI 自行推导【后台搜索词 + Item Highlights(亮点)】")
        else:
            print(f"  > 🔑 Search Terms 关键词(文案生成依据):{len(target_keywords)} 字符")

        
        if not raw_system_instruction:
            print(f"\n⚠️ 未找到开发者 '{developer_name}' 的专属指令,使用自动默认指令")
            system_instruction = get_default_system_instruction(language_meta)
        else:
            system_instruction = raw_system_instruction
        system_instruction = system_instruction + build_common_methodology(need_search_terms)

        print(
            f"\n🧭 当前记录信息:SKU={sku} | 开发者={developer_name} | "
            f"识别语言={language_meta['lang_name_zh']} | 目标站点={language_meta['site_name_native']} | "
            f"后台词来源={'AI自动生成' if need_search_terms else '数据库既有'}"
        )

        
        api_country = map_site_to_api_country(language_meta)
        competitor_asins = extract_asins(product_data.get("competitor_links", ""))
        competitor_details = []
        competitor_brands = []
        competitor_reference = ""

        if competitor_asins:
            print(f"\n=== 【第0步:抓取竞品】 Record ID: {record_id} | ASIN={competitor_asins} | country={api_country} ===")
            competitor_details = fetch_competitor_details(competitor_asins, api_country)
            competitor_brands = extract_competitor_brands(competitor_details)
            competitor_reference = build_competitor_reference(competitor_details)
            if competitor_reference:
                competitor_fetched += 1
                brand_note = f",竞品品牌={competitor_brands}" if competitor_brands else ""
                print(f"  > ✅ 竞品参考信息已构建({len(competitor_reference)} 字符,共 {len(competitor_details)} 个竞品{brand_note})")
            else:
                print(f"  > ⚠️ 未取到有效竞品参考信息,文案将仅依赖品名/图片/关键词")
        else:
            print(f"  > ⚠️ 竞品链接为空或未解析出 ASIN,跳过竞品抓取")
            if need_search_terms:
                print(f"  > ⚠️ 且本记录无关键词库,后台搜索词将仅依据品名 + 图片推导,建议人工复核")

        original_copy = generate_listing_copy(
            product_data, system_instruction, language_meta,
            target_keywords, competitor_reference,
            force_rewrite=False, need_search_terms=need_search_terms
        )
        if not original_copy:
            print(f"❌ Record ID: {record_id} 原始文案生成失败,跳过后续步骤")
            continue

        
        did_rewrite = False
        if competitor_reference:
            is_similar, reason, score = detect_copy_similarity(original_copy, competitor_reference)
            if is_similar:
                print(f"  > ⚠️ 与竞品雷同({reason}),触发强制改写重生成")
                retry_copy = generate_listing_copy(
                    product_data, system_instruction, language_meta,
                    target_keywords, competitor_reference,
                    force_rewrite=True, need_search_terms=need_search_terms
                )
                if retry_copy:
                    original_copy = retry_copy
                    rewrite_triggered += 1
                    did_rewrite = True

        
        
        if not did_rewrite and not need_search_terms and target_keywords \
                and not title_covers_keywords(original_copy, target_keywords):
            print(f"  > ⚠️ Title 未覆盖关键词库核心词,触发强制改写重生成(A5)")
            retry_copy = generate_listing_copy(
                product_data, system_instruction, language_meta,
                target_keywords, competitor_reference,
                force_rewrite=True, need_search_terms=need_search_terms
            )
            if retry_copy:
                original_copy = retry_copy
                rewrite_triggered += 1

        gen_success += 1

        compliance_copy = check_amazon_listing_compliance(
            original_copy, record_id, language_meta, need_search_terms=need_search_terms
        )
        if not compliance_copy:
            print(f"❌ Record ID: {record_id} 合规检查失败,跳过回填")
            continue
        check_success += 1

        print(f"\n=== 【第2.5步:字符数控制 + 后台搜索词处理】 Record ID: {record_id} ===")
        compliance_copy = enforce_listing_char_limits(compliance_copy)

        
        before_len = len(compliance_copy)
        final_copy = scrub_competitor_traces(
            compliance_copy, competitor_asins, competitor_brands, blocklist_words=blocklist_words
        )
        if len(final_copy) != before_len:
            print(f"  > 🧹 已清除竞品 ASIN/品牌 + 商标黑名单痕迹(文案 {before_len} → {len(final_copy)} 字符)")

        
        generated_search_terms = ""
        if need_search_terms:
            final_copy, generated_search_terms = extract_and_normalize_search_terms(
                final_copy, blocklist_words=blocklist_words
            )
            if not generated_search_terms:
                
                generated_search_terms = build_search_terms_from_copy(
                    final_copy, blocklist_words=blocklist_words, language_meta=language_meta
                )
                if generated_search_terms:
                    final_copy = upsert_search_terms_block(final_copy, generated_search_terms)
                    print(f"  > 🩹 模型未输出后台搜索词,已从成品文案兜底提炼")
            if generated_search_terms:
                st_generated_count += 1
                target_keywords = generated_search_terms  
                print(f"  > 🔑 AI 生成后台搜索词({len(generated_search_terms)} 字符):{generated_search_terms}")
            else:
                print(f"  > ⚠️ 后台搜索词生成失败(模型未输出且兜底提炼为空),请人工补充")
        else:
            
            final_copy = SEARCH_TERMS_PATTERN.sub("", final_copy).rstrip()

        
        had_highlights = bool(_extract_copy_block(final_copy, "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]"))
        final_copy, final_item_highlights = ensure_item_highlights(final_copy)
        if final_item_highlights and not had_highlights:
            highlights_patched += 1
        if final_item_highlights:
            print(f"  > ✨ Item Highlights({len(final_item_highlights)} 字符):{final_item_highlights}")
        else:
            print(f"  > ⚠️ 未解析到 Item Highlights 块,且兜底提取失败,请人工检查")

        
        risk_hits = detect_risk_claims(final_copy)
        if risk_hits:
            print(f"  > ⚠️ 检测到强宣称/功效词 {risk_hits} —— 实测未确认前请人工复核是否保留")
            product_data["_risk_claim_flags"] = risk_hits   

        
        
        
        
        
        
        _parsed, _res = {}, None      
        try:
            from listing.services import copy_audit as _ca
            _parsed = parse_ai_listing_copy(
                final_copy, fallback_search_terms=(generated_search_terms or ""))
            _res = _ca.audit_copy(
                {"title": _parsed.get("title"), "highlights": final_item_highlights,
                 "bullets": _parsed.get("bullets"), "description": _parsed.get("description"),
                 "search_terms": _parsed.get("search_terms") or generated_search_terms},
                trademark_words=load_trademark_blocklist())
            if _res["errors"]:
                product_data["_copy_audit"] = {
                    "errors": _res["errors"], "warns": _res["warns"],
                    "error_codes": _res["error_codes"],
                    "details": [f"{f['code']} [{f['field']}] {f['detail']}"
                                for f in _res["findings"] if f["severity"] == "error"][:12],
                }
                print(f"  > ⚠️ 出厂体检不合格:{_res['errors']} 项 —— {', '.join(_res['error_codes'])}")
            else:
                print(f"  > ✅ 出厂体检通过(warn {_res['warns']} 项)")
        except Exception as _e:                                   # noqa: BLE001
            print(f"  > ⚠️ 出厂体检异常(不影响生成结果):{type(_e).__name__}: {_e}")
            _res = None

        
        
        
        
        
        
        
        
        
        
        
        
        
        
        _blank_codes = {"TITLE_MISSING", "BULLET_MISSING", "DESC_MISSING"}
        _audit_blank = bool(_res) and _blank_codes.issubset(set(_res.get("error_codes") or []))

        def _has_real_content(v) -> bool:
            if isinstance(v, (list, tuple)):
                return any(_has_real_content(x) for x in v)
            return len(re.sub(r"[^0-9A-Za-z一-鿿]", "", str(v or ""))) >= 3

        _direct_blank = bool(_parsed) and not any((
            _has_real_content(_parsed.get("title")),
            _has_real_content(_parsed.get("bullets")),
            _has_real_content(_parsed.get("description")),
        ))
        if _audit_blank or _direct_blank:
            blank_skipped += 1
            print(
                f"❌ SKU={sku} 标题/五点/描述全缺 —— 判定为空壳,不写回、不标已生成,"
                f"留在「未生成」等下一轮重跑(安全版文案 {len(final_copy or '')} 字符,"
                f"很可能是模型回了拒答/追问而不是文案)"
            )
            continue

        copy_result = dict(
            product_data=product_data, final_copy=final_copy, language_meta=language_meta,
            competitor_asins=competitor_asins, competitor_brands=competitor_brands,
            target_keywords=target_keywords,
            search_terms_generated=bool(need_search_terms and generated_search_terms),
        )
        if not write_back:
            generated_copies.append(copy_result)
            continue
        try:
            saved = sync_ai_listing_copy_to_db(
                **copy_result, only_if_missing=True,
                sync_legacy=product_data.get("_queue_source") != "master",
            )
            if saved:
                update_success += 1
            else:
                skipped_existing += 1
        except Exception as db_e:
            print(f"SKU={sku} 文案落库失败,保留待生成状态:{db_e}")

    print(f"\n🎉🎉🎉 全流程执行完毕 🎉🎉🎉")
    print(f"📊 统计结果:共处理 {total_records} 条记录")
    print(f"✅ 竞品信息成功抓取: {competitor_fetched} 条")
    print(f"✅ 因与竞品雷同触发强制改写: {rewrite_triggered} 条")
    print(f"✅ 原始文案生成成功: {gen_success} 条")
    print(f"✅ 合规检查完成并生成安全版: {check_success} 条")
    print(f"✅ AI 自动生成后台搜索词: {st_generated_count} 条")
    print(f"✅ Item Highlights 缺失自动补齐: {highlights_patched} 条")
    print(f"✅ 合规文案写回数据库成功: {update_success} 条")
    if blank_skipped:
        print(f"❌ 判定为空壳被闸住(仍是「未生成」,下轮会重跑): {blank_skipped} 条")

    return {
        "total_records": total_records,
        "competitor_fetched": competitor_fetched,
        "rewrite_triggered": rewrite_triggered,
        "gen_success": gen_success,
        "check_success": check_success,
        "search_terms_generated": st_generated_count,
        "highlights_patched": highlights_patched,
        "update_success": update_success,
        "blank_skipped": blank_skipped,
        "skipped_existing": skipped_existing,
        "failed": total_records - update_success - skipped_existing - len(generated_copies),
        **({"generated_copies": generated_copies} if not write_back else {}),
    }




_COUNTRY_DETECT_SEED = {
    "GB": "amazon uk", "UK": "amazon uk", "US": "amazon us", "DE": "amazon de",
    "FR": "amazon france", "IT": "amazon italy", "ES": "amazon spain",
    "JP": "amazon japan", "AU": "australia",
}


def _language_meta_for_country(country):
    """按店铺 country 码定站点/语言(优先于按 persona 文本推断,保证 listing 语言跟目标店铺)。
    不支持的码返回 None → 调用方回落 persona 推断。"""
    seed = _COUNTRY_DETECT_SEED.get((country or "").upper())
    if not seed:
        return None
    return detect_listing_language_and_site(seed)


def generate_copy_fields_for_ui(*, product_name, sku="", developer="", image_url="",
                                country="", target_keywords=""):
    """按需为单个产品生成文案字段 —— 与定时任务同一套引擎(专家 prompt + COPY_MODEL_NAME 那个模型 + 方法论
    + 合规检查 + 字符控制 + 商标双闸 + 亮点/搜索词兜底)。★不写数据库(按钮只填表单,运营核对后提交)。
    返回 parse_ai_listing_copy 的字段 dict:{title, item_highlights, bullets, description, search_terms}。"""
    if not APINEBULA_API_KEY:
        raise RuntimeError("APINEBULA_API_KEY 未配置(web 进程需设此环境变量)")
    persona_map = load_persona_map()
    raw_si = persona_map.get(developer or "")
    
    language_meta = _language_meta_for_country(country) or detect_listing_language_and_site(raw_si or "")
    language_meta = copy_language_meta(language_meta, developer)
    need_search_terms = not bool((target_keywords or "").strip()) or requires_french_copy(developer)
    base_si = raw_si or get_default_system_instruction(language_meta)
    system_instruction = base_si + build_common_methodology(need_search_terms)
    product_data = {
        "record_id": sku or "ui", "sku": sku, "product_name": product_name,
        "developer": developer, "image_link": image_url or "N/A",
    }
    original = generate_listing_copy(
        product_data, system_instruction, language_meta,
        target_keywords, "", force_rewrite=False, need_search_terms=need_search_terms,
    )
    if not original:
        raise RuntimeError("模型未返回文案")
    compliance = check_amazon_listing_compliance(
        original, sku or "ui", language_meta, need_search_terms=need_search_terms,
    ) or original
    blocklist = load_trademark_blocklist()
    final = enforce_listing_char_limits(compliance)
    final = scrub_competitor_traces(final, [], [], blocklist_words=blocklist)
    if need_search_terms:
        final, _st = extract_and_normalize_search_terms(final, blocklist_words=blocklist)
    else:
        final = SEARCH_TERMS_PATTERN.sub("", final).rstrip()
    final, _hl = ensure_item_highlights(final)
    return parse_ai_listing_copy(final, fallback_search_terms=target_keywords)



def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册到门户 scheduler 单例 — 每天凌晨 03:00 CST 跑一次文案生成。失败不阻塞 lifespan。"""
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_COPY_GEN, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[listing-copy-gen] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_COPY_GEN),
            _job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[listing-copy-gen] register failed (non-fatal): {e}")
    return


def _job() -> dict:
    """单次文案生成批处理(scheduler 触发的无参入口)。"""
    stats = run_copy_gen_job()
    if stats.get("failed") or stats.get("skipped"):
        raise RuntimeError(json.dumps(stats, ensure_ascii=False))
    return stats
