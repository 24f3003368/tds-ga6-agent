"""Configuration loading for the TDS GA6 autonomous agent."""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int | None = None) -> int | None:
    if value is None or not value.strip():
        return default
    return int(value.strip())


@dataclass(frozen=True)
class Settings:
    ga6_url: str
    student_email: str
    storage_state_file: Path
    github_token: str
    github_repo: str
    github_branch: str
    poll_interval_seconds: int
    llm_provider: str
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_max_tokens: int
    max_agent_turns: int
    dry_run: bool
    root_dir: Path
    data_dir: Path
    workspace_dir: Path
    rules_file: Path

    @classmethod
    def load(cls, root_dir: Path | None = None) -> "Settings":
        root = (root_dir or Path.cwd()).resolve()
        load_dotenv(root / ".env", override=False)

        data_dir = (root / (os.getenv("DATA_DIR") or "data")).resolve()
        workspace_dir = (root / (os.getenv("WORK_DIR") or "workspace")).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        workspace_dir.mkdir(parents=True, exist_ok=True)

        storage_file = (root / (os.getenv("GA6_STORAGE_STATE_FILE") or "data/ga6_storage_state.json")).resolve()
        storage_file.parent.mkdir(parents=True, exist_ok=True)

        storage_b64 = (os.getenv("GA6_STORAGE_STATE_B64") or "").strip()
        if storage_b64 and not storage_file.exists():
            storage_file.write_bytes(base64.b64decode(storage_b64))

        provider = (os.getenv("LLM_PROVIDER") or "gemini").strip().lower()
        api_key = (
            os.getenv("LLM_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("OPENROUTER_API_KEY")
            or os.getenv("ANTHROPIC_API_KEY")
            or ""
        ).strip()
        if not api_key:
            raise ValueError("LLM_API_KEY (or GEMINI_API_KEY / OPENAI_API_KEY) is required")

        default_urls = {
            "gemini": "https://generativelanguage.googleapis.com/v1beta",
            "openai": "https://api.openai.com/v1",
            "anthropic": "https://api.anthropic.com/v1",
        }
        default_models = {
            "gemini": "gemini-3-flash-preview",
            "openai": "gpt-4.1-mini",
            "anthropic": "claude-sonnet-4-5",
        }

        return cls(
            ga6_url=(os.getenv("GA6_URL") or "https://exam.sanand.workers.dev/tds-2026-09-ga6").strip(),
            student_email=(os.getenv("STUDENT_EMAIL") or "24f3003368@ds.study.iitm.ac.in").strip(),
            storage_state_file=storage_file,
            github_token=(os.getenv("GITHUB_TOKEN") or "").strip(),
            github_repo=(os.getenv("GITHUB_REPO") or "").strip(),
            github_branch=(os.getenv("GITHUB_BRANCH") or "main").strip(),
            poll_interval_seconds=max(20, _parse_int(os.getenv("POLL_INTERVAL_SECONDS"), 45) or 45),
            llm_provider=provider,
            llm_base_url=(os.getenv("LLM_BASE_URL") or default_urls.get(provider, default_urls["gemini"])).strip().rstrip("/"),
            llm_model=(os.getenv("LLM_MODEL") or default_models.get(provider, default_models["gemini"])).strip(),
            llm_api_key=api_key,
            llm_max_tokens=max(512, _parse_int(os.getenv("LLM_MAX_TOKENS"), 4096) or 4096),
            max_agent_turns=max(5, _parse_int(os.getenv("MAX_AGENT_TURNS"), 25) or 25),
            dry_run=_parse_bool(os.getenv("DRY_RUN"), False),
            root_dir=root,
            data_dir=data_dir,
            workspace_dir=workspace_dir,
            rules_file=(root / "AGENTS.md").resolve(),
        )
