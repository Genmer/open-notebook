"""Desktop self-update endpoints (/api/updates/*); thin pass-through to the service."""

from fastapi import APIRouter

from api.desktop_update_service import (
    cancel_download,
    check_for_update,
    download_status,
    open_downloaded_installer,
    start_download,
)
from api.models import (
    UpdateCheckResponse,
    UpdateDownloadStatus,
    UpdateOpenResponse,
)

router = APIRouter()


@router.get("/updates/check", response_model=UpdateCheckResponse)
async def check_for_updates(refresh: bool = False) -> UpdateCheckResponse:
    return UpdateCheckResponse(**await check_for_update(refresh))


@router.get("/updates/download", response_model=UpdateDownloadStatus)
async def get_download_status() -> UpdateDownloadStatus:
    return UpdateDownloadStatus(**await download_status())


@router.post("/updates/download", response_model=UpdateDownloadStatus, status_code=202)
async def start_update_download() -> UpdateDownloadStatus:
    return UpdateDownloadStatus(**await start_download())


@router.post("/updates/download/cancel", response_model=UpdateDownloadStatus)
async def cancel_update_download() -> UpdateDownloadStatus:
    return UpdateDownloadStatus(**await cancel_download())


@router.post("/updates/open", response_model=UpdateOpenResponse)
async def open_update_installer() -> UpdateOpenResponse:
    return UpdateOpenResponse(**await open_downloaded_installer())
