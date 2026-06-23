from __future__ import annotations

from fastapi import APIRouter

from catcam.state import get_state_machine

router = APIRouter()


@router.get("/resources/summary")
def get_resource_summary(hours: int = 24):
    sm = get_state_machine()
    return sm.get_resource_summary(hours=hours)


@router.get("/resources/daily-report")
def get_daily_resource_report(date: str | None = None):
    sm = get_state_machine()
    return sm.get_daily_resource_report(date=date)
