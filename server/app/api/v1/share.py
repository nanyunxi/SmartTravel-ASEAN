"""分享行程：免登录只读 + 所有者管理分享令牌（设计文档 §11.5 / §7.3）。

- GET /share/{token}：公开只读，返回该行程**当前**的 plan_json。
  注意这不是快照：行程被重排/锁定后，已分享的链接会同步变化。设计 §11.5 写的是"快照化"，
  但后端没有分享快照列，当前实现是实时联动；要停止公开，由所有者撤销（DELETE）或换发令牌（POST）。
- GET / POST / DELETE /itineraries/{id}/share：仅行程所有者（登录用户）可用。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.v1.itinerary import _load_owned
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import new_share_token
from app.models import Itinerary, User
from app.services import itinerary as svc

router = APIRouter(tags=["itineraries"])


def share_status(it: Itinerary) -> dict[str, Any]:
    """所有者视角的分享状态。share_path 为前端路由（/share/:token），由调用方拼站点Origin。"""
    token = it.share_token
    return {
        "itinerary_id": it.id,
        "shared": token is not None,
        "share_token": token,
        "share_path": f"/share/{token}" if token else None,
    }


@router.get("/share/{token}")
def get_shared(token: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    it = db.query(Itinerary).filter(Itinerary.share_token == token).first()
    if it is None:
        raise ApiError("NOT_FOUND", "分享链接不存在或已失效")
    return svc.to_detail(it)


@router.get("/itineraries/{itinerary_id}/share")
def get_share(itinerary_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    return share_status(it)


@router.post("/itineraries/{itinerary_id}/share")
def update_share(itinerary_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    """更新分享令牌：换发新 token，旧链接立即 404（尚未分享过的行程在此创建）。"""
    it = _load_owned(db, itinerary_id, user)
    it.share_token = new_share_token()
    db.flush()
    return share_status(it)


@router.delete("/itineraries/{itinerary_id}/share")
def revoke_share(itinerary_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    """撤销分享：清空令牌，链接立即失效；行程本身不受影响。重复调用幂等。"""
    it = _load_owned(db, itinerary_id, user)
    it.share_token = None
    db.flush()
    return share_status(it)
