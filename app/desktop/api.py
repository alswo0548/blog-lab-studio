"""v0.8.1 DT-01 바탕화면 캐릭터 API(설정·시작·중지·다시 시작·상태·진단)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from . import manager

router = APIRouter()


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    if not isinstance(b, dict):
        raise HTTPException(400, "요청 형식이 올바르지 않습니다.")
    return b


@router.get("/api/desktop-character")
def api_overview():
    return manager.overview()


@router.put("/api/desktop-character/settings")
async def api_save(request: Request):
    return manager.save_settings(await _body(request))


@router.post("/api/desktop-character/start")
def api_start():
    s = manager.load_settings()
    if not s["enabled"]:
        manager.save_settings({"enabled": True})
    r = manager.start()
    return {**r, **manager.overview()}


@router.post("/api/desktop-character/stop")
def api_stop():
    r = manager.stop()
    return {**r, **manager.overview()}


@router.post("/api/desktop-character/restart")
def api_restart():
    r = manager.restart()
    return {**r, **manager.overview()}


@router.get("/api/desktop-character/diagnostics")
def api_diag():
    return manager.diagnostics()
