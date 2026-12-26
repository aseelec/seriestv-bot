from __future__ import annotations

import logging
import re

import aiohttp
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response

log = logging.getLogger(__name__)

PAGE_URL = "https://series-tv-oj.app.pally.site/"
PAGE_ORIGIN = "https://series-tv-oj.app.pally.site"
LOGO_URL = (
    PAGE_ORIGIN
    + "/_pally/images/9bc08d2556d6236bc1de1685e4bd78cd.png"
)

_cache: dict[str, str] = {}
_logo: dict[str, bytes] = {}


async def _fetch_page() -> str:
    if "html" in _cache:
        return _cache["html"]
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(PAGE_URL) as response:
            response.raise_for_status()
            html = await response.text()
    html = re.sub(
        r'src="https://series-tv-oj\.app\.pally\.site/_pally/images/[^"]+"',
        'src="/app/logo.png"',
        html,
    )
    html = html.replace('src="/_pally/', f'src="{PAGE_ORIGIN}/_pally/')
    html = html.replace('href="/_pally/', f'href="{PAGE_ORIGIN}/_pally/')
    html = re.sub(r"<a[^>]*support@pally\.com[^>]*>.*?</a>", "", html, flags=re.S)
    html = html.replace("support@pally.com", "")
    _cache["html"] = html
    return html


async def _fetch_logo() -> bytes:
    if "data" in _logo:
        return _logo["data"]
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(LOGO_URL) as response:
            response.raise_for_status()
            data = await response.read()
    _logo["data"] = data
    return data


FALLBACK = (
    "<!doctype html><meta charset='utf-8'>"
    "<body style='background:#0a0910;color:#f7f2e6;text-align:center;"
    "font-family:sans-serif;padding-top:4rem'>"
    "<h1>Series TV</h1></body>"
)


def register_routes(app: FastAPI) -> None:
    @app.get("/app")
    async def mini_app() -> HTMLResponse:
        try:
            html = await _fetch_page()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not load the mini app page: %s", exc)
            return HTMLResponse(FALLBACK)
        return HTMLResponse(html)

    @app.get("/app/logo.png")
    async def mini_app_logo() -> Response:
        try:
            data = await _fetch_logo()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not load the mini app logo: %s", exc)
            return Response(status_code=404)
        return Response(content=data, media_type="image/png")
