"""Unit and integration tests for tds-ga6-agent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tds_ga6_agent.agent import GA6Agent
from tds_ga6_agent.browser import is_chart_available
from tds_ga6_agent.config import Settings
from tds_ga6_agent.llm import LLMResponse, ToolCall, sanitize_gemini_schema
from tds_ga6_agent.main import compute_q2_hash
from tds_ga6_agent.state import StateStore
from tds_ga6_agent.tools import TOOL_SPECS, ToolExecutor


def _make_settings(tmp_path: Path, dry_run: bool = False) -> Settings:
    data_dir = tmp_path / "data"
    ws_dir = tmp_path / "workspace"
    data_dir.mkdir(parents=True, exist_ok=True)
    ws_dir.mkdir(parents=True, exist_ok=True)
    rules = tmp_path / "AGENTS.md"
    rules.write_text("Only edit Question 2.", encoding="utf-8")
    return Settings(
        ga6_url="https://exam.sanand.workers.dev/tds-2026-09-ga6",
        student_email="24f3003368@ds.study.iitm.ac.in",
        storage_state_file=data_dir / "ga6_storage_state.json",
        github_token="ghp_test_secret",
        github_repo="rishab-khandelwal-1011/tds-ga6-chart",
        github_branch="main",
        poll_interval_seconds=45,
        llm_provider="gemini",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta",
        llm_model="gemini-3-flash-preview",
        llm_api_key="AIza-test-secret",
        llm_max_tokens=4096,
        max_agent_turns=10,
        dry_run=dry_run,
        root_dir=tmp_path,
        data_dir=data_dir,
        workspace_dir=ws_dir,
        rules_file=rules,
    )


class FakeBrowser:
    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []
        self.opened: list[str] = []

    async def refresh_and_read_q2(self) -> dict[str, Any]:
        return {
            "logged_in": "24f3003368@ds.study.iitm.ac.in",
            "question_id": "q-chart-no-csv",
            "text": "Recreate the chart at https://example.com/chart and publish on GitHub.",
            "links": [{"text": "chart", "href": "https://example.com/chart"}],
            "inputs": [{"tag": "input", "type": "url", "name": "q-chart-no-csv", "value": ""}],
            "chart_available": True,
        }

    async def open_url(self, url: str) -> dict[str, Any]:
        self.opened.append(url)
        return {"url": url, "title": "Chart", "text": "Sales by quarter"}

    async def screenshot(self, target: str = "work", selector: str | None = None, filename: str = "chart.png"):
        return (
            {"saved_path": filename, "bytes": 4, "url": "https://example.com/chart", "base64_preview_attached": True},
            b"PNG!",
        )

    @staticmethod
    def encode_png_b64(png_bytes: bytes) -> str:
        import base64

        return base64.b64encode(png_bytes).decode("ascii")

    async def eval_js(self, script: str, target: str = "work") -> Any:
        return {"labels": ["Q1", "Q2"], "values": [10, 20]}

    async def click_selector(self, selector: str, target: str = "work") -> dict[str, Any]:
        return {"clicked": selector}

    async def submit_q2(
        self, answer: str, input_name: str | None = None, click_check: bool = True, click_save: bool = False
    ) -> dict[str, Any]:
        self.submitted.append({"answer": answer, "check": click_check, "save": click_save})
        return {"filled_answer": answer, "q2_text_after": "Score: 1 / 1", "save_status": "Saved: 2 / 2" if click_save else ""}


class FakeLLM:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = responses
        self.calls = 0
        self.seen_images = 0

    async def complete(self, system_prompt: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        self.seen_images += sum(1 for m in messages if m.get("role") == "user_image")
        resp = self._responses[self.calls]
        self.calls += 1
        return resp


def test_chart_detection_and_hash() -> None:
    assert not is_chart_available("No chart currently available. Best score: 0", "<div>No chart currently available</div>")
    assert is_chart_available("Reconstruct this chart", "<canvas id='c'></canvas>")
    assert compute_q2_hash({"text": "a", "chart_available": False}) != compute_q2_hash({"text": "b", "chart_available": True})


def test_gemini_schema_valid() -> None:
    for spec in TOOL_SPECS:
        cleaned = sanitize_gemini_schema(spec["parameters"])
        assert "default" not in json.dumps(cleaned)


async def test_python_sandbox_and_dry_run_github(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("LLM_API_KEY", "ai_secret")
    settings = _make_settings(tmp_path, dry_run=True)
    state = StateStore(settings.data_dir / "state.json")
    executor = ToolExecutor(settings, FakeBrowser(), state)  # type: ignore[arg-type]

    blocked = await executor.execute("run_python", {"code": "print(open('.env').read())"})
    assert "blocked" in blocked.text.lower()

    env_res = json.loads(
        (
            await executor.execute(
                "run_python",
                {"code": "import os; print(os.getenv('GITHUB_TOKEN', 'OK'), os.getenv('LLM_API_KEY', 'OK'))"},
            )
        ).text
    )
    assert env_res["stdout"].strip() == "OK OK"

    gh = json.loads(
        (
            await executor.execute(
                "github_publish_files",
                {"files": [{"path": "index.html", "content": "<h1>Chart</h1>"}]},
            )
        ).text
    )
    assert gh["dry_run"] is True
    assert gh["pages_url"] == "https://rishab-khandelwal-1011.github.io/tds-ga6-chart/"


async def test_multimodal_agent_solve_flow(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, dry_run=True)
    state = StateStore(settings.data_dir / "state.json")
    browser = FakeBrowser()
    executor = ToolExecutor(settings, browser, state)  # type: ignore[arg-type]

    llm = FakeLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(id="1", name="browser_open", arguments={"url": "https://example.com/chart"}),
                    ToolCall(id="2", name="browser_screenshot", arguments={"target": "work", "filename": "c.png"}),
                ],
                raw_assistant_message={"role": "assistant", "gemini_parts": [{"text": "inspecting"}]},
            ),
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="3",
                        name="github_publish_files",
                        arguments={"files": [{"path": "index.html", "content": "<html></html>"}]},
                    ),
                    ToolCall(
                        id="4",
                        name="ga6_submit_question2",
                        arguments={"answer": "https://rishab-khandelwal-1011.github.io/tds-ga6-chart/", "click_check": True, "click_save": True},
                    ),
                    ToolCall(id="5", name="mark_completed", arguments={"score": 1.0, "summary": "Solved Q2"}),
                ],
                raw_assistant_message={"role": "assistant", "gemini_parts": [{"text": "submitting"}]},
            ),
            LLMResponse(
                text="Solved and saved GA6 Question 2.",
                tool_calls=[],
                raw_assistant_message={"role": "assistant", "gemini_parts": [{"text": "done"}]},
            ),
        ]
    )

    agent = GA6Agent(settings, llm, executor, state)  # type: ignore[arg-type]
    summary = await agent.solve_question2(await browser.refresh_and_read_q2())
    assert "Solved" in summary
    assert llm.seen_images >= 1
    assert len(browser.submitted) == 1
    assert state.is_completed() is True
