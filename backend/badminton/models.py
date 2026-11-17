from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint

from database import Base


class Tournament(Base):
    __tablename__ = "badminton_tournaments"
    id = Column(Integer, primary_key=True)
    title = Column(String(100), nullable=False)
    registration_open = Column(Boolean, nullable=False, default=True)
    version = Column(Integer, nullable=False, default=1)
    male_user_ids = Column(JSON, nullable=False)
    unmatched_male_names = Column(JSON, nullable=False)
    created_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class Team(Base):
    __tablename__ = "badminton_teams"
    id = Column(Integer, primary_key=True)
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), nullable=False, index=True)
    category = Column(String(16), nullable=False)
    members = Column(JSON, nullable=False)
    created_by = Column(Integer, nullable=False)
    request_id = Column(String(36), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    cancelled_at = Column(DateTime)
    cancelled_by = Column(Integer)


class Entry(Base):
    __tablename__ = "badminton_entries"
    __table_args__ = (UniqueConstraint("tournament_id", "user_id", name="uq_badminton_participant"),)
    id = Column(Integer, primary_key=True)
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), nullable=False)
    team_id = Column(Integer, ForeignKey("badminton_teams.id"), nullable=False, index=True)
    user_id = Column(Integer, nullable=False)


class Audit(Base):
    __tablename__ = "badminton_audit"
    id = Column(Integer, primary_key=True)
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), nullable=False)
    actor_id = Column(Integer, nullable=False)
    action = Column(String(30), nullable=False)
    detail = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


TABLES = (Tournament.__table__, Team.__table__, Entry.__table__, Audit.__table__)


class Draw(Base):
    __tablename__ = "badminton_draws"
    __table_args__ = (UniqueConstraint("tournament_id", "category", name="uq_badminton_draw_category"),)
    id = Column(Integer, primary_key=True)
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), nullable=False)
    category = Column(String(16), nullable=False)
    seeds = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class MatchResult(Base):
    __tablename__ = "badminton_match_results"
    __table_args__ = (UniqueConstraint("draw_id", "node", name="uq_badminton_match_node"),)
    id = Column(Integer, primary_key=True)
    draw_id = Column(Integer, ForeignKey("badminton_draws.id"), nullable=False, index=True)
    node = Column(Integer, nullable=False)
    scores = Column(JSON, nullable=False)
    winner_id = Column(Integer, nullable=False)
    method = Column(String(16), nullable=False)
    note = Column(String(500), nullable=False, default="")
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)


BRACKET_TABLES = (Draw.__table__, MatchResult.__table__)


class CourtMatch(Base):
    __tablename__ = "badminton_court_matches"
    __table_args__ = (
        UniqueConstraint("draw_id", "node", name="uq_badminton_court_match"),
        CheckConstraint("court >= 1 AND court <= 4", name="ck_badminton_court_number"),
    )
    id = Column(Integer, primary_key=True)
    draw_id = Column(Integer, ForeignKey("badminton_draws.id"), nullable=False, index=True)
    node = Column(Integer, nullable=False)
    court = Column(Integer, nullable=False)
    team_ids = Column(JSON, nullable=False)
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime)
    started_by = Column(Integer, nullable=False)


COURT_TABLES = (CourtMatch.__table__,)


class StaffRegistration(Base):
    __tablename__ = "badminton_staff_registrations"
    __table_args__ = (
        UniqueConstraint("tournament_id", "active_user_id", name="uq_badminton_active_staff"),
        CheckConstraint("role IN ('logistics', 'referee')", name="ck_badminton_staff_role"),
    )
    id = Column(Integer, primary_key=True)
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), nullable=False)
    user_id = Column(Integer, nullable=False)
    active_user_id = Column(Integer)
    name = Column(String(200), nullable=False)
    role = Column(String(16), nullable=False)
    request_id = Column(String(36), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    cancelled_at = Column(DateTime)
    cancelled_by = Column(Integer)


STAFF_TABLES = (StaffRegistration.__table__,)


class Pairing(Base):
    __tablename__ = "badminton_pairings"
    tournament_id = Column(Integer, ForeignKey("badminton_tournaments.id"), primary_key=True)
    candidates = Column(JSON, nullable=False)
    exclusions = Column(JSON, nullable=False, default=dict)
    team_ids = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    completed_at = Column(DateTime)


PAIRING_TABLES = (Pairing.__table__,)
