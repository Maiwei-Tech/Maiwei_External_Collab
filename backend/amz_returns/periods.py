"""Shop/month task inputs; all date boundaries use the destination marketplace."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator




SITES = {
    "UK": ("A1F83G8C2ARO7P", "Europe/London", "英国", "www.amazon.co.uk"),
    "AU": ("A39IBJ37TRP1C6", "Australia/Sydney", "澳洲", "www.amazon.com.au"),
    "DE": ("A1PA6795UKMFR9", "Europe/Berlin", "德国", "www.amazon.de"),
}
MARKETS = {suffix: (site[0], site[1]) for suffix, site in SITES.items()}
SITE_NAMES = "、".join(site[2] for site in SITES.values())  
SITE_SUFFIXES = "、".join(f"-{suffix}" for suffix in SITES)  
_SHOP_PATTERN = r"^[A-Z]{1,4}\d+-(" + "|".join(SITES) + r")$"


class ReturnsJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    
    
    
    
    shop: str = Field(pattern=_SHOP_PATTERN, max_length=32)
    month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    through: date | None = None
    person: str | None = Field(default=None, min_length=1, max_length=100)
    mode: Literal["preview", "send"] = "preview"
    confirm_send: bool = False

    @model_validator(mode="after")
    def sending_is_explicit(self):
        if self.mode == "send" and not self.confirm_send:
            raise ValueError("自动发送会实际发出飞书消息，需要明确确认。")
        return self

    def resolve(self, *, now: datetime | None = None) -> dict:
        marketplace_id, timezone = MARKETS[self.shop.rsplit("-", 1)[1]]
        zone = ZoneInfo(timezone)
        today = (now or datetime.now(UTC)).astimezone(zone).date()
        month = self.month or (today.replace(day=1) - timedelta(days=1)).strftime(
            "%Y-%m"
        )
        try:
            first = date.fromisoformat(month + "-01")
        except ValueError:
            raise ValueError("月份不正确，请填写类似 2026-08 的年月。") from None
        if first > today:
            raise ValueError("不能分析未来月份，请选择已经开始的月份。")
        following = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        last = self.through or (
            today - timedelta(days=1)
            if first == today.replace(day=1)
            else following - timedelta(days=1)
        )
        if not first <= last < following or last >= today:
            raise ValueError("截止日期必须在所选月份内，且最晚为站点当地的昨天。")
        partial = last < following - timedelta(days=1)
        return {
            "shop": self.shop,
            "month": month,
            "through": last.isoformat() if partial else None,
            "person": self.person,
            "mode": self.mode,
            "marketplace_id": marketplace_id,
            "timezone": timezone,
            "start": datetime.combine(first, datetime.min.time(), zone).isoformat(),
            "end_exclusive": datetime.combine(
                last + timedelta(days=1), datetime.min.time(), zone
            ).isoformat(),
        }


def names_recipient(params: dict) -> bool:
    """Whether 指定运营 decides who receives the analysis.

    Only for a preview: someone reads it, recipient included, before pressing
    send. An automatic send goes out unseen, so there a name can only confirm
    the shop directory's operator -- never redirect the message elsewhere.
    """
    return bool(params.get("person")) and params.get("mode") == "preview"


class ReturnsConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]


class ReturnsSendConfirmation(ReturnsConfirmation):
    
    
    
    acknowledge_previous_send: bool = False


class ReturnsTaskError(RuntimeError):
    """A message safe to show to operators; never wrap raw remote responses."""


class ReturnsSendUncertain(ReturnsTaskError):
    """A send might have happened. Never retry it automatically."""
