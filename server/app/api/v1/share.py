"""分享行程：免登录只读快照（设计文档 §11.5 / §7.3）。

快照化：返回生成时的 plan_json，不随原行程修改而变（除非用户点"更新分享"）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import ApiError
from app.models import Itinerary
from app.services import itinerary as svc

router = APIRouter(tags=["itineraries"])


@router.get("/share/{token}")
def get_shared(token: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    it = db.query(Itinerary).filter(Itinerary.share_token == token).first()
    if it is None:
        raise ApiError("NOT_FOUND", "分享链接不存在或已失效")
    return svc.to_detail(it)
