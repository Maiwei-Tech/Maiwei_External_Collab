from typing import Optional

from pydantic import BaseModel


class ShippingNotification(BaseModel):
    id: int
    type: str
    title: str
    code: str = ""
    currentNode: str = ""
    creator: str = ""
    createdAt: Optional[str] = None
    status: str = ""
    description: str = ""
