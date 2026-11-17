"""文档中心 — 公司级飞书云文档链接目录(单表)。

一个共享库:admin 收录,登录用户只读。可见性走工具菜单 ACL(工具级一刀切),
本表不带文档/分类级 ACL。详见 docs/modules/documents.md。
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    title = Column(String(200), nullable=False)  
    url = Column(String(1000), nullable=False)  
    
    doc_type = Column(String(20), nullable=False, server_default="link")
    category = Column(String(80), nullable=False, server_default="未分类")  
    description = Column(Text, nullable=True)
    sort = Column(Integer, nullable=False, default=0)  
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("idx_documents_category", "category"),
        Index("idx_documents_sort", "sort", "id"),
    )


class WorkflowNode(Base):
    __tablename__ = "workflow_nodes"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    slug = Column(String(80), nullable=False, unique=True, index=True)
    guide_type = Column(String(20), nullable=False, default="ops", index=True)
    title = Column(String(120), nullable=False)
    summary = Column(String(300), nullable=False, default="")
    stage = Column(String(40), nullable=False, default="")
    owner_roles = Column(JSON, nullable=False, default=list)
    systems = Column(JSON, nullable=False, default=list)
    manual_action = Column(Text, nullable=False, default="")
    automation_action = Column(Text, nullable=False, default="")
    inputs = Column(Text, nullable=False, default="")
    outputs = Column(Text, nullable=False, default="")
    pitfalls = Column(Text, nullable=False, default="")
    content_markdown = Column(Text, nullable=False, default="")
    sort = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    links = relationship(
        "WorkflowNodeLink",
        back_populates="node",
        cascade="all, delete-orphan",
        order_by="WorkflowNodeLink.sort.asc(), WorkflowNodeLink.id.asc()",
    )
    document_links = relationship(
        "WorkflowNodeDocument",
        back_populates="node",
        cascade="all, delete-orphan",
        order_by="WorkflowNodeDocument.sort.asc(), WorkflowNodeDocument.id.asc()",
    )

    __table_args__ = (
        Index("idx_workflow_nodes_active_sort", "is_active", "sort", "id"),
        Index("idx_workflow_nodes_guide_active_sort", "guide_type", "is_active", "sort", "id"),
    )


class WorkflowNodeLink(Base):
    __tablename__ = "workflow_node_links"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    node_id = Column(
        Integer,
        ForeignKey("workflow_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label = Column(String(120), nullable=False)
    url = Column(String(1000), nullable=False)
    link_type = Column(String(40), nullable=False, default="external")
    description = Column(Text, nullable=True)
    sort = Column(Integer, nullable=False, default=0)
    is_primary = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    node = relationship("WorkflowNode", back_populates="links")


class WorkflowNodeDocument(Base):
    __tablename__ = "workflow_node_documents"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    node_id = Column(
        Integer,
        ForeignKey("workflow_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_id = Column(
        Integer,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sort = Column(Integer, nullable=False, default=0)

    node = relationship("WorkflowNode", back_populates="document_links")
    document = relationship("Document")

    __table_args__ = (
        UniqueConstraint("node_id", "document_id", name="uq_workflow_node_document"),
        Index("idx_workflow_node_documents_node_sort", "node_id", "sort", "id"),
    )


class TrainingPath(Base):
    __tablename__ = "training_paths"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    slug = Column(String(80), nullable=False, unique=True, index=True)
    title = Column(String(120), nullable=False)
    role = Column(String(80), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    sort = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    steps = relationship(
        "TrainingPathStep",
        back_populates="path",
        cascade="all, delete-orphan",
        order_by="TrainingPathStep.sort.asc(), TrainingPathStep.id.asc()",
    )

    __table_args__ = (
        Index("idx_training_paths_active_sort", "is_active", "sort", "id"),
    )


class TrainingPathStep(Base):
    __tablename__ = "training_path_steps"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    path_id = Column(
        Integer,
        ForeignKey("training_paths.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id = Column(
        Integer,
        ForeignKey("workflow_nodes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    title_override = Column(String(120), nullable=True)
    training_note = Column(Text, nullable=False, default="")
    sort = Column(Integer, nullable=False, default=0)

    path = relationship("TrainingPath", back_populates="steps")
    node = relationship("WorkflowNode")

    __table_args__ = (
        Index("idx_training_path_steps_path_sort", "path_id", "sort", "id"),
    )
