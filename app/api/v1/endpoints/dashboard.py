from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_db,
    require_admin,
    require_staff,
)
from app.models.user import User
from app.schemas.dashboard import (
    AgentPerformanceQuery,
    DashboardAgentPerformance,
    DashboardCustomerInsights,
    DashboardDistribution,
    DashboardOverview,
    DashboardQuery,
    DashboardTrends,
    TrendQuery,
)
from app.services import dashboard as dashboard_service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/overview", response_model=DashboardOverview)
def get_dashboard_overview(
    filters: Annotated[DashboardQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return dashboard_service.get_overview(db, current_user, filters)


@router.get("/trends", response_model=DashboardTrends)
def get_dashboard_trends(
    filters: Annotated[TrendQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return dashboard_service.get_trends(db, current_user, filters)
    except dashboard_service.DashboardValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/distribution", response_model=DashboardDistribution)
def get_dashboard_distribution(
    filters: Annotated[DashboardQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return dashboard_service.get_distribution(db, current_user, filters)


@router.get("/agents", response_model=DashboardAgentPerformance)
def get_dashboard_agent_performance(
    filters: Annotated[AgentPerformanceQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return dashboard_service.get_agent_performance(
            db, current_user, filters
        )
    except dashboard_service.DashboardForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc


@router.get("/customers", response_model=DashboardCustomerInsights)
def get_dashboard_customer_insights(
    filters: Annotated[DashboardQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    return dashboard_service.get_customer_insights(db, current_user, filters)
