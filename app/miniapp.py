from __future__ import annotations

import logging
import re

import aiohttp
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

log = logging.getLogger(__name__)

PAGE_URL = "https://series-tv-oj.app.pally.site/"
PAGE_ORIGIN = "https://series-tv-oj.app.pally.site"

_cache: dict[str, str] = {}


async def _fetch_page() -> str:
    if "html" in _cache:
        return _cache["html"]
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(PAGE_URL) as response:
            response.raise_for_status()
            html = await response.text()
    html = html.replace('src="/_pally/', f'src="{PAGE_ORIGIN}/_pally/')
    html = html.replace('href="/_pally/', f'href="{PAGE_ORIGIN}/_pally/')
    html = re.sub(r"<a[^>]*support@pally\.com[^>]*>.*?</a>", "", html, flags=re.S)
    html = html.replace("الإبلاغ عن هذه الصفحة (support@pally.com)", "")
    html = html.replace("support@pally.com", "")
    _cache["html"] = html
    return html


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
