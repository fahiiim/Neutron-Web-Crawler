"""Stealth Renderer Microservice (FastAPI + Playwright Chromium + Gradio SDK).

Renders JavaScript-heavy Single Page Applications (SPAs) with bounded concurrency,
asset abortion, smart network-idle waiting, and clean main-content extraction.
"""

import asyncio
from contextlib import asynccontextmanager
import hmac
import subprocess
import sys
from typing import Any, AsyncGenerator, Dict, List, Optional

try:
    import spaces

    @spaces.GPU
    def _zero_gpu_guard() -> str:
        """Hugging Face ZeroGPU requirement guard."""
        return "Neutron Stealth Renderer Online"
except Exception:
    def _zero_gpu_guard() -> str:
        return "Neutron Stealth Renderer Online"


def _notify_zerogpu_startup() -> None:
    """Explicitly trigger ZeroGPU startup report if running under ZeroGPU container."""
    try:
        import spaces.zero

        if hasattr(spaces.zero, "startup"):
            spaces.zero.startup()
        else:
            import spaces.zero.client as zero_client

            zero_client.startup_report()
    except Exception:
        pass


_notify_zerogpu_startup()

from fastapi import Depends, FastAPI, Header, HTTPException
from playwright.async_api import Browser, BrowserContext, async_playwright
from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser
import structlog

try:
    import gradio as gr
except ImportError:
    gr = None

try:
    from .config import settings
except ImportError:
    from config import settings

try:
    from .url_safety import normalize_public_http_url
except ImportError:
    from url_safety import normalize_public_http_url

logger = structlog.get_logger("neutron.renderer")


class RenderRequest(BaseModel):
    """Payload schema for single URL rendering requests."""

    url: str = Field(..., min_length=8, max_length=2048)


_playwright_instance = None
_shared_browser: Optional[Browser] = None
_render_semaphore = asyncio.Semaphore(max(1, settings.MAX_CONCURRENT_RENDERS))


def verify_internal_auth(
    authorization: Optional[str] = Header(None),
) -> None:
    """Verify bearer token from internal callers using constant-time comparison."""
    expected = settings.INTERNAL_API_KEY
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Internal authentication is not configured on this server.",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing authorization header")
    token = authorization.split(" ", 1)[1].strip()
    if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid internal API key")


_WAF_EXACT_TITLES = {
    "just a moment...",
    "just a moment",
    "attention required! | cloudflare",
    "please wait... | cloudflare",
    "access denied",
    "403 forbidden",
    "404 not found",
    "pardon our interruption",
    "are you a robot?",
    "robot or human?",
    "verify you are human",
    "checking your browser",
    "ddos-guard",
}

_WAF_BODY_MARKERS = (
    "performing security verification",
    "enable javascript and cookies to continue",
    "checking if the site connection is secure",
    "why have i been blocked",
    "cloudflare ray id",
    "you don't have permission to access",
    "pardon our interruption",
)


def _is_waf_or_empty(title: str, text: str) -> bool:
    """Reject anti-bot challenge pages and near-empty DOM extractions."""
    clean_text = (text or "").strip()
    if len(clean_text) < 50:
        return True
    low_title = " ".join((title or "").lower().split())
    if low_title in _WAF_EXACT_TITLES or low_title.startswith(("just a moment", "attention required! | cloudflare", "error 1020")):
        return True
    low_text = clean_text.lower()
    return len(clean_text) < 2000 and any(marker in low_text for marker in _WAF_BODY_MARKERS)


def _extract_clean_text(html: str) -> str:
    """Strip chrome/navigation elements and extract clean Markdown-like text blocks."""
    tree = LexborHTMLParser(html)
    for junk in tree.css(
        "script, style, noscript, svg, nav, footer, aside, "
        "[role='navigation'], .cookie-banner, .advertisement, .ads"
    ):
        junk.decompose()

    scope = tree
    for selector in ("article", "main", "[role='main']", ".post-content", ".article-body"):
        candidate = tree.css_first(selector)
        if candidate and len(candidate.text(strip=True)) >= 200:
            scope = candidate
            break

    blocks: List[str] = []
    seen = set()
    for node in scope.css("h1, h2, h3, h4, p, li, blockquote, pre"):
        txt = node.text(strip=True)
        if not txt or len(txt) <= 15 or txt in seen:
            continue
        seen.add(txt)
        tag = (node.tag or "").lower()
        if tag == "h1":
            blocks.append(f"# {txt}")
        elif tag == "h2":
            blocks.append(f"## {txt}")
        elif tag == "h3":
            blocks.append(f"### {txt}")
        elif tag == "li":
            blocks.append(f"- {txt}")
        elif tag == "blockquote":
            blocks.append(f"> {txt}")
        else:
            blocks.append(txt)
    return "\n\n".join(blocks)


def ensure_playwright_installed() -> None:
    """Ensure Chromium browser binary is downloaded in the Hugging Face environment."""
    try:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=True,
            capture_output=True,
        )
    except Exception as exc:
        logger.warning("playwright_install_warning", error=str(exc))


async def init_browser_async() -> None:
    global _playwright_instance, _shared_browser
    try:
        ensure_playwright_installed()
        _playwright_instance = await async_playwright().start()
        _shared_browser = await _playwright_instance.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--renderer-process-limit=1",
                "--js-flags=--max-old-space-size=512",
            ],
        )
        logger.info("renderer_chromium_initialized")
    except Exception as exc:
        logger.error("renderer_browser_launch_failed", error=str(exc), exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Launch headless Chromium asynchronously on startup."""
    _notify_zerogpu_startup()
    if not settings.INTERNAL_API_KEY:
        logger.warning("renderer_internal_api_key_missing")
    init_task = asyncio.create_task(init_browser_async())
    yield
    if not init_task.done():
        init_task.cancel()
    if _shared_browser is not None:
        try:
            await _shared_browser.close()
        except Exception:
            pass
    if _playwright_instance is not None:
        try:
            await _playwright_instance.stop()
        except Exception:
            pass
    logger.info("renderer_shutdown_complete")


app = FastAPI(
    title="Neutron Stealth Renderer",
    description="Isolated Playwright Chromium worker for rendering dynamic SPAs.",
    version="3.0.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    """Health check endpoint for Hugging Face Spaces."""
    return {
        "status": "ok",
        "service": "neutron-renderer",
        "version": "3.0.0",
        "browser_ready": _shared_browser is not None,
    }


@app.post("/render", dependencies=[Depends(verify_internal_auth)])
async def render_page_endpoint(request: RenderRequest) -> Dict[str, Any]:
    """Render a dynamic SPA with concurrency clamping and smart hydration waiting."""
    if _shared_browser is None:
        raise HTTPException(status_code=503, detail="Chromium browser not available")

    try:
        safe_url = await normalize_public_http_url(request.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async with _render_semaphore:
        context: BrowserContext = await _shared_browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 720},
            service_workers="block",
        )
        page = await context.new_page()
        cdp_session = await context.new_cdp_session(page)
        pending_request_tasks: set[asyncio.Task] = set()

        async def intercept_network_request(event: Dict[str, Any]) -> None:
            request_id = event.get("requestId")
            try:
                resource_type = event.get("resourceType")
                if resource_type in {"Image", "Media", "Font", "Stylesheet"}:
                    await cdp_session.send(
                        "Fetch.failRequest",
                        {"requestId": request_id, "errorReason": "BlockedByClient"},
                    )
                    return
                await normalize_public_http_url(event["request"]["url"])
                await cdp_session.send("Fetch.continueRequest", {"requestId": request_id})
            except ValueError:
                try:
                    await cdp_session.send(
                        "Fetch.failRequest",
                        {"requestId": request_id, "errorReason": "BlockedByClient"},
                    )
                except Exception:
                    pass
            except Exception as exc:
                logger.debug("renderer_request_intercept_failed", error=str(exc))
                try:
                    await cdp_session.send(
                        "Fetch.failRequest",
                        {"requestId": request_id, "errorReason": "BlockedByClient"},
                    )
                except Exception:
                    pass

        def queue_network_request(event: Dict[str, Any]) -> None:
            task = asyncio.create_task(intercept_network_request(event))
            pending_request_tasks.add(task)
            task.add_done_callback(pending_request_tasks.discard)

        async def block_websocket(websocket_route: Any) -> None:
            await websocket_route.close(code=1008, reason="WebSockets are disabled in the renderer.")

        try:
            cdp_session.on("Fetch.requestPaused", queue_network_request)
            await cdp_session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
            await page.route_web_socket("**/*", block_websocket)
            await page.goto(
                safe_url,
                wait_until="domcontentloaded",
                timeout=settings.RENDER_TIMEOUT_MS,
            )
            try:
                await page.wait_for_load_state("networkidle", timeout=3500)
            except Exception:
                await asyncio.sleep(0.5)

            title = await page.title()
            rendered_html = await page.content()
            clean_text = _extract_clean_text(rendered_html)
            if len(clean_text) < 100:
                raw_text = await page.inner_text("body")
                clean_text = " ".join(raw_text.split())

            if _is_waf_or_empty(title, clean_text):
                raise HTTPException(
                    status_code=422,
                    detail="Blocked by upstream anti-bot interstitial or empty page",
                )

            snippet = clean_text.lstrip("#>- ").strip()[:300] if clean_text else ""

            return {
                "url": request.url,
                "title": title[:200],
                "snippet": snippet,
                "text": clean_text[:12000],
            }
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("render_failed", url=request.url, error=str(exc))
            raise HTTPException(status_code=500, detail=f"Rendering error: {exc}")
        finally:
            await page.close()
            if pending_request_tasks:
                await asyncio.gather(*pending_request_tasks, return_exceptions=True)
            try:
                await cdp_session.detach()
            except Exception:
                pass
            await context.close()


if gr is not None:
    with gr.Blocks(title="Neutron Stealth Renderer") as demo:
        gr.Markdown("# Neutron Stealth Renderer")
        gr.Markdown("Isolated headless Chromium browser service for dynamic SPAs.")
        gr.Markdown("Status: **Active** | Engine: **Playwright Chromium**")

        with gr.Row():
            status_box = gr.Textbox(value="Initializing...", label="Renderer Status")
            status_btn = gr.Button("Refresh Status")

        status_btn.click(fn=_zero_gpu_guard, inputs=[], outputs=[status_box])
        demo.load(fn=_zero_gpu_guard, inputs=[], outputs=[status_box])

    app = gr.mount_gradio_app(app, demo, path="/")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=settings.PORT)
