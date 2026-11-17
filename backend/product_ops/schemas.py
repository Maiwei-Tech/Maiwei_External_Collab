"""product_ops 出参 schema(camelCase 对齐前端)。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class ArtworkInfo(BaseModel):
    """作图状态(来自 mwkj listing_product_master LEFT JOIN listing_artwork_tasks)。"""

    artworkRequired: Optional[int] = None  
    requiredSets: int = 1
    completedSets: int = 0
    artworkStatus: Optional[str] = None
    
    
    artworkDone: bool = False
    designer: Optional[str] = None
    artworkNote: Optional[str] = None  
    
    
    listingDeveloper: Optional[str] = None


class ComboChild(BaseModel):
    """组合子件明细(整组聚合展示用)。"""
    sku: str
    productName: Optional[str] = None
    picUrl: Optional[str] = None


class ListedShop(BaseModel):
    """已上架店铺(领星 listing 同步表 + 店铺主数据;口径复用 listing 列表)。"""
    shopName: Optional[str] = None
    marketplace: Optional[str] = None
    asin: Optional[str] = None
    status: Optional[str] = None


class ProductRow(BaseModel):
    sku: str
    spu: Optional[str] = None
    productName: Optional[str] = None
    picUrl: Optional[str] = None
    brandName: Optional[str] = None
    categoryName: Optional[str] = None
    cgPrice: Optional[float] = None
    productDeveloper: Optional[str] = None
    openStatus: Optional[int] = None
    statusText: Optional[str] = None
    supplierName: Optional[str] = None  
    isCombo: bool = False
    
    comboChildSkus: List[str] = []
    comboChildCount: int = 0
    comboChildren: List[ComboChild] = []
    
    listedShops: List[ListedShop] = []
    listedCount: int = 0
    isVariant: bool = False
    variantBadgeLabel: Optional[str] = None
    variantGroupKey: Optional[str] = None
    
    inMysql: bool = False
    hasFeishuData: bool = False
    createTime: Optional[int] = None  
    updateTime: Optional[int] = None
    artwork: Optional[ArtworkInfo] = None
    aiStatus: Optional[str] = None
    aiLatestSetId: Optional[int] = None
    aiDecision: Optional[str] = None
    aiImagesOk: Optional[int] = None
    aiImagesTotal: Optional[int] = None
    aiVersion: Optional[int] = None


class ProductListOut(BaseModel):
    rows: List[ProductRow]
    total: int
    page: int
    size: int
    newToday: int = 0  
    artworkAvailable: bool = True  
    hint: Optional[str] = None  


class OptionsOut(BaseModel):
    brands: List[str]
    categories: List[str]
    developers: List[str] = []  
    isAdmin: bool = False  
    artworkFilterAvailable: bool = True  
    dataAsOf: Optional[int] = None  







class AiInputImage(BaseModel):
    base64: str
    filename: str
    slot: str = ""
    hint: str = ""


class AiGenerateIn(BaseModel):
    product_name: Optional[str] = None
    dimensions: Optional[str] = None
    competitor_url: Optional[str] = None
    images: List[AiInputImage] = []
    
    listing_copy: Optional[Dict[str, Any]] = None


class AiRegenerateIn(BaseModel):
    """风格重出:编辑 5 个风格锚点(palette/lighting/material/style/product_name_en)+ hint。
    analysis_en / roles 后端从最新套图的 history 取,不需前端传。"""
    metadata: Dict[str, Any] = {}
    hint: Optional[str] = None
    listing_copy: Optional[Dict[str, Any]] = None


class EditImageIn(BaseModel):
    """单张重绘(蒙版 inpainting):只换某 role 那一张,不重出整套。"""
    image_set_id: int
    role: str
    
    image: Optional[AiInputImage] = None
    prompt: str
    mask: Optional[AiInputImage] = None  
    quality: Optional[str] = "high"


class DimensionImageIn(BaseModel):
    """补尺寸图(单张):运营手填真实尺寸 → 上游 /dimension-image 出 1 张 dimension_chart,
    合并进当前套图(仅审图阶段补/换;套图本身全降级不含尺寸图)。dimensions 必填且必须含数字。"""
    dimensions: str
    image_set_id: Optional[int] = None  
    product_name: Optional[str] = None  
    images: List[AiInputImage] = []     
    listing_copy: Optional[Dict[str, Any]] = None


class AiDecisionIn(BaseModel):
    decision: str  


class AiImageOut(BaseModel):
    role: str
    ok: bool = False
    filename: str = ""
    size: int = 0
    error: Optional[str] = None
    url: Optional[str] = None
    
    bedUrl: Optional[str] = None


class AiImageSetOut(BaseModel):
    id: int
    sku: str
    version: int
    drawdevHistoryId: Optional[int] = None
    source: str
    status: str
    decision: str
    inputSnapshot: Dict[str, Any] = {}
    prompts: List[Dict[str, Any]] = []
    images: List[AiImageOut] = []
    
    metadata: Dict[str, Any] = {}
    imagesOk: int = 0
    imagesTotal: int = 0
    decisionByName: str = ""
    decidedAt: Optional[datetime] = None
    errorMessage: str = ""
    createdAt: Optional[datetime] = None
    updatedAt: Optional[datetime] = None


class AiSuggestedInputOut(BaseModel):
    productName: str = ""
    dimensions: str = ""
    mainImageUrl: Optional[str] = None
    competitorUrl: Optional[str] = None
    missing: List[str] = []


class AiSkuStateOut(BaseModel):
    sku: str
    status: str
    latestSetId: Optional[int] = None
    seenAt: Optional[datetime] = None
    autoQueuedAt: Optional[datetime] = None
    autoStartedAt: Optional[datetime] = None
    autoFinishedAt: Optional[datetime] = None
    generationAttempts: int = 0
    lastError: str = ""
    lastErrorAt: Optional[datetime] = None


class AiSkuOut(BaseModel):
    sku: str
    state: Optional[AiSkuStateOut] = None
    latest: Optional[AiImageSetOut] = None
    suggestedInput: Optional[AiSuggestedInputOut] = None
    history: List[AiImageSetOut] = []






class AiStateOverlay(BaseModel):
    aiStatus: Optional[str] = None
    aiLatestSetId: Optional[int] = None
    aiDecision: Optional[str] = None
    aiImagesOk: Optional[int] = None
    aiImagesTotal: Optional[int] = None
    aiVersion: Optional[int] = None


class AiStatesIn(BaseModel):
    skus: List[str] = []


class AiStatesOut(BaseModel):
    states: Dict[str, AiStateOverlay] = {}





class ListingCopyOut(BaseModel):
    title: str = ""
    bullets: List[str] = []
    highlights: List[str] = []
    overridden: bool = False  
    feishu: Dict[str, Any] = {}  


class ListingCopyIn(BaseModel):
    title: str = ""
    bullets: List[str] = []
    highlights: List[str] = []
