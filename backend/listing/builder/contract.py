"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional



MAIN_IMAGE_MIN_LONG_SIDE = 500
MAIN_IMAGE_RECOMMENDED_LONG_SIDE = 1000
MAIN_IMAGE_MAX_ASPECT_RATIO = 1.05


@dataclass
class BuildRequest:
    """一条 SKU 的建 listing 资料包。

    必填 = 系统猜不出来、猜错代价高的;其余留空则由内核自动补
    (文案走 copy_gen、类目走官方分类器、属性走黄金模板 + 已接受口径 + 被拒自动修复)。
    """

    
    sku: str                                   
    shop_name: str                             
    seller_sku: Optional[str] = None           
                                               

    
    sell_price: Optional[float] = None         
    cost: Optional[float] = None               
    list_price: Optional[float] = None         
                                               

    
    main_image: Optional[str] = None           
    other_images: List[str] = field(default_factory=list)

    
    package_length_cm: Optional[float] = None
    package_width_cm: Optional[float] = None
    package_height_cm: Optional[float] = None
    package_weight_g: Optional[float] = None

    
    brand: Optional[str] = None
    brand_registered: Optional[bool] = None    
    gtin: Optional[str] = None                 

    
    competitor_asin: Optional[str] = None      
    product_type: Optional[str] = None         

    
    title: Optional[str] = None
    bullets: List[str] = field(default_factory=list)
    description: Optional[str] = None
    search_terms: Optional[str] = None         

    
    
    attribute_overrides: Dict[str, Any] = field(default_factory=dict)

    def effective_seller_sku(self) -> str:
        return (self.seller_sku or self.sku or "").strip()


@dataclass
class MissingInput:
    """分诊报告里的「还缺什么资料」一条。"""

    field_name: str
    label: str
    why: str                                   
    blocking: bool = True                      


@dataclass
class BuildResult:
    """内核产出。★ 只有 payload 与结论,不含任何提交动作。"""

    sku: str
    seller_sku: str
    shop_name: str
    marketplace_id: str = ""
    product_type: str = ""
    attributes: Dict[str, Any] = field(default_factory=dict)
    issues: List[Dict[str, Any]] = field(default_factory=list)      
    missing_inputs: List[MissingInput] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)                  

    @property
    def blocking_issues(self) -> List[Dict[str, Any]]:
        return [i for i in self.issues if str(i.get("severity", "")).upper() == "ERROR"]

    @property
    def ready(self) -> bool:
        """本地这一关能不能过。真能不能建成还得看 Amazon 预检。"""
        return not self.blocking_issues and not [m for m in self.missing_inputs if m.blocking]


def check_missing_inputs(req: BuildRequest) -> List[MissingInput]:
    """资料包完整性体检。★ 只报缺什么,不替运营编值。"""
    out: List[MissingInput] = []
    if not (req.sku or "").strip():
        out.append(MissingInput("sku", "来源 SKU", "没有 SKU 就拉不到商品资料,整条建不了"))
    if not (req.shop_name or "").strip():
        out.append(MissingInput("shop_name", "目标店铺",
                                "店铺决定站点与 SP-API 授权,缺了不知道往哪个账号发"))
    if not req.sell_price or req.sell_price <= 0:
        out.append(MissingInput("sell_price", "售价",
                                "无价 offer 会被服务端咽喉守卫拦下(报价缺失根治),不会发出去"))
    if not req.cost or req.cost <= 0:
        out.append(MissingInput("cost", "采购成本",
                                "价格守卫要拿成本核验售价,取不到成本 fail-closed 不放行"))
    if not (req.main_image or "").strip():
        out.append(MissingInput("main_image", "主图",
                                "没有主图只能建不带图的压制空壳,前台不可见"))
    if not req.package_weight_g:
        out.append(MissingInput("package_weight_g", "包装重量",
                                "缺了会被 Amazon 以缺必填拦下(90220)", blocking=False))
    if req.brand_registered is None and not (req.gtin or "").strip():
        out.append(MissingInput(
            "brand_registered", "品牌是否已备案",
            "没有 EAN/UPC 就得走 GTIN 豁免,而豁免的前提是品牌已在 Brand Registry 备案;"
            "没备案硬提交会被 8560 拒"))
    if not (req.competitor_asin or "").strip() and not (req.product_type or "").strip():
        out.append(MissingInput(
            "competitor_asin", "竞品 ASIN",
            "既没给竞品也没指定类目 —— 只能靠官方分类器猜类目,首过率会明显低于给了竞品的",
            blocking=False))
    return out
