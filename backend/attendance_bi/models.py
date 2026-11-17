"""考勤只存统计必需字段，不存请假事由、位置、人脸或原始响应。"""

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, JSON, Numeric, String, UniqueConstraint

from database import Base


class AttendanceDaily(Base):
    __tablename__ = "attendance_daily"
    __table_args__ = (
        UniqueConstraint("user_id", "work_date", name="uq_attendance_daily_user_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    work_date = Column(Date, nullable=False, index=True)
    
    check_in = Column(DateTime, nullable=True)
    check_out = Column(DateTime, nullable=True)
    status = Column(String(24), nullable=False, default="unknown")
    statuses = Column(JSON, nullable=False, default=list)
    
    expected = Column(Boolean, nullable=True)
    attended = Column(Boolean, nullable=True)
    expected_punches = Column(Integer, nullable=True)
    actual_punches = Column(Integer, nullable=True)
    has_leave = Column(Boolean, nullable=False, default=False)
    
    leave_types = Column(JSON, nullable=True)
    
    late_count = Column(Integer, nullable=True)
    missing_count = Column(Integer, nullable=True)
    leave_minutes = Column(Numeric(12, 4), nullable=True)
    source = Column(String(24), nullable=False, default="feishu_it")
    source_status = Column(String(24), nullable=False, default="no_data")
    
    source_updated_at = Column(DateTime, nullable=False)


class AttendanceSyncRun(Base):
    __tablename__ = "attendance_sync_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    status = Column(String(16), nullable=False, default="running", index=True)
    user_count = Column(Integer, nullable=False, default=0)
    mapped_count = Column(Integer, nullable=False, default=0)
    row_count = Column(Integer, nullable=False, default=0)
    error_code = Column(String(80), nullable=True)


class AttendanceViewerGrant(Base):
    __tablename__ = "attendance_bi_viewer_grants"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    granted_name = Column(String(100), nullable=False)
