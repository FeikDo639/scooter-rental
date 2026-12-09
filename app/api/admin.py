from fastapi import APIRouter

from app.api.deps import AdminUser, DbSession
from app.schemas.stats import AdminStats
from app.services import stats_service

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/stats", response_model=AdminStats)
def admin_stats(db: DbSession, _: AdminUser) -> AdminStats:
    return AdminStats(**stats_service.get_admin_stats(db))