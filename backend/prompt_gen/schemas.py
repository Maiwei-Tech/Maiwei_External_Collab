"""See the collaboration README for environment and data scope."""
import base64
import binascii
from typing import Any, ClassVar, Dict, List, Literal, Optional
from datetime import datetime
from pydantic import BaseModel, Field, field_validator, model_validator


class ImagePayload(BaseModel):
    base64: str = Field(..., description="原始字节 base64,不要 data: 前缀")
    filename: str = Field(..., min_length=1, max_length=200)

    @field_validator("filename")
    @classmethod
    def _no_path_chars(cls, v: str) -> str:
        bad = ["/", "\\", "..", "\x00"]
        for ch in bad:
            if ch in v:
                raise ValueError(f"filename 不得包含 {ch!r}")
        return v


class DrawDevImagePayload(ImagePayload):
    """套图直出输入图。slot/hint 只给 draw-dev 第二步生图与历史审计使用。"""
    MAX_BYTES: ClassVar[int] = 5 * 1024 * 1024
    MAX_BASE64_CHARS: ClassVar[int] = ((MAX_BYTES + 2) // 3) * 4

    base64: str = Field(
        ...,
        min_length=4,
        max_length=MAX_BASE64_CHARS,
        description="原始图片字节 base64，单图最大 5 MB，不含 data: 前缀",
    )
    slot: str = Field(default="", max_length=64)
    hint: str = Field(default="", max_length=500)

    @field_validator("base64")
    @classmethod
    def _valid_image_base64(cls, value: str) -> str:
        clean = value.strip()
        try:
            raw = base64.b64decode(clean, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("图片不是有效的 base64 数据") from exc
        if not raw:
            raise ValueError("图片内容不能为空")
        if len(raw) > cls.MAX_BYTES:
            raise ValueError("单张图片不能超过 5 MB")
        return clean


class AnalyzeRequest(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=200)
    image: ImagePayload






class Angle(BaseModel):
    """单个视角元数据(由上游 LLM 从 20 个 canonical 池或自编挑出来的)。

    EN/CN 双轨:
      - label / description 是英文,内部喂给 writer LLM
      - label_cn / description_cn 是同源中文,前端直接展示
      - rationale 本来就是中文(1 句话解释为什么这个产品需要这张图)
    """
    key: str               
    label: str             
    label_cn: str = ""     
    description: str       
    description_cn: str = ""  
    rationale: str         
    source: str = "canonical"  


class ImagePromptResult(BaseModel):
    """单段 GPT Image 2 prompt 结果(对应一个 angle)。

    prompt 是英文(喂给 GPT Image 2 用),prompt_cn 是同源中文译版
    (writer LLM 一次性产出 {"en":..., "zh":...},不是机翻;给中文用户展示用)。
    """
    key: str
    ok: bool = True
    prompt: str = ""       
    prompt_cn: str = ""    
    error: Optional[str] = None






class HistoryRow(BaseModel):
    """单条历史 — 列表 / 详情 / analyze 完成事件都用这个。"""
    id: int
    uploader_id: int
    uploader_name: str
    product_name: str
    image_filename: str
    image_size_bytes: int
    analysis_cn: str
    analysis_en: str

    
    angles: List[Angle] = []
    prompts: List[ImagePromptResult] = []

    
    nano_banana_prompt: str = ""
    is_legacy: bool = False  

    warnings: List[str] = []
    latency_ms: int
    created_at: datetime

    class Config:
        from_attributes = True


class HistoryListResponse(BaseModel):
    items: List[HistoryRow]
    total: int
    limit: int
    offset: int


class ErrorResponse(BaseModel):
    ok: bool = False
    error_type: str
    message: str
    errors: Optional[List[str]] = None






class RegenerateAngle(BaseModel):
    """跟 Angle 结构对齐, 但允许多余字段(label_cn / description_cn / prompt /
    prompt_cn / ok 等) — 文档明示前端可以原样 round-trip /analyze 给的整段。

    extra='ignore' 让前端不用 strip 字段,后端按需挑必填的转发给上游。
    """
    key: str = Field(min_length=1, max_length=30)
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    rationale: str = Field(min_length=1, max_length=300)
    source: Optional[Literal["canonical", "custom"]] = "canonical"

    model_config = {"extra": "ignore"}


class RegenerateRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=200)
    analysis_cn: str = Field(min_length=1, max_length=5000)
    angle: RegenerateAngle
    hint: Optional[str] = Field(default=None, max_length=200)


class RegenerateResponse(BaseModel):
    ok: bool
    key: str
    prompt: str = ""
    prompt_cn: str = ""
    warnings: List[str] = []











class AnalyzeDevRequest(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=200)
    dimensions: str = Field(
        ..., min_length=1, max_length=500,
        description="产品尺寸,自由文本(如 长 50cm 宽 25cm 高 30cm)",
    )
    image: ImagePayload
    competitor_url: Optional[str] = Field(
        default=None, max_length=2000,
        description="竞品 Amazon 链接或 ASIN,可选;抓取失败不阻断主流程",
    )







class MegaPromptMetadata(BaseModel):
    """composer 选定的风格锚点(全英文)。"""
    palette_hint: str = ""
    lighting_hint: str = ""
    material_hint: str = ""
    style_anchor: str = ""
    product_name_en: str = ""


class MegaHistoryRow(BaseModel):
    """单条整套出图历史 — 列表 / 详情 / analyze-dev persisted 事件共用。"""
    id: int
    uploader_id: int
    uploader_name: str
    product_name: str
    dimensions: str = ""
    image_filename: str
    image_size_bytes: int
    analysis_cn: str = ""
    analysis_en: str = ""
    megaprompt_en: str = ""
    megaprompt_cn: str = ""
    metadata: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    competitor_url: Optional[str] = None
    competitor_insights: str = ""
    competitor_insights_cn: str = ""
    latency_ms: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class MegaHistoryListResponse(BaseModel):
    items: List[MegaHistoryRow]
    total: int
    limit: int
    offset: int









class MegaRegenerateRequest(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=200)
    dimensions: str = Field(..., min_length=1, max_length=500)
    analysis_en: str = Field(
        ..., min_length=1, max_length=8000,
        description="主端点返回的 analysis_en 原样回传(英文)",
    )
    metadata: MegaPromptMetadata  
    hint: Optional[str] = Field(
        default=None, max_length=300, description="自由指令,如「更高级感、更极简」",
    )
    history_id: int = Field(..., gt=0, description="待覆盖的 mega-history 行 id")


class MegaRegenerateResponse(BaseModel):
    ok: bool = True
    megaprompt_en: str = ""
    megaprompt_cn: str = ""
    metadata: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    metadata_cn: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    warnings: List[str] = []
    history: Optional[MegaHistoryRow] = None  









class DrawDevPromptsRequest(AnalyzeDevRequest):
    """See the collaboration README for environment and data scope."""
    dimensions: str = Field(default="", max_length=500)
    image: Optional[DrawDevImagePayload] = None
    images: List[DrawDevImagePayload] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _normalize_images(self):
        imgs = list(self.images or [])
        if not imgs and self.image is not None:
            imgs = [self.image]
        if not imgs:
            raise ValueError("至少上传 1 张产品图")
        self.images = imgs
        self.image = imgs[0]
        return self

    @property
    def input_images(self) -> List[DrawDevImagePayload]:
        return self.images or ([self.image] if self.image else [])


class DrawDevPromptItem(BaseModel):
    """单段角色 prompt。role 是上游的任意 variant_id 字符串(不再是固定 6 角色),prompt_en 是英文出图 prompt。

    extra='ignore' 让前端原样回传第一步给的对象(多余键如 prompt_cn 直接忽略)。
    """
    role: str = Field(..., min_length=1, max_length=64)
    prompt_en: str = Field(..., min_length=1, max_length=4000)

    model_config = {"extra": "ignore"}


class DrawDevPersistContext(BaseModel):
    """第二步落库专用回传 —— 第一步的上下文(draw /images 上游不需要,后端只用于落库)。

    前端把第一步聚合到的 analysis / metadata / 竞品洞察原样塞进来,出图成功后写进历史行。
    extra='ignore' 容错。
    """
    product_name: str = Field(default="", max_length=200)
    dimensions: str = Field(default="", max_length=500)
    analysis_en: str = Field(default="", max_length=8000)
    analysis_cn: str = Field(default="", max_length=8000)
    metadata: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    competitor_url: Optional[str] = Field(default=None, max_length=2000)
    competitor_insights: str = Field(default="", max_length=8000)
    competitor_insights_cn: str = Field(default="", max_length=8000)

    model_config = {"extra": "ignore"}


class DrawDevImagesRequest(BaseModel):
    """第二步入参 —— 产品图(可多张) + N 段(可编辑过的)prompt + 落库上下文。

    数量随上游可变(默认 9,上限对齐上游:prompts ≤12、product_images ≤8);不要写死 6。
    """
    image: Optional[DrawDevImagePayload] = None
    images: List[DrawDevImagePayload] = Field(default_factory=list, max_length=8)
    prompts: List[DrawDevPromptItem] = Field(..., min_length=1, max_length=12)
    context: DrawDevPersistContext = Field(default_factory=DrawDevPersistContext)

    @model_validator(mode="after")
    def _normalize_images(self):
        imgs = list(self.images or [])
        if not imgs and self.image is not None:
            imgs = [self.image]
        if not imgs:
            raise ValueError("至少上传 1 张产品图")
        self.images = imgs
        self.image = imgs[0]
        return self

    @property
    def input_images(self) -> List[DrawDevImagePayload]:
        return self.images or ([self.image] if self.image else [])


class DrawDevFullJobRequest(DrawDevPromptsRequest):
    """One durable request for prompts followed by image generation."""

    request_key: str = Field(..., min_length=8, max_length=64)
    engine: Literal["legacy", "vnext"] = "legacy"


class DrawDevInputImageItem(BaseModel):
    """套图直出历史里的输入图元数据。path 是 backend 内部相对路径。"""
    slot: str = ""
    filename: str = ""
    path: str = ""
    size: int = 0
    hint: str = ""


class DrawDevInputSnapshot(BaseModel):
    """套图直出历史里的用户原始输入快照。图片本体只存落盘 path,不存 base64。"""
    product_name: str = ""
    dimensions: str = ""
    competitor_url: Optional[str] = None
    workflow: str = ""
    vnext_project_id: str = ""
    images: List[DrawDevInputImageItem] = Field(default_factory=list)


class DrawDevImageItem(BaseModel):
    """单角色产出图(出参 + 审计元数据)。"""
    role: str
    ok: bool = False
    filename: str = ""
    size: int = 0
    error: Optional[str] = None
    path: str = ""
    upstream_url: str = ""
    proxy_url: str = ""
    attempts: Optional[int] = None
    upstream_filename: str = ""
    download_error: Optional[str] = None


class DrawDevHistoryRow(BaseModel):
    """单条套图直出历史 — 列表 / 详情 / persisted 事件共用。"""
    id: int
    uploader_id: int
    uploader_name: str
    product_name: str
    dimensions: str = ""
    image_filename: str
    image_size_bytes: int
    input_images: List[DrawDevInputImageItem] = Field(default_factory=list)
    input_snapshot: DrawDevInputSnapshot = Field(default_factory=DrawDevInputSnapshot)
    analysis_cn: str = ""
    analysis_en: str = ""
    prompts: List[DrawDevPromptItem] = Field(default_factory=list)
    images: List[DrawDevImageItem] = Field(default_factory=list)
    metadata: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    competitor_url: Optional[str] = None
    competitor_insights: str = ""
    competitor_insights_cn: str = ""
    images_ok: int = 0
    images_total: int = 0
    batch_id: str = ""
    latency_ms: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class DrawDevHistoryListResponse(BaseModel):
    items: List[DrawDevHistoryRow]
    total: int
    limit: int
    offset: int


class VNextHistoryFeedbackRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=100)
    message: str = Field(..., min_length=1, max_length=8000)
    request_key: str = Field(..., min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]*$")

    @field_validator("message")
    @classmethod
    def nonempty_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("修改意见不能为空")
        return value.strip()


class VNextHistoryReviewRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=100)
    version_id: str = Field(..., min_length=1, max_length=160)
    decision: Literal["approve", "reject"]
    reason: str = Field(..., min_length=3, max_length=1000)
    request_key: str = Field(..., min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]*$")

    @field_validator("reason")
    @classmethod
    def nonempty_reason(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("审核原因至少 3 个字")
        return value.strip()









class DrawDevEditRequest(BaseModel):
    image: ImagePayload                       
    prompt: str = Field(..., min_length=1, max_length=4000)
    mask: Optional[ImagePayload] = None       
    size: Optional[str] = Field(default="1024x1024", max_length=20)
    quality: Optional[str] = Field(default="high", max_length=20)
    history_id: Optional[int] = Field(default=None, gt=0)  
    role: Optional[str] = Field(default=None, max_length=64)


class DrawDevEditResponse(BaseModel):
    ok: bool = True
    image_b64: str = ""
    role: Optional[str] = None


class DrawDevInsightsCnUpdate(BaseModel):
    """套图直出:补写滞后到的中文竞品洞察。

    前端提前出图(prompts 一到就出),metadata_cn 里的 competitor_insights_cn 可能晚于
    第二步 context 才到;出图成功后用此端点把它补写回历史行。
    """
    competitor_insights_cn: str = Field(default="", max_length=8000)


class DrawDevRegenerateRequest(BaseModel):
    """套图直出 重出 —— 改 5 风格锚点 + hint,只重跑 composer(不重跑视觉/竞品),复用同一套图。

    回传上一轮各 prompt 的 role 给 roles,上游就按品类**复用同一套**重写;不给则回退默认集。
    跟 mega-regenerate 不同:这里**不落库**(prompt 还没出图,落库发生在随后的第二步)。
    """
    product_name: str = Field(..., min_length=1, max_length=200)
    dimensions: str = Field(default="", max_length=500)  
    analysis_en: str = Field(..., min_length=1, max_length=8000, description="上一轮英文分析原样回传,不重跑视觉")
    metadata: MegaPromptMetadata  
    hint: Optional[str] = Field(default=None, max_length=300)
    roles: Optional[List[str]] = Field(default=None, max_length=12, description="上一轮各 prompt 的 role,复用同一套")


class DrawDevRegenerateResponse(BaseModel):
    ok: bool = True
    prompts: List[DrawDevPromptItem] = Field(default_factory=list)
    metadata: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    metadata_cn: MegaPromptMetadata = Field(default_factory=MegaPromptMetadata)
    warnings: List[str] = []


class PromptGenJobEnqueued(BaseModel):
    id: int
    job_type: str
    status: str
    position: int = 0


class PromptGenJobProgress(BaseModel):
    stage: str
    current: int = 0
    total: int = 0
    message: str
    updated_at: str = ""
    stage_started_at: str = ""
    observed_at: str = ""
    preview: Optional[Dict[str, Any]] = None


class PromptGenJobSummary(BaseModel):
    id: int
    job_type: str
    display_name: str = ""
    engine: Literal["legacy", "vnext"] = "legacy"
    status: str
    phase: str = ""
    outcome: str = ""
    position: int = 0
    ahead_count: int = 0
    queued_for_seconds: int = 0
    execution_elapsed_seconds: int = 0
    images_ok: int = 0
    images_total: int = 0
    result_history_id: Optional[int] = None
    error_message: str = ""
    progress: Optional[PromptGenJobProgress] = None
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    notification_read_at: Optional[datetime] = None


class PromptGenFullJobEnqueued(PromptGenJobSummary):
    created: bool = True


class PromptGenJobInputImage(BaseModel):
    slot: str = ""
    filename: str = ""
    size: int = 0
    hint: str = ""
    url: str = ""


class PromptGenJobInputSnapshot(BaseModel):
    product_name: str = ""
    dimensions: str = ""
    competitor_url: Optional[str] = None
    workflow: str = ""
    vnext_project_id: str = ""
    images: List[PromptGenJobInputImage] = Field(default_factory=list)


class PromptGenJobListResponse(BaseModel):
    items: List[PromptGenJobSummary] = Field(default_factory=list)
    total: int = 0
    active_count: int = 0
    limit: int = 20
    offset: int = 0


class PromptGenJobOut(BaseModel):
    id: int
    job_type: str
    status: str
    display_name: str = ""
    phase: str = ""
    outcome: str = ""
    position: int = 0
    ahead_count: int = 0
    events: List[Dict[str, Any]] = Field(default_factory=list)
    input_snapshot: PromptGenJobInputSnapshot = Field(default_factory=PromptGenJobInputSnapshot)
    error_message: str = ""
    progress: Optional[PromptGenJobProgress] = None
    images_ok: int = 0
    images_total: int = 0
    result_history_id: Optional[int] = None
    attempts: int = 0
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    notification_read_at: Optional[datetime] = None









class LingxingSkuItem(BaseModel):
    sku: str
    productName: str = ""
    picUrl: str = ""


class LingxingSkuSearchResponse(BaseModel):
    items: List[LingxingSkuItem] = Field(default_factory=list)


class LingxingSkuMainImage(BaseModel):
    filename: str
    contentType: str
    base64: str


class LingxingPurchaseItem(BaseModel):
    """一条采购资料。**只供人点开找素材**,不进任何出图请求体。

    `sku` 为空 = 资料属于被查的 SKU 自己;非空 = 来自该组合子件。
    组合品常常父件没资料、每个子件各有一套(颜色/规格不同),所以是列表不是单值。
    """
    sku: str = ""
    option: str = ""
    url: str = ""


class LingxingSkuInput(BaseModel):
    sku: str
    productName: str = ""
    mainImage: Optional[LingxingSkuMainImage] = None
    purchases: List[LingxingPurchaseItem] = Field(default_factory=list)


class LingxingQcImages(BaseModel):
    """领星质检图清单。

    `count` 是领星里的**总张数**,可能大于 `fileIds` —— 旧字段只暴露一张 URL、
    没有 file_id 的那些下不下来。界面要能说清「有 N 张、这儿能显示 M 张」,
    不能让人以为看到的就是全部。
    """
    fileIds: List[int] = Field(default_factory=list)
    count: int = 0
