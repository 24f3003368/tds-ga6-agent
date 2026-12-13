"""Main daemon for GA6 Question 2: polls cheaply without LLM until a chart opens."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
from typing import Any

from .agent import GA6Agent
from .browser import GA6Browser
from .config import Settings
from .llm import LLMClient
from .state import StateStore
from .tools import ToolExecutor

logger = logging.getLogger("tds_ga6_agent")


def compute_q2_hash(snapshot: dict[str, Any]) -> str:
    payload = {
        "text": snapshot.get("text", ""),
        "links": snapshot.get("links", []),
        "chart_available": snapshot.get("chart_available", False),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


class GA6Runner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.state = StateStore(settings.data_dir / "state.json")
        self.browser = GA6Browser(settings)
        self.llm = LLMClient(settings)
        self.executor = ToolExecutor(settings, self.browser, self.state)
        self.agent = GA6Agent(settings, self.llm, self.executor, self.state)

    async def start(self, run_once: bool = False) -> None:
        await self.browser.start()
        try:
            if run_once:
                await self._check_once()
                return

            tasks = [self._poll_loop()]
            port_raw = (os.getenv("PORT") or "").strip()
            if port_raw:
                tasks.append(self._health_server(int(port_raw)))
            await asyncio.gather(*tasks)
        finally:
            await self.llm.close()
            await self.browser.close()

    async def _poll_loop(self) -> None:
        logger.info("GA6 monitor active. Checking Question 2 every %ds...", self.settings.poll_interval_seconds)
        while True:
            try:
                await self._check_once()
            except Exception:
                logger.exception("Error during GA6 Q2 check")
            await asyncio.sleep(self.settings.poll_interval_seconds)

    async def _check_once(self) -> None:
        snapshot = await self.browser.refresh_and_read_q2()
        q2_hash = compute_q2_hash(snapshot)
        self.state.record_poll(q2_hash)

        if self.state.is_completed():
            logger.info("GA6 Question 2 already marked completed (best_score=%s). Sleeping.", self.state.snapshot().get("best_score"))
            return

        if not snapshot.get("chart_available"):
            logger.info("No chart currently available (hash=%s). Skipping LLM call.", q2_hash)
            return

        logger.info("Chart detected on GA6 Question 2! Launching multimodal agent...")
        summary = await self.agent.solve_question2(snapshot)
        logger.info("GA6 agent finished: %s", summary)

    async def _health_server(self, port: int) -> None:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                await reader.read(1024)
                body = b'{"status":"ok"}\n'
                headers = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                )
                writer.write(headers + body)
                await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_server(handle, "0.0.0.0", port)
        logger.info("Health endpoint listening on 0.0.0.0:%d", port)
        async with server:
            await server.serve_forever()


def _setup_logging(data_dir: Any) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(data_dir / "ga6_agent.log", encoding="utf-8"),
        ],
    )


def cli() -> None:
    parser = argparse.ArgumentParser(description="Autonomous agent for IITM TDS 2026-09 GA6 Question 2")
    parser.add_argument("--once", action="store_true", help="Check Question 2 once and exit")
    parser.add_argument("--dry-run", action="store_true", help="Do not publish to GitHub or submit answers")
    args = parser.parse_args()

    settings = Settings.load()
    if args.dry_run:
        settings = Settings(**{**settings.__dict__, "dry_run": True})

    _setup_logging(settings.data_dir)
    runner = GA6Runner(settings)
    try:
        asyncio.run(runner.start(run_once=args.once))
    except KeyboardInterrupt:
        logger.info("Shutting down.")


if __name__ == "__main__":
    cli()
