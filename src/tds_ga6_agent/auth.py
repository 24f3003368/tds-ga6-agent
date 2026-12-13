"""Interactive one-time browser login helper for GA6 Google Sign-In."""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path

from dotenv import load_dotenv
from playwright.async_api import async_playwright


async def _run_auth() -> None:
    root = Path.cwd().resolve()
    load_dotenv(root / ".env", override=False)

    ga6_url = (os.getenv("GA6_URL") or "https://exam.sanand.workers.dev/tds-2026-09-ga6").strip()
    storage_file = (root / (os.getenv("GA6_STORAGE_STATE_FILE") or "data/ga6_storage_state.json")).resolve()
    storage_file.parent.mkdir(parents=True, exist_ok=True)

    print(f"Opening {ga6_url} in Chromium...")
    print("Sign in with your IITM Google account (24f3003368@ds.study.iitm.ac.in).")
    print("Waiting for login confirmation on the page...\n")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto(ga6_url, wait_until="domcontentloaded")

        # Wait up to 5 minutes for the user to complete Google Sign-In.
        await page.wait_for_selector("#logged-in-email", timeout=300_000)
        email_text = (await page.locator("#logged-in-email").inner_text()).strip()
        await page.wait_for_selector("#questions details", timeout=30_000)

        await context.storage_state(path=str(storage_file))
        await browser.close()

    b64 = base64.b64encode(storage_file.read_bytes()).decode("ascii")
    print(f"Authenticated: {email_text}")
    print(f"Saved Playwright storage state to: {storage_file}")
    print("\nKeep this secret! For cloud hosting, paste into .env / platform Variables:")
    print(f"GA6_STORAGE_STATE_B64={b64}\n")


def cli() -> None:
    asyncio.run(_run_auth())


if __name__ == "__main__":
    cli()
