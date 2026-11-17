from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints


class Registration(BaseModel):
    category: Literal["mixed", "women"]
    partner_id: int = Field(gt=0)
    request_id: UUID


class RegistrationState(BaseModel):
    registration_open: bool
    version: int = Field(ge=1)


class StaffSignup(BaseModel):
    role: Literal["logistics", "referee"]
    request_id: UUID
    accepted_notice: bool = Field(strict=True)


class PairingRequest(BaseModel):
    version: int = Field(ge=1)


class TournamentFinish(PairingRequest):
    women: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=3, max_length=3)
    mixed: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=3, max_length=3)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Coordination(PairingRequest):
    participating: bool = Field(strict=True)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


Score = Annotated[int, Field(strict=True, ge=0, le=30)]


class ResultSubmission(BaseModel):
    version: int = Field(ge=1)
    scores: list[tuple[Score, Score]] = Field(default_factory=list, max_length=5)
    forfeit_winner_id: int | None = Field(default=None, gt=0)
    note: str = Field(default="", max_length=500)


class MatchStart(BaseModel):
    version: int = Field(ge=1)
    court: int = Field(strict=True, ge=1, le=4)


class DrawAssignment(BaseModel):
    team_id: int = Field(strict=True, gt=0)
    slot: str = Field(pattern=r"^[A-J][1-3]$")


class DrawPublication(PairingRequest):
    mode: Literal["manual", "random"]
    assignments: list[DrawAssignment] = Field(default_factory=list, max_length=30)


class GroupTieBreak(PairingRequest):
    team_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=2, max_length=6)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class GuestTeam(PairingRequest):
    employee_id: int = Field(strict=True, gt=0)
    guest_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    request_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
