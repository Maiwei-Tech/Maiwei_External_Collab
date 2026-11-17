"""Listing 工作台 Pydantic schemas。

共享开发依据见仓库 PROJECT_DOCUMENTATION.md 及 docs/modules/ 对应模块文档；个人计划文件不作为团队依赖。
"""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional
from datetime import datetime
from pydantic import BaseModel, Field, model_validator


class ArtworkReportCorrectionIn(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    token: str = Field(min_length=64, max_length=64)
    sets: float = Field(ge=0, le=99, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=500)
    review_id: Optional[int] = Field(default=None, gt=0)


class ArtworkReportDecisionIn(BaseModel):
    decision: str
    reason: str = Field(default="", max_length=2000)


class ArtworkRevisedQuantityIn(BaseModel):
    sets: float = Field(ge=0, le=99, allow_inf_nan=False, strict=True)
    expectedVersion: int = Field(ge=0, strict=True)
    note: str = Field(default="", max_length=500)




class ShopOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    id: int
    sid: Optional[Any] = None  
    shopName: str  
    marketplaceId: Optional[str] = None

    
    storeStatus: Optional[str] = None
    siteId: Optional[Any] = None
    siteAbbreviation: Optional[str] = None
    country: Optional[str] = None
    currency: Optional[str] = None
    storeAccountName: Optional[str] = None
    amazonStoreId: Optional[Any] = None

    
    personInCharge: Optional[str] = None
    merchandising: Optional[str] = None
    marketingTeam: Optional[str] = None

    
    spSellerId: Optional[str] = None
    spAuthId: Optional[int] = None
    spRegion: Optional[str] = None
    hasAuth: bool = False  
    authorizedAdvertising: Optional[str] = None  
    
    
    
    
    wid: Optional[Any] = None


class MeOut(BaseModel):
    """当前登录用户身份(给 listing 工作台 app.js 用 — 默认运营 = 本人)"""
    userId: int
    fullName: Optional[str] = None
    username: Optional[str] = None
    isAdmin: bool = False


class ShopsOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    items: List[ShopOut]
    me: Optional[MeOut] = None




class SupplyStatusOut(BaseModel):
    """产品供应链/库存状态(采购单 + 本地仓 cangku + FBA fba_v2 聚合)。产品列表每行展示。"""
    fbaSellable: int = 0        
    fbaInbound: int = 0         
    localValid: int = 0         
    localReceiving: int = 0     
    purchaseStatus: Optional[str] = None    
    purchasePlanQty: Optional[int] = None   
    purchaseEta: Optional[str] = None       
    purchasePlanStatus: Optional[str] = None
    purchasePlanSn: Optional[str] = None
    purchaseOrderReadStatus: Literal["ok", "unavailable"] = "unavailable"
    purchaseOrderStatus: Optional[str] = None
    purchaseOrderQty: Optional[int] = None
    purchaseOrderCount: Optional[int] = None
    purchaseOrderSn: Optional[str] = None
    purchaseOrderEta: Optional[str] = None
    arrived: bool = False       


class ProductOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    model_config = {"extra": "allow"}  

    sku: str
    spu: Optional[str] = None
    productName: Optional[str] = None
    brandName: Optional[str] = None
    imageUrl: Optional[str] = None  
    categoryName: Optional[str] = None

    
    price: Optional[float] = None
    purchaseCost: Optional[float] = None  
    supplierName: Optional[str] = None
    supplierPrice: Optional[float] = None
    supplierCurrencyIcon: Optional[str] = None
    supplierOption: Optional[str] = None
    supplierRemark: Optional[str] = None
    primarySupplier: Optional[Dict[str, Any]] = None
    length: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    weight: Optional[float] = None

    
    developer: Optional[str] = None  
    mysqlDeveloper: Optional[str] = None
    feishuDeveloper: Optional[str] = None

    
    inMysql: bool = False
    hasFeishuData: bool = False

    
    description: Optional[str] = None  
    bulletPoints: Optional[str] = None  
    keywords: Optional[str] = None
    searchTerms: Optional[str] = None
    imageStatus: Optional[str] = None
    hasArtworkImages: bool = False
    copyStatus: Optional[str] = None
    artworkRequired: Optional[int] = None
    artworkRequiredStatus: Optional[str] = None
    artworkRequiredSets: Optional[float] = None
    artworkWorkload: Optional[Dict[str, Any]] = None
    artworkRequiredUpdatedAt: Optional[str] = None
    imageCompletedSets: Optional[float] = None  
    artworkImageSets: Optional[float] = None
    artworkReturned: bool = False
    artworkReturnedAt: Optional[str] = None
    artworkReturnedBy: Optional[str] = None
    artworkReturnReason: Optional[str] = None

    
    createdAt: Optional[str] = None

    
    isNewToday: bool = False
    
    isCombo: bool = False
    skuList: Optional[str] = None
    comboChildSkus: List[str] = Field(default_factory=list)
    comboChildCount: int = 0
    comboChildren: List[Dict[str, Any]] = Field(default_factory=list)
    
    comboParentSku: Optional[str] = None
    comboParentName: Optional[str] = None
    
    isVariant: bool = False
    variantGroupKey: Optional[str] = None
    variantFamilySize: int = 1
    variantColorSetCount: int = 1
    variantBadgeLabel: Optional[str] = None

    
    listedShops: List[Dict[str, Any]] = Field(default_factory=list)
    listedCount: int = 0
    
    artworkDesigner: Optional[str] = None
    
    
    artworkAssignedAt: Optional[str] = None
    artworkDoneAt: Optional[str] = None
    artworkGroups: List[Dict[str, Any]] = Field(default_factory=list)
    
    supply: Optional[SupplyStatusOut] = None


class ProductListOut(BaseModel):
    items: List[ProductOut]
    total: int
    page: int
    pageSize: int
    
    mysqlCount: int = 0
    feishuCount: int = 0
    
    newTodayCount: int = 0
    totalPages: int = 1
    currentPage: int = 1


class _DetailMysqlBlock(BaseModel):
    """See the collaboration README for environment and data scope."""
    found: bool = False
    data: Optional[Dict[str, Any]] = None


class _DetailFeishuBlock(BaseModel):
    """See the collaboration README for environment and data scope."""
    configured: bool = True
    found: bool = False
    recordId: Optional[str] = None
    fallback: bool = False
    warning: str = ""
    data: Optional[Dict[str, Any]] = None
    parsedCopy: Optional[Dict[str, Any]] = None
    rawFields: Dict[str, Any] = {}


class _DetailSourcingBlock(BaseModel):
    found: bool = False
    data: Dict[str, Any] = {}


class _DetailSources(BaseModel):
    mysql: _DetailMysqlBlock
    feishu: _DetailFeishuBlock
    sourcing: _DetailSourcingBlock = Field(default_factory=_DetailSourcingBlock)


class ProductDetailOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    sku: str
    sources: _DetailSources
    images: List[str] = []
    productImages: List[str] = []
    artworkImages: List[str] = []
    qcImageUrls: List[str] = Field(default_factory=list)
    
    materialMismatch: bool = False
    effectiveCopy: Optional[dict] = None
    copySites: List[dict] = Field(default_factory=list)


class ExistingListingItem(BaseModel):
    """领星 listing 同步表中,当前本地 SKU 已发布的站点记录。"""
    sid: Optional[str] = None
    shopName: Optional[str] = None
    storeType: Optional[str] = None
    marketplace: Optional[str] = None
    sellerSku: Optional[str] = None
    asin: Optional[str] = None
    fnsku: Optional[str] = None
    parentAsin: Optional[str] = None
    itemName: Optional[str] = None
    status: Optional[str] = None
    price: Optional[str] = None
    quantity: Optional[str] = None
    currencyCode: Optional[str] = None
    fulfillmentChannelType: Optional[str] = None
    listingDate: Optional[str] = None
    openDateDisplay: Optional[str] = None
    thirtyVolume: Optional[str] = None
    salesDay: Optional[str] = None
    smallImageUrl: Optional[str] = None


class ExistingListingsOut(BaseModel):
    """GET /existing-listings 响应。"""
    sku: str
    count: int = 0
    items: List[ExistingListingItem] = Field(default_factory=list)


class ProductDetailBatchIn(BaseModel):
    """批量详情请求体"""
    skus: List[str]


class ProductDetailBatchOut(BaseModel):
    """{sku: ProductDetailOut} 字典形态返回"""
    items: Dict[str, ProductDetailOut]
    missing: List[str] = []  


class ImageZipDownloadIn(BaseModel):
    """产品详情页「下载全部」:把当前展示的一组图片打成一个 zip。"""
    sku: Optional[str] = None
    images: List[Dict[str, Any]]


class ImageZipBatchIn(BaseModel):
    """产品列表勾选多个 SKU → 一次打一个图包(每个 SKU 一个文件夹)。

    ★ 图片清单由**服务端**按 SKU 查权威表取,不让前端传:列表页卡片上只有一张缩略图,
      没有完整清单;让前端先逐个拉详情既慢又容易漏图。
    """
    skus: List[str]




class ListingSourceQuery(BaseModel):
    """GET /listing-source 请求(query params)"""
    sku: str
    shopId: int


class ListingDraftOut(BaseModel):
    """三源合并产物 — 供前端表单 prefill。

    结构是嵌套字典,直接透传给前端(跟原 Node `buildDraft` 输出对齐)。
    用 Dict[str, Any] 而不是严格 schema,因为飞书字段会随业务演化。
    """
    shop: Dict[str, Any]
    source: Dict[str, Any]   
    listing: Dict[str, Any]  


class PayloadIn(BaseModel):
    """POST /payload 请求体 — 整个 draft 或仅 listing 段都行。"""
    listing: Optional[Dict[str, Any]] = None
    shop: Optional[Dict[str, Any]] = None
    source: Optional[Dict[str, Any]] = None
    
    productType: Optional[str] = None
    marketplaceId: Optional[str] = None
    title: Optional[str] = None
    bullets: Optional[List[str]] = None
    description: Optional[str] = None
    keywords: Optional[str] = None

    class Config:
        extra = "allow"  


class PayloadOut(BaseModel):
    """SP-API putListingsItem 本地预览 payload"""
    payload: Dict[str, Any]




class ProductTypeItem(BaseModel):
    name: str
    displayName: Optional[str] = None
    marketplaceIds: Optional[List[str]] = None


class ProductTypeListOut(BaseModel):
    marketplaceId: str
    productTypes: List[ProductTypeItem]
    fetchedAt: Optional[str] = None
    expiresAt: Optional[str] = None
    source: str  


class PropertyGroup(BaseModel):
    name: str
    displayName: str
    description: Optional[str] = ""
    fields: List[str] = []






class RequiredOut(BaseModel):
    productType: str
    marketplaceId: str
    required: List[str] = []
    issuesCount: int = 0
    fetchedAt: Optional[str] = None
    expiresAt: Optional[str] = None
    source: str
    error: Optional[str] = None
    
    
    rejectedValues: Dict[str, List[str]] = {}


class ValidateIn(BaseModel):
    productType: str
    marketplaceId: str
    sku: str
    shopId: Optional[int] = None
    attributes: Dict[str, Any]
    issueLocale: Optional[str] = None  
    
    
    priceUnconfirmedDefault: bool = False
    
    
    
    
    
    
    autoPriceConfirmed: bool = False
    priceCostBasis: Optional[float] = None
    
    
    
    fulfillmentIntent: Optional[str] = None
    
    
    skipMainImage: bool = False
    
    


class ListingErrorReportIn(BaseModel):
    """See the collaboration README for environment and data scope."""
    sku: str = ""
    sellerSku: str = ""
    shopId: Optional[int] = None
    shopName: str = ""
    marketplaceId: str = ""
    productType: str = ""
    stage: str = ""            
    errorText: str = ""
    issues: List[Dict[str, Any]] = []


class ValidateOut(BaseModel):
    ok: bool = False
    status: Optional[str] = None
    sku: str
    submissionId: Optional[str] = None
    issues: List[Dict[str, Any]] = []
    
    fieldIssues: Dict[str, List[Dict[str, Any]]] = {}
    mode: str = "VALIDATION_PREVIEW"
    
    sentPayload: Optional[Dict[str, Any]] = None
    
    correctedFulfillmentChannel: Optional[str] = None
    
    correctedImageLocators: Optional[Dict[str, Any]] = None
    record: Optional[Dict[str, Any]] = None


class ListingValidationLogIn(BaseModel):
    """Client-side validation failure log payload."""
    productType: str
    marketplaceId: str
    sku: str
    shopId: Optional[int] = None
    attributes: Dict[str, Any] = {}
    issues: List[Dict[str, Any]] = []
    mode: str = "LOCAL_VALIDATION"




class ArtworkRemoveIn(BaseModel):
    """美工视图「删除」(标记不作图移出队列):支持组合卡多 SKU,记录事件日志。"""
    skus: List[str]
    reason: Optional[str] = None


class ArtworkAiImageOut(BaseModel):
    role: str
    filename: str = ""
    size: int = 0
    url: str


class ArtworkAiImageSetOut(BaseModel):
    setId: int
    sku: str
    version: int = 0
    source: str = ""
    status: str = ""
    decision: str = ""
    imagesOk: int = 0
    imagesTotal: int = 0
    images: List[ArtworkAiImageOut] = Field(default_factory=list)
    createdAt: Optional[str] = None


class ArtworkWorkbenchMainImageOut(BaseModel):
    filename: str
    contentType: str
    base64: str


class ArtworkWorkbenchInputOut(BaseModel):
    sku: str
    productName: str = ""
    dimensions: str = ""
    competitorUrl: Optional[str] = None
    mainImage: Optional[ArtworkWorkbenchMainImageOut] = None


class ArtworkGroupDrawdevInputOut(BaseModel):
    sku: str
    productName: str = ""
    dimensions: str = ""
    competitorUrl: Optional[str] = None
    mainImage: Optional[ArtworkWorkbenchMainImageOut] = None
    referenceImages: List[ArtworkWorkbenchMainImageOut] = Field(default_factory=list)


class ArtworkSkuItem(BaseModel):
    model_config = {"validate_assignment": True}

    sku: str
    bizLine: str = ""
    bizLineLabel: str = ""
    designer: Optional[str] = None
    developer: Optional[str] = None
    productName: Optional[str] = None  
    mainImage: Optional[str] = None    
    fallbackImage: Optional[str] = None
    artworkImages: List[str] = Field(default_factory=list)
    aiImageSets: List[ArtworkAiImageSetOut] = Field(default_factory=list)
    supplierName: Optional[str] = None
    supplierLinks: List[Dict[str, str]] = Field(default_factory=list)
    amazonLinks: List[Dict[str, str]] = Field(default_factory=list)
    competitorAsin: Optional[str] = None
    purchaseNotes: Optional[str] = None  
    materialMismatch: bool = False       
    artworkNote: Optional[str] = None    
    imageLanguage: Optional[str] = None  
    dueAt: Optional[str] = None      
    priority: Optional[str] = None   
    noteImages: List[str] = Field(default_factory=list)  
    isComboFamily: bool = False  
    assignedAt: Optional[str] = None
    reassignedBy: Optional[str] = None
    previousDesigner: Optional[str] = None
    reassignedAt: Optional[str] = None
    reassignmentReason: Optional[str] = None
    createdAt: Optional[str] = None  
    imageStatus: Optional[str] = None
    reviewStatus: Optional[str] = None
    reviewId: Optional[int] = None
    reviewSku: Optional[str] = None
    copyStatus: Optional[str] = None
    imageUploadedAt: Optional[str] = None
    revisedAt: Optional[str] = None  
    imageCompletedSets: float = 0  
    artworkRequiredSets: float = 1
    artworkWorkload: Optional[Dict[str, Any]] = None
    artworkImageSets: float = 0
    isRevisionPending: bool = False
    pendingSets: float = 0
    recordId: Optional[str] = None
    
    isDone: bool = False  
    doneReason: str = ""  
    
    familySkuCount: int = 1
    familyMembers: List[Dict[str, Any]] = Field(default_factory=list)  
    arrived: bool = False  
    schedTier: int = 3     
    groupId: Optional[int] = None
    taskId: Optional[str] = None
    taskType: str = "single"
    taskLabel: str = ""


class ArtworkSkuListOut(BaseModel):
    items: List[ArtworkSkuItem]
    total: int
    page: int
    pageSize: int
    businessLine: str = ""
    totalPages: int = 1  
    statusCounts: Dict[str, int] = Field(default_factory=dict)
    
    
    
    statusSets: Dict[str, float] = Field(default_factory=dict)





class ArtworkRequiredIn(BaseModel):
    sku: str
    deliverableType: Optional[Literal["standard", "aplus", "premium_aplus"]] = None
    status: Any = None  
    sets: Optional[float] = None
    imageSets: Optional[float] = None
    artworkImageSets: Optional[float] = None
    note: Optional[str] = None  
    language: Optional[str] = None  


class ArtworkRequiredOut(BaseModel):
    ok: bool
    artworkWorkload: Optional[Dict[str, Any]] = None
    sku: str
    artworkRequired: Optional[int] = None
    artworkRequiredSets: Optional[float] = None
    status: str  
    imageCompletedSets: float = 0
    artworkImageSets: float = 0
    
    cascadedSkus: List[str] = Field(default_factory=list)


class ArtworkRequiredBatchIn(BaseModel):
    skus: List[str]
    deliverableType: Optional[Literal["standard", "aplus", "premium_aplus"]] = None
    status: Any = None
    sets: Optional[float] = None
    imageSets: Optional[float] = None
    artworkImageSets: Optional[float] = None
    note: Optional[str] = None  
    language: Optional[str] = None  


class ArtworkRequiredBatchOut(BaseModel):
    ok: bool
    items: List[Dict[str, Any]] = Field(default_factory=list)
    requested: int
    updated: int
    missing: List[str] = []
    blocked: List[str] = []  
    artworkRequired: Optional[int] = None
    artworkRequiredSets: Optional[float] = None
    status: str
    imageCompletedSets: float = 0
    artworkImageSets: float = 0
    cascadedSkus: List[str] = Field(default_factory=list)


class ArtworkGroupWriteIn(BaseModel):
    groupType: str
    deliverableType: Optional[Literal["standard", "aplus", "premium_aplus"]] = None
    requiredSets: Optional[float] = Field(default=None, ge=0.25, le=99, multiple_of=0.25)
    skus: List[str]
    memberSets: Optional[Dict[str, Annotated[
        float, Field(ge=0.25, le=99, multiple_of=0.25, strict=True, allow_inf_nan=False)
    ]]] = None
    note: Optional[str] = None


class ArtworkDeliveryDeadlineIn(BaseModel):
    model_config = {"extra": "forbid"}
    sku: Optional[str] = Field(default=None, min_length=1, max_length=100)
    skus: List[str] = Field(default_factory=list, max_length=100)
    groupId: Optional[int] = Field(default=None, gt=0)
    dueAt: str = Field(max_length=64)

    @model_validator(mode="after")
    def one_target(self):
        if sum(bool(x) for x in (self.sku, self.skus, self.groupId)) != 1:
            raise ValueError("请提供sku、skus或groupId其中一项")
        return self


class ArtworkGroupOut(BaseModel):
    model_config = {"extra": "allow"}

    id: int
    groupId: int
    groupType: str
    groupLabel: str
    requiredSets: float
    designer: Optional[str] = None
    taskStatus: str = "unassigned"
    completedSets: float = 0
    images: List[str] = Field(default_factory=list)
    note: Optional[str] = None
    status: str = "active"
    members: List[Dict[str, Any]] = Field(default_factory=list)
    skus: List[str] = Field(default_factory=list)
    skuCount: int = 0
    syncedFamilySkus: List[str] = Field(default_factory=list)


class ArtworkGroupListOut(BaseModel):
    items: List[ArtworkGroupOut] = Field(default_factory=list)
    total: int = 0


class FeishuBatchIn(BaseModel):
    skus: List[str]


class FeishuBatchOut(BaseModel):
    items: Dict[str, Dict[str, Any]]  
    missing: List[str] = []




class HealthOut(BaseModel):
    ok: bool
    mysql: bool
    version: str = "0.1.0"


class CategoryItem(BaseModel):
    """Amazon 种子分类(config_data/amazon_categories.json)"""
    name: str
    displayName: Optional[str] = None
    marketplaceIds: Optional[List[str]] = None
    keywords: Optional[List[str]] = None


class CategoriesOut(BaseModel):
    """Amazon 种子类目 — 原 Node 直接 dump `config/amazon-categories.json`(dict 形式)。

    前端 app.js 用 `cat.categories || {}` 当 dict 用,不是 list。
    """
    ok: bool
    categories: Dict[str, Any] = {}


class ShopBrandItem(BaseModel):
    brand: str
    count: int


class ShopBrandsOut(BaseModel):
    """店铺历史品牌 — 原 Node `{ok, sid, brands: [{brand, count}]}`"""
    ok: bool = True
    sid: int
    brands: List[ShopBrandItem]


class NamesOut(BaseModel):
    """去重的姓名列表(开发员)"""
    items: List[str]


class ArtworkDesignerNameItem(BaseModel):
    """See the collaboration README for environment and data scope."""
    name: str
    displayName: Optional[str] = None
    count: int = 0
    role: Optional[str] = None  


class ArtworkDesignerNamesOut(BaseModel):
    """GET /artwork-designers 响应 — `{items: [{name, count, role?}]}`"""
    items: List[ArtworkDesignerNameItem] = []
    designerBusinessLines: Dict[str, str] = Field(default_factory=dict)
    allowedBusinessLines: List[str] = Field(default_factory=list)
    defaultBusinessLine: str = "puhuo"
    defaultIdentity: Optional[str] = None
    dispatchLeaderName: Optional[str] = None
    canManageSets: bool = False
    canReviewArtwork: bool = False






class ListingRecordOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    model_config = {"extra": "allow"}

    id: int
    shopId: Optional[int] = None
    sid: Optional[Any] = None  
    shopName: Optional[str] = None
    marketplaceId: str
    sellerId: str
    sku: str
    productType: Optional[str] = None
    asin: Optional[str] = None
    latestStatus: Optional[str] = None
    submissionId: Optional[str] = None
    ok: bool = False
    issues: List[Dict[str, Any]] = []
    attributes: Optional[Dict[str, Any]] = None
    payload: Optional[Dict[str, Any]] = None
    response: Optional[Dict[str, Any]] = None
    productDetail: Optional[Dict[str, Any]] = None
    lastOperation: Optional[str] = None
    submittedAt: Optional[str] = None
    lastCheckedAt: Optional[str] = None
    createdAt: Optional[str] = None
    updatedAt: Optional[str] = None


class ListingRecordsOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    ok: bool = True
    records: List[ListingRecordOut] = []


class ListingSubmissionEventOut(BaseModel):
    """amazon_listing_submission_events 一行 — publicListingEvent (server.js:367) shape。"""
    model_config = {"extra": "allow"}

    id: int
    recordId: Optional[int] = None
    shopId: Optional[int] = None
    sid: Optional[Any] = None
    shopName: Optional[str] = None
    marketplaceId: str
    sellerId: str
    sku: str
    productType: Optional[str] = None
    asin: Optional[str] = None
    status: Optional[str] = None
    submissionId: Optional[str] = None
    operation: str
    ok: bool = False
    issues: List[Dict[str, Any]] = []
    payload: Optional[Dict[str, Any]] = None
    response: Optional[Dict[str, Any]] = None
    createdAt: Optional[str] = None


class ListingDetailOut(BaseModel):
    """GET /listing-detail 响应 — fetchListingDetailForShop (server.js:620) shape。"""
    ok: bool = True
    sku: str
    shop: Optional[Dict[str, Any]] = None
    marketplaceId: str
    sellerId: str
    amazon: Dict[str, Any]                              
    record: Optional[ListingRecordOut] = None
    history: List[ListingSubmissionEventOut] = []




ArtworkEstimateSets = Annotated[
    float, Field(ge=0.25, le=99, multiple_of=0.25, strict=True, allow_inf_nan=False)
]
ArtworkMemberEstimateSets = Annotated[
    float, Field(ge=0, le=99, multiple_of=0.25, strict=True, allow_inf_nan=False)
]


class ArtworkEstimateItem(BaseModel):
    sku: str = Field(default="", max_length=160)
    groupId: Optional[int] = Field(default=None, gt=0)
    sets: ArtworkEstimateSets
    memberSets: Optional[Dict[str, ArtworkMemberEstimateSets]] = None

    @model_validator(mode="after")
    def one_subject(self):
        self.sku = self.sku.strip()
        if bool(self.sku) == bool(self.groupId):
            raise ValueError("请提供一个 SKU 或一个关联组")
        return self


class ArtworkEstimateUpdateIn(ArtworkEstimateItem):
    groupType: Optional[Literal["combo", "variant", "variant_shared"]] = None
    expectedToken: str = Field(min_length=64, max_length=64)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def reason_required(self):
        self.reason = self.reason.strip()
        if not self.reason:
            raise ValueError("请填写修改套数的原因")
        return self


class ArtworkAssignIn(BaseModel):
    """See the collaboration README for environment and data scope."""
    sku: str = ""
    groupId: Optional[int] = None  
    designer: str  
    sets: Optional[ArtworkEstimateSets] = None
    memberSets: Optional[Dict[str, ArtworkMemberEstimateSets]] = None


class ArtworkDispatchIn(BaseModel):
    sku: str = Field(default="", max_length=160)
    groupId: Optional[int] = Field(default=None, gt=0)
    expectedToken: str = Field(min_length=64, max_length=64)
    reason: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def one_subject(self):
        self.sku = self.sku.strip()
        self.reason = self.reason.strip()
        if bool(self.sku) == bool(self.groupId):
            raise ValueError("请提供一个 SKU 或一个关联组")
        return self


class ArtworkReassignIn(ArtworkDispatchIn):
    designer: str = Field(min_length=2, max_length=160)


class ArtworkAssignOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    ok: bool
    sku: str
    designer: str
    productName: Optional[str] = None
    bitableUrl: Optional[str] = None
    notificationSent: Optional[bool] = None
    notificationUserId: Optional[str] = None
    notificationMessageId: Optional[str] = None
    notificationWarning: Optional[str] = None
    
    backlogWarning: Optional[str] = None
    agedBacklog: Optional[int] = None
    
    
    batchId: Optional[str] = None


class ArtworkAssignUndoIn(BaseModel):
    batchId: str


class ArtworkAssignUndoOut(BaseModel):
    ok: bool
    batchId: str
    reverted: int
    skipped: int
    items: List[dict] = []
    skippedItems: List[dict] = []
    notified: int = 0
    windowSeconds: int = 300
    
    
    groupMembersMoved: List[str] = Field(default_factory=list)


class ArtworkAssignBatchIn(BaseModel):
    """See the collaboration README for environment and data scope."""
    skus: List[str] = Field(default_factory=list)
    designer: str
    groupIds: List[int] = Field(default_factory=list)
    estimates: List[ArtworkEstimateItem] = Field(default_factory=list, max_length=500)


class _ArtworkAssignBatchFailedItem(BaseModel):
    sku: str
    error: str


class ArtworkAssignBatchOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    ok: bool
    designer: str
    requested: int
    assigned: int
    failed: int
    results: List[ArtworkAssignOut] = []
    failedItems: List[_ArtworkAssignBatchFailedItem] = []
    notificationSent: Optional[bool] = None
    notificationUserId: Optional[str] = None
    notificationMessageId: Optional[str] = None
    notificationWarning: Optional[str] = None
    backlogWarning: Optional[str] = None
    agedBacklog: Optional[int] = None


class ArtworkReturnIn(BaseModel):
    """POST /artwork-return 入参。"""
    sku: str
    reason: Optional[str] = None


class ArtworkReturnOut(BaseModel):
    """POST /artwork-return 返回。"""
    ok: bool
    sku: str
    status: str = "returned"
    previousDesigner: Optional[str] = None
    developer: Optional[str] = None
    reason: str = ""


class ArtworkAssignHistoryItem(BaseModel):
    """GET /artwork-assign-history 一行分配记录。"""
    model_config = {"extra": "allow"}

    sku: str
    productName: Optional[str] = None
    developer: Optional[str] = None
    supplierName: Optional[str] = None
    designer: Optional[str] = None
    taskStatus: Optional[str] = None
    requiredSets: float = 1
    completedSets: float = 0
    assignedAt: Optional[str] = None
    updatedAt: Optional[str] = None
    lastEventAt: Optional[str] = None
    lastEventActor: Optional[str] = None
    lastEventTitle: Optional[str] = None
    lastEventDetail: Dict[str, Any] = {}
    assignmentCount: int = 0


class ArtworkAssignHistoryOut(BaseModel):
    """GET /artwork-assign-history 返回。"""
    businessLine: str = ""
    items: List[ArtworkAssignHistoryItem] = []
    total: int = 0
    page: int = 1
    pageSize: int = 20
    totalPages: int = 1




class _ArtworkUnassignedItem(BaseModel):
    """See the collaboration README for environment and data scope."""
    model_config = {"extra": "allow"}

    sku: str
    recordId: Optional[str] = None
    developer: str = "-"
    group: str = "未分组"
    productName: str = ""
    supplierName: str = ""
    productImage: Optional[str] = None
    mainImage: Optional[str] = None
    artworkMainImage: Optional[str] = None
    artworkImages: List[str] = []
    fallbackImage: Optional[str] = None
    imageUploadedAt: Optional[str] = None
    imageCompletedSets: float = 0
    artworkRequiredSets: float = 1
    artworkWorkload: Optional[Dict[str, Any]] = None
    artworkImageSets: float = 0
    isCombo: bool = False
    dueAt: Optional[str] = None


class _ArtworkAssignmentTask(BaseModel):
    """See the collaboration README for environment and data scope."""
    model_config = {"extra": "allow"}

    developer: str = "-"
    group: str = "未分组"
    skuCount: int
    members: List[_ArtworkUnassignedItem]
    groupNote: Optional[str] = None
    dueAt: Optional[str] = None  


class _ArtworkStatGroupItem(BaseModel):
    group: str
    sets: float = 0
    skuCount: int = 0


class _ArtworkStatDesignerItem(BaseModel):
    designer: str
    group: str = "未分组"
    sets: float = 0
    skuCount: int = 0


class _ArtworkDesignerLoad(BaseModel):
    """designers 列表每项 — 名字 + 负载。"""
    model_config = {"extra": "allow"}

    name: str
    count: int = 0  
    assignedTotal: int = 0
    inHand: int = 0
    monthSets: float = 0
    monthSkus: int = 0


class _ArtworkAssignmentDesigner(BaseModel):
    name: str
    displayName: Optional[str] = None
    businessLine: str = "puhuo"


class _ArtworkFilterGroupOption(BaseModel):
    name: str
    count: int


class _ArtworkFilterDeveloperOption(BaseModel):
    name: str
    group: str = "未分组"
    count: int


class _ArtworkFilterOptions(BaseModel):
    groups: List[_ArtworkFilterGroupOption] = []
    developers: List[_ArtworkFilterDeveloperOption] = []


class _ArtworkActiveFilters(BaseModel):
    group: str = ""
    developer: str = ""
    businessLine: str = ""


class _ArtworkStatsBlock(BaseModel):
    totalSets: float = 0
    totalSkus: int = 0
    byGroup: List[_ArtworkStatGroupItem] = []
    byDesigner: List[_ArtworkStatDesignerItem] = []


class ArtworkManagerOut(BaseModel):
    """See the collaboration README for environment and data scope."""
    model_config = {"extra": "allow"}

    month: str  
    businessLine: str = ""
    unassigned: List[_ArtworkAssignmentTask]
    unassignedTotal: int = 0                
    unassignedTaskTotal: int = 0            
    unassignedTotalPages: int = 1
    currentPage: int = 1
    limit: int = 30
    sort: str = "newest"
    activeFilters: _ArtworkActiveFilters = _ArtworkActiveFilters()
    filterOptions: _ArtworkFilterOptions = _ArtworkFilterOptions()
    designers: List[_ArtworkDesignerLoad] = []
    assignmentDesigners: List[_ArtworkAssignmentDesigner] = Field(default_factory=list)
    stats: _ArtworkStatsBlock = _ArtworkStatsBlock()


class ArtworkDesignerCompletionItem(BaseModel):
    """GET /artwork-designer-completions 明细项。"""
    model_config = {"extra": "allow"}

    sku: str
    productName: str = ""
    developer: str = "-"
    supplierName: str = ""
    mainImage: Optional[str] = None
    completedAt: Optional[str] = None
    completedSets: float = 1
    artworkImageCount: int = 0
    
    isComboGroup: bool = False
    comboSkuCount: int = 1
    memberSkus: List[str] = []


class ArtworkDesignerCompletionsOut(BaseModel):
    """GET /artwork-designer-completions 响应。"""
    model_config = {"extra": "allow"}

    designer: str
    businessLine: str = ""
    displayName: str
    period: str
    startDate: str
    endDate: str
    items: List[ArtworkDesignerCompletionItem] = []
    total: int = 0
    totalSets: float = 0
    page: int = 1
    limit: int = 100
    totalPages: int = 1




class ComboPersonaCount(BaseModel):
    model_config = {"extra": "allow"}

    persona: Optional[str] = None
    count: int = 0


class ComboStats(BaseModel):
    model_config = {"extra": "allow"}

    total: int = 0
    avgPrice: Optional[float] = None
    avgCost: Optional[float] = None


class ComboProductResponse(BaseModel):
    """GET /sourcing/combo-products 响应 —— combo_products.query_combos 的返回结构。

    items 为组合产品行(字段随 Excel 导入演进,含 relatedness/relatednessLabel 关联度等
    动态字段),故 extra=allow 透传,不强约束逐字段。"""
    model_config = {"extra": "allow"}

    ok: bool = True
    items: List[Dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 60
    personas: List[ComboPersonaCount] = Field(default_factory=list)
    stats: Optional[ComboStats] = None


class ArtworkQuotaUpsertIn(BaseModel):
    """POST /artwork-quota 手填一行(月 × 美工)。数值字段容忍 数字/字符串/空,
    归一在 service 层(aq.upsert_row)。extra=allow 兼容前端多带的字段。"""
    model_config = {"extra": "allow"}

    month: str = ""
    designer: str = ""
    targetText: Optional[str] = None
    completed: Any = None
    optimized: Any = None
    dnPuhuo: Any = None
    dnAplus: Any = None
    multiPlatform: Any = None
    standardText: Optional[str] = None
    remark: Optional[str] = None


class ArtworkDispatchRosterIn(BaseModel):
    """加一条派单代理。生效期必填 —— 无期限授权就是另一个 admin。"""
    name: str
    fromDt: datetime
    toDt: datetime
    note: Optional[str] = None


class ArtworkDispatchRosterRevokeIn(BaseModel):
    id: int
