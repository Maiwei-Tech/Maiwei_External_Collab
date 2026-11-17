"""Approval platform ORM models.

Configuration tables are separated from runtime tables. Published versions keep
immutable snapshots so existing instances are not affected by later draft edits.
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
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class ApprovalGroup(Base):
    __tablename__ = "approval_groups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(80), nullable=False, unique=True)
    sort_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    templates = relationship("ApprovalTemplate", back_populates="group")


class ApprovalTemplate(Base):
    __tablename__ = "approval_templates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("approval_groups.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(120), nullable=False)
    icon = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    status = Column(String(24), nullable=False, default="draft", index=True)
    latest_version_id = Column(Integer, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    group = relationship("ApprovalGroup", back_populates="templates")
    draft = relationship(
        "ApprovalTemplateDraft",
        back_populates="template",
        cascade="all, delete-orphan",
        uselist=False,
    )
    versions = relationship(
        "ApprovalTemplateVersion",
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="ApprovalTemplateVersion.version_no",
        foreign_keys="ApprovalTemplateVersion.template_id",
    )
    admins = relationship("ApprovalTemplateAdmin", back_populates="template", cascade="all, delete-orphan")
    permissions = relationship("ApprovalTemplatePermission", back_populates="template", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_approval_template_group_status", "group_id", "status"),
    )


class ApprovalTemplateDraft(Base):
    __tablename__ = "approval_template_drafts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("approval_templates.id", ondelete="CASCADE"), nullable=False, unique=True)
    base_config = Column(JSON, nullable=False, default=dict)
    form_schema = Column(JSON, nullable=False, default=dict)
    flow_schema = Column(JSON, nullable=False, default=dict)
    settings = Column(JSON, nullable=False, default=dict)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    template = relationship("ApprovalTemplate", back_populates="draft")


class ApprovalTemplateVersion(Base):
    __tablename__ = "approval_template_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("approval_templates.id", ondelete="CASCADE"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    snapshot = Column(JSON, nullable=False, default=dict)
    snapshot_hash = Column(String(80), nullable=False)
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at = Column(DateTime, server_default=func.now())
    is_active = Column(Boolean, nullable=False, default=True)

    template = relationship(
        "ApprovalTemplate",
        back_populates="versions",
        foreign_keys=[template_id],
    )
    instances = relationship("ApprovalInstance", back_populates="version")

    __table_args__ = (
        Index("idx_approval_version_template_no", "template_id", "version_no", unique=True),
    )


class ApprovalTemplateAdmin(Base):
    __tablename__ = "approval_template_admins"

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("approval_templates.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_type = Column(String(16), nullable=False, default="flow")  

    template = relationship("ApprovalTemplate", back_populates="admins")

    __table_args__ = (
        Index("idx_approval_template_admin_unique", "template_id", "user_id", "admin_type", unique=True),
    )


class ApprovalTemplatePermission(Base):
    __tablename__ = "approval_template_permissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("approval_templates.id", ondelete="CASCADE"), nullable=False, index=True)
    scope_type = Column(String(24), nullable=False)  
    scope_ref_type = Column(String(24), nullable=False)  
    scope_ref_id = Column(Integer, nullable=True)

    template = relationship("ApprovalTemplate", back_populates="permissions")

    __table_args__ = (
        Index("idx_approval_template_permission", "template_id", "scope_type", "scope_ref_type", "scope_ref_id"),
    )


class ApprovalInstance(Base):
    __tablename__ = "approval_instances"

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("approval_templates.id", ondelete="SET NULL"), nullable=True, index=True)
    version_id = Column(Integer, ForeignKey("approval_template_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    code = Column(String(40), nullable=True, unique=True, index=True)
    title = Column(String(200), nullable=False)
    summary = Column(Text, nullable=True)
    status = Column(String(24), nullable=False, default="draft", index=True)
    initiator_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    on_behalf_of_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    form_data = Column(JSON, nullable=False, default=dict)
    version_snapshot = Column(JSON, nullable=False, default=dict)
    current_state = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    completed_at = Column(DateTime, nullable=True)

    template = relationship("ApprovalTemplate")
    version = relationship("ApprovalTemplateVersion", back_populates="instances")
    node_runs = relationship(
        "ApprovalNodeRun",
        back_populates="instance",
        cascade="all, delete-orphan",
        order_by="ApprovalNodeRun.seq, ApprovalNodeRun.id",
    )
    tasks = relationship(
        "ApprovalTask",
        back_populates="instance",
        cascade="all, delete-orphan",
        order_by="ApprovalTask.id",
    )
    comments = relationship(
        "ApprovalComment",
        back_populates="instance",
        cascade="all, delete-orphan",
        order_by="ApprovalComment.id",
    )
    audit_logs = relationship(
        "ApprovalAuditLog",
        back_populates="instance",
        cascade="all, delete-orphan",
        order_by="ApprovalAuditLog.id",
    )

    __table_args__ = (
        Index("idx_approval_instance_initiator_status", "initiator_uid", "status"),
        Index("idx_approval_instance_template_status", "template_id", "status"),
    )


class ApprovalNodeRun(Base):
    __tablename__ = "approval_node_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False, index=True)
    node_key = Column(String(80), nullable=False)
    parent_node_run_id = Column(Integer, ForeignKey("approval_node_runs.id", ondelete="SET NULL"), nullable=True)
    node_type = Column(String(24), nullable=False)
    node_name = Column(String(120), nullable=False)
    status = Column(String(24), nullable=False, default="pending", index=True)
    strategy = Column(String(24), nullable=True)
    seq = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    extra = Column("metadata", JSON, nullable=True)

    instance = relationship("ApprovalInstance", back_populates="node_runs")
    parent = relationship("ApprovalNodeRun", remote_side=[id])
    tasks = relationship(
        "ApprovalTask",
        back_populates="node_run",
        cascade="all, delete-orphan",
        order_by="ApprovalTask.seq, ApprovalTask.id",
    )

    __table_args__ = (
        Index("idx_approval_node_instance_seq", "instance_id", "seq"),
        Index("idx_approval_node_instance_key", "instance_id", "node_key"),
    )


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False, index=True)
    node_run_id = Column(Integer, ForeignKey("approval_node_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    task_type = Column(String(24), nullable=False, default="approval")
    assignee_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(24), nullable=False, default="pending", index=True)
    seq = Column(Integer, nullable=False, default=0)
    is_current = Column(Boolean, nullable=False, default=True)
    assigned_at = Column(DateTime, server_default=func.now())
    acted_at = Column(DateTime, nullable=True)
    action = Column(String(32), nullable=True)
    opinion = Column(Text, nullable=True)
    attachments = Column(JSON, nullable=True)

    instance = relationship("ApprovalInstance", back_populates="tasks")
    node_run = relationship("ApprovalNodeRun", back_populates="tasks")

    __table_args__ = (
        Index("idx_approval_task_assignee_status", "assignee_uid", "status"),
        Index("idx_approval_task_instance_status", "instance_id", "status"),
    )


class ApprovalComment(Base):
    __tablename__ = "approval_comments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False, index=True)
    author_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    text = Column(Text, nullable=True)
    attachments = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    instance = relationship("ApprovalInstance", back_populates="comments")


class ApprovalAuditLog(Base):
    __tablename__ = "approval_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False, index=True)
    node_run_id = Column(Integer, ForeignKey("approval_node_runs.id", ondelete="SET NULL"), nullable=True)
    task_id = Column(Integer, ForeignKey("approval_tasks.id", ondelete="SET NULL"), nullable=True)
    actor_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(40), nullable=False)
    before_state = Column(JSON, nullable=True)
    after_state = Column(JSON, nullable=True)
    message = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    instance = relationship("ApprovalInstance", back_populates="audit_logs")


class ApprovalDelegation(Base):
    __tablename__ = "approval_delegations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    principal_uid = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    delegate_uid = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    scope = Column(JSON, nullable=True)
    starts_at = Column(DateTime, nullable=True)
    ends_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)

    __table_args__ = (
        Index("idx_approval_delegation_active", "principal_uid", "delegate_uid", "is_active"),
    )


class ApprovalShippingLink(Base):
    __tablename__ = "approval_shipping_links"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False, unique=True)
    legacy_shipping_order_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
