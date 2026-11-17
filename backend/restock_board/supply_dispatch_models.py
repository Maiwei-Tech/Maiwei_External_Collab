"""One durable submission per generator ticket; no startup DDL."""
from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String
from database import Base


class RestockDispatch(Base):
    __tablename__ = "restock_track_dispatches"
    ticket_id = Column(BigInteger, primary_key=True, autoincrement=False)
    request_id = Column(String(36), nullable=False, unique=True)
    owner_id = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    payload = Column(JSON, nullable=False)
    result = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, nullable=False)
    __mapper_args__ = {"version_id_col": version}
