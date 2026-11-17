"""Private artwork requirement files in the Portal database, separate from images."""
from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGBLOB

from database import Base


class ArtworkNoteFile(Base):
    __tablename__ = "listing_artwork_note_files"
    __table_args__ = (UniqueConstraint("sku", "sha256", name="uq_artwork_note_file_content"),)

    id = Column(Integer, primary_key=True)
    sku = Column(String(100), nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    content = Column(LargeBinary().with_variant(LONGBLOB(), "mysql"), nullable=False)
    uploaded_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class ArtworkGroupNoteFile(Base):
    __tablename__ = "listing_artwork_group_note_files"
    __table_args__ = (UniqueConstraint("group_id", "sha256", name="uq_artwork_group_note_content"),)

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    content = Column(LargeBinary().with_variant(LONGBLOB(), "mysql"), nullable=False)
    uploaded_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
