from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import deferred, relationship
from sqlalchemy.sql import func

from database import Base


SUGGESTION_STATUSES = ("待处理", "已查看", "已采纳", "已关闭")


class Suggestion(Base):
    """匿名建议(全员公开看板)。

    匿名不变量 —— 对应用户「完全匿名,不存任何身份」的硬要求:
      - 本表**不含任何提交人身份字段**:没有 user_id / username / full_name,
        也不存 IP。连「占位」都不留(比 product_ops 的 uploader_id=0 更进一步)。
      - 提交端点用 get_current_active_user 仅做「公司内部已登录」准入,拿到的 User
        对象绝不写库。
      - 访问日志对 `POST /api/suggestions*` 抹掉 `user=` 字段
        (见 log_viewer/middleware.py),防止管理员凭日志时间戳反推匿名作者
        —— 管理员正是本看板的主要读者,这一步是匿名真正成立的前提。
        🔴 这条是**前缀匹配**,所以图片附件的上传口也必须叫
        `POST /api/suggestions/...`。换前缀(`/api/uploads`)或换方法
        (PUT/PATCH)都不会被抹,会在 app.log 里留下一行 `user=<提交人id>`,
        而数据库所有列**依然干干净净** —— 这是最隐蔽的破法。

    点赞为防重复走前端 localStorage 软去重(同样不记录投票人身份);
    `admin_reply` 是管理员公开回复,随建议一起展示给所有人。
    """

    __tablename__ = "suggestions"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    category = Column(String(40), nullable=True)  
    content = Column(Text, nullable=False)  
    status = Column(String(20), nullable=False, default="待处理", server_default="待处理")
    upvotes = Column(Integer, nullable=False, default=0, server_default="0")
    admin_reply = Column(Text, nullable=True)  
    replied_at = Column(DateTime, nullable=True)  
    created_at = Column(
        DateTime, nullable=False, server_default=func.now(), index=True
    )
    updated_at = Column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    
    
    
    attachments = relationship(
        "SuggestionAttachment",
        back_populates="suggestion",
        order_by="SuggestionAttachment.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class SuggestionAttachment(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "suggestion_attachments"

    
    
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    suggestion_id = Column(
        Integer,
        ForeignKey("suggestions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position = Column(Integer, nullable=False, default=1, server_default="1")
    content = deferred(Column(LargeBinary, nullable=False))  
    thumb = deferred(Column(LargeBinary, nullable=False))  
    width = Column(Integer, nullable=False)
    height = Column(Integer, nullable=False)
    size = Column(Integer, nullable=False)  
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    suggestion = relationship("Suggestion", back_populates="attachments")
