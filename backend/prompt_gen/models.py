"""See the collaboration README for environment and data scope."""
from sqlalchemy import Column, BigInteger, Integer, String, Text, DateTime, Index, text
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.sql import func
from database import Base


IdType = BigInteger().with_variant(Integer, "sqlite")
JsonText = Text().with_variant(LONGTEXT, "mysql")


class PromptGenHistory(Base):
    """Prompt 生成历史。"""
    __tablename__ = "prompt_gen_history"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    uploader_id = Column(BigInteger, nullable=False, index=True)
    uploader_name = Column(String(100), nullable=False, default="")

    product_name = Column(String(200), nullable=False)
    image_filename = Column(String(200), nullable=False)
    image_path = Column(String(500), nullable=False)        
    image_size_bytes = Column(Integer, nullable=False, default=0)

    analysis_cn = Column(Text, nullable=False)
    analysis_en = Column(Text, nullable=False, default="")

    
    
    angles_json = Column(Text, nullable=False, default="[]")
    
    prompts_json = Column(Text, nullable=False, default="[]")

    
    
    nano_banana_prompt = Column(Text, nullable=False, default="")

    warnings_json = Column(Text, nullable=False, default="[]")  
    latency_ms = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_pg_uploader_created", "uploader_id", "created_at"),
    )


class PromptGenMegaHistory(Base):
    """整套出图(analyze-dev / mega prompt)历史 — 独立表,跟 PromptGenHistory 物理隔离。

    跟「分析」5 段流程不同:这里一段整合 mega prompt(粘进 ChatGPT Image 2 一次出 6 张),
    所以没有 angles/prompts/nano_banana/warnings,改存 megaprompt_en/cn + 5 字段 metadata
    + 可选竞品洞察。仅成功生成(有 megaprompt_en)才落库,失败(PROMPT_ERROR 等)不收录。

    ⚠️ `metadata` 是 declarative Base 的保留属性名,不能做列名 — 用 metadata_json 存
    {palette_hint, lighting_hint, material_hint, style_anchor, product_name_en} 的 JSON。

    ACL:team-view(同 PromptGenHistory)— 全员可读,删限本人/admin。
    """
    __tablename__ = "prompt_gen_mega_history"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    uploader_id = Column(BigInteger, nullable=False, index=True)
    uploader_name = Column(String(100), nullable=False, default="")

    product_name = Column(String(200), nullable=False)
    dimensions = Column(String(500), nullable=False, default="")  
    image_filename = Column(String(200), nullable=False)
    image_path = Column(String(500), nullable=False)              
    image_size_bytes = Column(Integer, nullable=False, default=0)

    analysis_cn = Column(Text, nullable=False, default="")
    analysis_en = Column(Text, nullable=False, default="")

    
    megaprompt_en = Column(Text, nullable=False, default="")
    megaprompt_cn = Column(Text, nullable=False, default="")

    
    metadata_json = Column(Text, nullable=False, default="{}")

    
    competitor_url = Column(String(2000), nullable=True)
    competitor_insights = Column(Text, nullable=False, default="")
    competitor_insights_cn = Column(Text, nullable=False, default="")

    latency_ms = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_pgm_uploader_created", "uploader_id", "created_at"),
    )


class PromptGenDrawDevHistory(Base):
    """套图直出(draw-dev 两步出图)历史 — 独立表,跟 analyze / mega 物理隔离。

    跟「整套出图」(mega prompt)不同:这里走 draw-dev 两步流 —— 第一步出 6 段
    独立角色 prompt(可人工编辑),第二步把 prompt + 产品图喂上游真出 6 张图。
    所以除了 mega 那套 context(analysis/metadata/竞品),还多存:
      - prompts_json:实际送第二步的 6 段(可能被编辑过)[{role, prompt_en}]
      - images_json:每角色产出 [{role, ok, path, filename, size, error}],失败角色 path 空、留 error
      - batch_id / images_ok / images_total:审计 + grid 直接显示「5/6 图」不用解析 JSON

    收录规则:第二步至少出 1 张图(images_ok>=1)才落库,镜像 mega「仅成功才收录」。

    ⚠️ `metadata` 是 declarative Base 的保留属性名,不能做列名 — 用 metadata_json 存
    {palette_hint, lighting_hint, material_hint, style_anchor, product_name_en} 的 JSON。

    ACL:team-view(同 PromptGenHistory / mega)— 全员可读,删限本人/admin。
    """
    __tablename__ = "prompt_gen_drawdev_history"

    id = Column(IdType, primary_key=True, autoincrement=True)
    source_job_id = Column(IdType, nullable=True)
    uploader_id = Column(BigInteger, nullable=False, index=True)
    uploader_name = Column(String(100), nullable=False, default="")

    product_name = Column(String(200), nullable=False)
    dimensions = Column(String(500), nullable=False, default="")  
    image_filename = Column(String(200), nullable=False)
    image_path = Column(String(500), nullable=False)              
    image_size_bytes = Column(Integer, nullable=False, default=0)
    
    
    input_images_json = Column(Text, nullable=False, default="[]")
    
    
    input_snapshot_json = Column(Text, nullable=False, default="{}")

    analysis_cn = Column(Text, nullable=False, default="")
    analysis_en = Column(Text, nullable=False, default="")

    
    metadata_json = Column(Text, nullable=False, default="{}")

    
    prompts_json = Column(Text, nullable=False, default="[]")
    
    images_json = Column(Text, nullable=False, default="[]")
    batch_id = Column(String(64), nullable=False, default="")     
    images_ok = Column(Integer, nullable=False, default=0)        
    images_total = Column(Integer, nullable=False, default=0)     

    
    competitor_url = Column(String(2000), nullable=True)
    competitor_insights = Column(Text, nullable=False, default="")
    competitor_insights_cn = Column(Text, nullable=False, default="")

    latency_ms = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_pgdd_uploader_created", "uploader_id", "created_at"),
        Index("uq_pgdd_source_job_id", "source_job_id", unique=True),
    )


class PromptGenJob(Base):
    """Database-backed queue row for long Prompt Gen tasks."""

    __tablename__ = "prompt_gen_jobs"

    id = Column(IdType, primary_key=True, autoincrement=True)
    job_type = Column(String(40), nullable=False, index=True)
    priority = Column(Integer, nullable=False, default=100, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)

    requested_by_id = Column(BigInteger, nullable=False, index=True)
    requested_by_name = Column(String(100), nullable=False, default="")
    request_key = Column(String(64), nullable=True)
    display_name = Column(String(200), nullable=False, default="")

    payload_json = Column(JsonText, nullable=False, default="{}")
    input_snapshot_json = Column(JsonText, nullable=False, default="{}")
    events_json = Column(JsonText, nullable=False, default="[]")
    error_message = Column(Text, nullable=False, default="")
    phase = Column(String(32), nullable=False, default="")
    outcome = Column(String(16), nullable=False, default="")
    images_ok = Column(Integer, nullable=False, default=0)
    images_total = Column(Integer, nullable=False, default=0)
    result_history_id = Column(IdType, nullable=True)

    lease_owner = Column(String(100), nullable=False, default="")
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    deadline_at = Column(DateTime, nullable=True, index=True)
    attempts = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    notification_read_at = Column(DateTime, nullable=True)
    dismissed_at = Column(DateTime, nullable=True, index=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index(
            "idx_prompt_gen_jobs_status_priority_created",
            "status",
            "priority",
            "created_at",
            "id",
        ),
        Index("idx_prompt_gen_jobs_user_status_created", "requested_by_id", "status", "created_at"),
        Index(
            "idx_pg_jobs_user_type_dismissed_created",
            "requested_by_id",
            "job_type",
            "dismissed_at",
            "created_at",
            "id",
        ),
        Index(
            "uq_prompt_gen_jobs_user_request_key",
            "requested_by_id",
            "request_key",
            unique=True,
        ),
    )


class PromptGenImageBedMap(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "prompt_gen_image_bed_map"

    id = Column(IdType, primary_key=True, autoincrement=True)
    local_path = Column(String(500), nullable=False)
    bed_url = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    last_error = Column(Text, nullable=True)
    size_bytes = Column(BigInteger, nullable=True)

    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("uq_prompt_gen_image_bed_map_local_path", "local_path", unique=True),
    )
