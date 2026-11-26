from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

WEB_STATIC_DIR: Path = Path(__file__).resolve().parent / "static"


def mount_web_console(app: FastAPI) -> None:
    """
    Mount the self-contained OmniPush Desktop Web Console and PWA assets onto FastAPI.

    Registered after all `/api/v1/*`, `/push/*`, `/approve/*`, and `/mcp*` routes
    so zero backend endpoints are shadowed.
    """
    index_file = WEB_STATIC_DIR / "index.html"
    manifest_file = WEB_STATIC_DIR / "manifest.json"
    icon_file = WEB_STATIC_DIR / "icon.svg"

    @app.get("/", include_in_schema=False)
    async def serve_web_console_index() -> FileResponse:
        return FileResponse(
            path=str(index_file),
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json", include_in_schema=False)
    async def serve_pwa_manifest() -> FileResponse:
        return FileResponse(
            path=str(manifest_file),
            media_type="application/manifest+json; charset=utf-8",
        )

    @app.get("/icon.svg", include_in_schema=False)
    @app.get("/favicon.ico", include_in_schema=False)
    async def serve_console_icon() -> FileResponse:
        return FileResponse(
            path=str(icon_file),
            media_type="image/svg+xml",
        )

    if WEB_STATIC_DIR.is_dir():
        app.mount(
            "/static",
            StaticFiles(directory=str(WEB_STATIC_DIR)),
            name="omnipush-web-static",
        )


__all__ = ["WEB_STATIC_DIR", "mount_web_console"]
