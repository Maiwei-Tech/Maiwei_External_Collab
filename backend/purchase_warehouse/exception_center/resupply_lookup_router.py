"""Minimal read-only warehouse logistics search; permissions stay in the query."""
from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import get_current_active_user
from database import get_db
from .resupply_lookup import lookup

router = APIRouter()


@router.get("/resupply-lookup")
def resupply_lookup(q: str = Query(min_length=1, max_length=512), limit: int = Query(20, ge=1, le=100),
                    offset: int = Query(0, ge=0, le=10000), db=Depends(get_db), user=Depends(get_current_active_user)):
    try:
        return lookup(db, q, user, limit=limit, offset=offset)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
