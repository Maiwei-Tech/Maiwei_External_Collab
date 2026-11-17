"""Portal-only reconciliation of generator tickets; never changes generator reservations."""
from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String
from database import Base


class RestockTrackShipment(Base):
    __tablename__ = "restock_track_shipments"
    ticket_id = Column(BigInteger, primary_key=True, autoincrement=False)
    instance_code = Column(String(64), unique=True)
    ticket_hash = Column(String(64), nullable=False)
    events = Column(JSON, nullable=False)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}
