"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import false, func

from database import Base


class AmzDailySheetShop(Base):
    __tablename__ = "amz_daily_sheet_shops"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    
    shop_name = Column(String(32), nullable=False, unique=True, index=True)
    
    operator_name = Column(String(32), nullable=False, index=True)

    
    folder_override = Column(String(255), nullable=True)
    
    local_wid = Column(String(16), nullable=False, default="15287")

    
    

    
    
    
    backfill_cols = Column(String(200), nullable=True)
    sheet_name = Column(String(64), nullable=True)
    
    
    
    file_pattern = Column(String(120), nullable=True)
    
    
    sales_scope = Column(String(16), nullable=False, default="self")
    
    zero_fill = Column(Boolean, nullable=False, default=True)

    
    
    
    earliest_run_at = Column(String(5), nullable=True)

    
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)
    remark = Column(String(200), nullable=True)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class AmzDailySheetSnapshot(Base):
    """一行 = 一个店铺某一天的取数结果。写 Excel 之前先把数落下来。

    影刀是「查一次、立刻写进 Excel」,查完即弃 —— 表里的数字写错了没法回头查当时查到的是什么。
    这里把三份取数结果先存下来:写表那一步读快照,出了问题能对着快照复盘,重跑也不用重查。

    `cangku`(本地仓 / 采购中)**不在这里** —— 它要按 Excel 里读出来的 SKU 列表查,
    取数这一步还不知道那张表里有哪些 SKU,所以留到写表时现查(见 collector.fetch_local_stock)。
    """

    __tablename__ = "amz_daily_sheet_snapshots"
    __table_args__ = (
        
        UniqueConstraint("stat_date", "shop_name", name="uq_amz_daily_sheet_snapshot"),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    
    stat_date = Column(Date, nullable=False, index=True)
    shop_name = Column(String(32), nullable=False, index=True)

    
    
    status = Column(String(16), nullable=False, default="ok")
    error = Column(String(500), nullable=True)

    
    sales_json = Column(Text, nullable=True)
    fba_json = Column(Text, nullable=True)
    grade_json = Column(Text, nullable=True)

    sales_count = Column(Integer, nullable=True)
    fba_count = Column(Integer, nullable=True)
    grade_count = Column(Integer, nullable=True)

    
    grade_snapshot_date = Column(Date, nullable=True)

    collected_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class AmzDailySheetBatch(Base):
    """持久批次；恢复只使用已登记的日期和店铺，不重新展开清单。"""

    __tablename__ = "amz_daily_sheet_batches"

    id = Column(String(36), primary_key=True)
    stat_date = Column(Date, nullable=False)
    run_day = Column(Date, nullable=False)
    shop_names_json = Column(Text, nullable=False)
    trigger = Column(String(16), nullable=False)
    write_back = Column(Boolean, nullable=False)
    status = Column(String(16), nullable=False, index=True)  
    created_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    
    timing_version = Column(Integer, nullable=False, default=1, server_default="0")


class AmzDailySheetDelivery(Base):
    """每日每店最多一次自动投递；不随重跑覆盖，发送中断不自动重试。"""

    __tablename__ = "amz_daily_sheet_deliveries"
    __table_args__ = (
        UniqueConstraint("stat_date", "shop_name", name="uq_amz_daily_sheet_delivery"),
    )

    id = Column(String(36), primary_key=True)
    run_id = Column(String(36), nullable=False, index=True)
    stat_date = Column(Date, nullable=False, index=True)
    shop_name = Column(String(32), nullable=False)
    output_path = Column(String(500), nullable=True)
    output_size = Column(BigInteger, nullable=True)
    output_mtime_ns = Column(BigInteger, nullable=True)
    status = Column(String(16), nullable=False, index=True)  
    error = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)


class AmzDailySheetRun(Base):
    """一行 = 一个店铺某一天的一次「写表」尝试。

    影刀的执行结果只在它自己的日志里,没人看得见 —— 哪个店铺没找到文件、哪个表结构变了,
    第二天也没人知道。这张表就是为了把它们摆出来。

    与 `amz_daily_sheet_snapshots` 的分工:快照记「查到了什么」,这里记「写进去没有」。
    两者刻意分开 —— 取数成功但写表失败是常态(文件被运营占用、表结构改了),
    混成一行就说不清到底哪一半出了问题。
    """

    __tablename__ = "amz_daily_sheet_runs"
    __table_args__ = (
        UniqueConstraint("stat_date", "shop_name", name="uq_amz_daily_sheet_run"),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    run_id = Column(String(36), nullable=False, index=True)
    stat_date = Column(Date, nullable=False, index=True)
    shop_name = Column(String(32), nullable=False, index=True)

    
    status = Column(String(16), nullable=False, default="ok")
    
    stage = Column(String(16), nullable=True)
    message = Column(String(500), nullable=True)

    source_path = Column(String(500), nullable=True)
    output_path = Column(String(500), nullable=True)
    
    wrote_back = Column(Boolean, nullable=False, default=False)

    counts_json = Column(Text, nullable=True)
    trigger = Column(String(16), nullable=True)      
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    
    feishu_status = Column(String(16), nullable=True)  
    feishu_error = Column(String(500), nullable=True)


class AmzDailySheetSettings(Base):
    __tablename__ = "amz_daily_sheet_settings"

    id = Column(Integer, primary_key=True)
    send_to_feishu = Column(Boolean, nullable=False, default=False)
    send_on_rest_days = Column(Boolean, nullable=False, default=False, server_default=false())
