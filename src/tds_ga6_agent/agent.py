"""Multimodal tool-calling agent for solving GA6 Question 2 ('The chart without a CSV')."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import Settings
from .llm import LLMClient
from .state import StateStore
from .tools import TOOL_SPECS, ToolExecutor

logger = logging.getLogger(__name__)
try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    IST = timezone(timedelta(hours=5, minutes=30), "IST")


def _build_system_prompt(settings: Settings) -> str:
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z")
    rules = settings.rules_file.read_text(encoding="utf-8") if settings.rules_file.exists() else ""
    return f"""You are an autonomous multimodal AI agent solving IITM TDS 2026-09 GA6 Question 2 for {settings.student_email}.
Current India time (IST): {now_ist}
Dry-run mode: {settings.dry_run}
Target GitHub Repo: {settings.github_repo} (branch: {settings.github_branch})

{rules}
"""


class GA6Agent:
    def __init__(self, settings: Settings, llm: LLMClient, executor: ToolExecutor, state: StateStore) -> None:
        self.settings = settings
        self.llm = llm
        self.executor = executor
        self.state = state

    async def solve_question2(self, q2_snapshot: dict) -> str:
        system_prompt = _build_system_prompt(self.settings)
        user_prompt = (
            "Question 2 on GA6 is now OPEN! Solve it end-to-end before the short window closes.\n"
            f"Initial Question 2 snapshot:\n```json\n{json.dumps(q2_snapshot, indent=2, ensure_ascii=False)}\n```\n"
            "Inspect any chart/link in the browser (use `browser_screenshot` and `browser_eval_js`), "
            "create/verify the required files via `run_python`, publish via `github_publish_files`, "
            "submit ONLY Question 2 via `ga6_submit_question2` (Check first, then Save!), and call `mark_completed`."
        )
        messages: list[dict] = [{"role": "user", "content": user_prompt}]

        for turn in range(1, self.settings.max_agent_turns + 1):
            logger.info("GA6 agent turn %d/%d", turn, self.settings.max_agent_turns)
            response = await self.llm.complete(system_prompt, messages, TOOL_SPECS)

            if not response.tool_calls:
                return response.text or "(no summary)"

            messages.append(response.raw_assistant_message)
            pending_images: list[dict] = []

            for tc in response.tool_calls:
                logger.info("Tool call: %s(%s)", tc.name, json.dumps(tc.arguments, ensure_ascii=False)[:200])
                res = await self.executor.execute(tc.name, tc.arguments)
                if self.settings.llm_provider == "gemini":
                    messages.append({"role": "tool", "name": tc.name, "content": res.text})
                else:
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": res.text})
                if res.image_b64:
                    pending_images.append(
                        {
                            "role": "user_image",
                            "caption": res.image_caption or "Captured browser screenshot:",
                            "image_b64": res.image_b64,
                        }
                    )

            messages.extend(pending_images)

        return f"Reached MAX_AGENT_TURNS ({self.settings.max_agent_turns})"
