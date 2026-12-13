"""Playwright browser manager for GA6 polling, chart inspection, and Q2 submission."""

from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, BrowserContext, Locator, Page, Playwright, async_playwright

from .config import Settings

logger = logging.getLogger(__name__)


def is_chart_available(q2_text: str, q2_html: str) -> bool:
    """Detect when Question 2 transitions out of 'No chart currently available'."""
    text_lower = (q2_text or "").lower()
    if "no chart currently available" not in text_lower and len(text_lower.strip()) > 20:
        return True
    html_lower = (q2_html or "").lower()
    if any(tag in html_lower for tag in ("<canvas", "<svg", "<img ")):
        # Ignore small bootstrap icons inside buttons/headers.
        if "<canvas" in html_lower or "<img " in html_lower:
            return True
    return False


class GA6Browser:
    """Maintains a Playwright context with GA6 open on one tab and a work tab for charts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self.ga6_page: Page | None = None
        self.work_page: Page | None = None

    async def start(self) -> None:
        if not self.settings.storage_state_file.exists():
            raise FileNotFoundError(
                f"Missing {self.settings.storage_state_file}. Run `uv run ga6-auth` or set GA6_STORAGE_STATE_B64."
            )

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        self._context = await self._browser.new_context(
            storage_state=str(self.settings.storage_state_file),
            viewport={"width": 1440, "height": 900},
        )
        self.ga6_page = await self._context.new_page()
        self.work_page = await self._context.new_page()
        await self.ga6_page.goto(self.settings.ga6_url, wait_until="networkidle", timeout=60_000)
        await self.ga6_page.wait_for_selector("#questions details, #login", timeout=30_000)

        logged_in = await self.ga6_page.locator("#logged-in-email").count()
        if logged_in == 0:
            raise RuntimeError(
                "GA6 session is not logged in (#logged-in-email missing). Re-run `uv run ga6-auth` and update GA6_STORAGE_STATE_B64."
            )
        email_text = (await self.ga6_page.locator("#logged-in-email").inner_text()).strip()
        logger.info("GA6 browser ready (%s)", email_text)

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()

    def _page_for(self, target: str) -> Page:
        if target == "ga6":
            if self.ga6_page is None:
                raise RuntimeError("ga6_page not initialized")
            return self.ga6_page
        if self.work_page is None:
            raise RuntimeError("work_page not initialized")
        return self.work_page

    async def _locate_q2(self) -> Locator:
        page = self._page_for("ga6")
        details = page.locator("#questions details")
        count = await details.count()
        for idx in range(count):
            item = details.nth(idx)
            txt = (await item.inner_text()).lower()
            if "chart without a csv" in txt or "no chart currently available" in txt:
                return item
        if count >= 2:
            return details.nth(1)
        raise RuntimeError(f"Could not find Question 2 on GA6 (found {count} question blocks)")

    async def refresh_and_read_q2(self) -> dict[str, Any]:
        """Ensure Q2 is expanded, click 'Refresh status' if enabled, and return Q2 state."""
        page = self._page_for("ga6")
        q2 = await self._locate_q2()
        is_open = await q2.get_attribute("open")
        if is_open is None:
            await q2.locator("summary").click()
            await asyncio.sleep(0.4)

        refresh_btn = q2.get_by_role("button", name="Refresh status")
        if await refresh_btn.count() > 0:
            try:
                if await refresh_btn.first.is_enabled():
                    await refresh_btn.first.click()
                    await asyncio.sleep(2.0)
            except Exception as exc:
                logger.debug("Refresh status click skipped/failed: %s", exc)

        q2_id = await q2.get_attribute("data-question")
        q2_text = (await q2.inner_text()).strip()
        q2_html = await q2.inner_html()
        links = await q2.locator("a[href]").evaluate_all(
            "els => els.map(e => ({text: (e.innerText || '').trim(), href: e.href})).filter(x => !x.href.includes('#askai'))"
        )
        inputs = await q2.locator("input, textarea, select").evaluate_all(
            "els => els.map(e => ({tag: e.tagName.toLowerCase(), type: e.type || '', name: e.name || '', id: e.id || '', value: e.value || ''}))"
        )
        email_text = ""
        if await page.locator("#logged-in-email").count() > 0:
            email_text = (await page.locator("#logged-in-email").inner_text()).strip()

        return {
            "logged_in": email_text,
            "question_id": q2_id,
            "text": q2_text,
            "html": q2_html[:12000],
            "links": links,
            "inputs": inputs,
            "chart_available": is_chart_available(q2_text, q2_html),
        }

    async def submit_q2(
        self,
        answer: str,
        input_name: str | None = None,
        click_check: bool = True,
        click_save: bool = False,
    ) -> dict[str, Any]:
        """Fill ONLY Question 2's input and optionally click Check and/or Save."""
        page = self._page_for("ga6")
        q2 = await self._locate_q2()

        if input_name:
            field = q2.locator(f'[name="{input_name}"]').first
        else:
            field = q2.locator("input:not([type=hidden]):not([type=button]):not([type=submit]), textarea").first

        if await field.count() == 0:
            raise RuntimeError("No editable input/textarea found inside Question 2")

        if self.settings.dry_run:
            logger.info("[DRY_RUN] Would fill Q2 with '%s' (check=%s, save=%s)", answer, click_check, click_save)
            return {"dry_run": True, "answer": answer, "click_check": click_check, "click_save": click_save}

        await field.fill(answer)
        await field.dispatch_event("change")

        check_feedback = ""
        if click_check:
            check_btn = q2.get_by_role("button", name="Check")
            if await check_btn.count() > 0:
                await check_btn.first.click()
                await asyncio.sleep(3.5)
            check_feedback = (await q2.inner_text()).strip()

        save_status = ""
        if click_save:
            save_btn = page.locator("#exam-form button.save-action").first
            await save_btn.click()
            await asyncio.sleep(4.0)
            status_el = page.locator("#submission-status")
            if await status_el.count() > 0:
                save_status = (await status_el.inner_text()).strip()

        return {
            "filled_answer": answer,
            "q2_text_after": check_feedback or (await q2.inner_text()).strip(),
            "save_status": save_status,
        }

    async def open_url(self, url: str) -> dict[str, Any]:
        page = self._page_for("work")
        await page.goto(url, wait_until="networkidle", timeout=45_000)
        await asyncio.sleep(1.5)
        text = (await page.locator("body").inner_text()).strip()
        return {
            "url": page.url,
            "title": await page.title(),
            "text": text[:10000],
        }

    async def eval_js(self, script: str, target: str = "work") -> Any:
        page = self._page_for(target)
        return await page.evaluate(script)

    async def click_selector(self, selector: str, target: str = "work") -> dict[str, Any]:
        page = self._page_for(target)
        await page.locator(selector).first.click(timeout=10_000)
        await asyncio.sleep(1.0)
        return {"clicked": selector, "url": page.url}

    async def screenshot(
        self,
        target: str = "work",
        selector: str | None = None,
        filename: str = "screenshot.png",
    ) -> tuple[dict[str, Any], bytes]:
        page = self._page_for(target)
        safe_name = Path(filename).name or "screenshot.png"
        out_path = (self.settings.workspace_dir / safe_name).resolve()
        if selector:
            png_bytes = await page.locator(selector).first.screenshot(path=str(out_path))
        else:
            png_bytes = await page.screenshot(path=str(out_path), full_page=True)
        return (
            {
                "saved_path": safe_name,
                "bytes": len(png_bytes),
                "url": page.url,
                "base64_preview_attached": True,
            },
            png_bytes,
        )

    @staticmethod
    def encode_png_b64(png_bytes: bytes) -> str:
        return base64.b64encode(png_bytes).decode("ascii")
