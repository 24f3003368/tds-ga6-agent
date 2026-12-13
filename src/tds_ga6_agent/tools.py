"""Tools for GA6 browser control, Python execution, workspace files, and GitHub publishing."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .browser import GA6Browser
from .config import Settings
from .state import StateStore

_SECRET_ENV_PATTERNS = re.compile(
    r"(GA6_STORAGE|GITHUB_TOKEN|LLM_|OPENAI_|OPENROUTER_|GEMINI_|ANTHROPIC_|API_KEY|TOKEN|SECRET|PASSWORD)",
    re.IGNORECASE,
)


def _sanitized_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not _SECRET_ENV_PATTERNS.search(k)}


def _resolve_workspace_path(workspace_dir: Path, rel_path: str) -> Path:
    candidate = (workspace_dir / rel_path).resolve()
    ws = workspace_dir.resolve()
    if candidate != ws and not candidate.is_relative_to(ws):
        raise ValueError(f"Path '{rel_path}' escapes workspace directory")
    return candidate


@dataclass
class ToolResult:
    text: str
    image_b64: str | None = None
    image_caption: str | None = None


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "ga6_read_question2",
        "description": "Refresh and read Question 2 ('The chart without a CSV') on GA6 including text, HTML, links, inputs, and status.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "ga6_submit_question2",
        "description": "Fill ONLY Question 2's input box with the answer/URL, optionally click Check and/or Save, and return feedback.",
        "parameters": {
            "type": "object",
            "properties": {
                "answer": {"type": "string"},
                "input_name": {"type": "string"},
                "click_check": {"type": "boolean", "default": True},
                "click_save": {"type": "boolean", "default": False},
            },
            "required": ["answer"],
        },
    },
    {
        "name": "browser_open",
        "description": "Open a URL in the Playwright work tab and return its title and visible text.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "browser_screenshot",
        "description": "Take a PNG screenshot of the work tab or GA6 Q2 page and attach it visually so you can read charts/images.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["work", "ga6"], "default": "work"},
                "selector": {"type": "string"},
                "filename": {"type": "string", "default": "chart.png"},
            },
        },
    },
    {
        "name": "browser_eval_js",
        "description": "Execute JavaScript in the work or GA6 tab (e.g. extract SVG elements, Chart.js/ECharts/Vega data, or DOM structure).",
        "parameters": {
            "type": "object",
            "properties": {
                "script": {"type": "string"},
                "target": {"type": "string", "enum": ["work", "ga6"], "default": "work"},
            },
            "required": ["script"],
        },
    },
    {
        "name": "browser_click",
        "description": "Click a CSS selector in the work or GA6 tab.",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "target": {"type": "string", "enum": ["work", "ga6"], "default": "work"},
            },
            "required": ["selector"],
        },
    },
    {
        "name": "http_fetch",
        "description": "Perform an HTTP request to inspect APIs, raw files, or check live GitHub Pages URLs.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "method": {"type": "string", "default": "GET"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "run_python",
        "description": "Execute Python 3 code in the isolated workspace directory.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "timeout_seconds": {"type": "integer", "default": 30},
            },
            "required": ["code"],
        },
    },
    {
        "name": "workspace_list",
        "description": "List files inside workspace/.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "workspace_read",
        "description": "Read a text file inside workspace/.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "workspace_write",
        "description": "Write a text file inside workspace/.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "github_publish_files",
        "description": "Publish/update files to the configured GitHub repository via GitHub Contents API and optionally enable GitHub Pages. Each item in files needs 'path' (repo path) and either 'content' (inline text) or 'workspace_path' (file in workspace/).",
        "parameters": {
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                            "workspace_path": {"type": "string"},
                        },
                        "required": ["path"],
                    },
                },
                "commit_message": {"type": "string", "default": "Publish GA6 chart files"},
                "enable_pages": {"type": "boolean", "default": True},
            },
            "required": ["files"],
        },
    },
    {
        "name": "mark_completed",
        "description": "Mark GA6 Question 2 as completed once Save has confirmed your score.",
        "parameters": {
            "type": "object",
            "properties": {
                "score": {"type": "number"},
                "summary": {"type": "string"},
            },
            "required": ["score", "summary"],
        },
    },
]


class ToolExecutor:
    def __init__(self, settings: Settings, browser: GA6Browser, state: StateStore) -> None:
        self.settings = settings
        self.browser = browser
        self.state = state

    async def execute(self, name: str, args: dict[str, Any]) -> ToolResult:
        try:
            res = await self._dispatch(name, args or {})
            if isinstance(res, ToolResult):
                return res
            text = json.dumps(res, ensure_ascii=False, default=str)
        except Exception as exc:
            text = json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        if len(text) > 16000:
            text = text[:16000] + "... [truncated]"
        return ToolResult(text=text)

    async def _dispatch(self, name: str, args: dict[str, Any]) -> Any:
        if name == "ga6_read_question2":
            return await self.browser.refresh_and_read_q2()

        if name == "ga6_submit_question2":
            return await self.browser.submit_q2(
                answer=str(args["answer"]),
                input_name=args.get("input_name"),
                click_check=bool(args.get("click_check", True)),
                click_save=bool(args.get("click_save", False)),
            )

        if name == "browser_open":
            return await self.browser.open_url(str(args["url"]))

        if name == "browser_screenshot":
            meta, png_bytes = await self.browser.screenshot(
                target=str(args.get("target", "work")),
                selector=args.get("selector"),
                filename=str(args.get("filename", "chart.png")),
            )
            return ToolResult(
                text=json.dumps(meta),
                image_b64=self.browser.encode_png_b64(png_bytes),
                image_caption=f"Screenshot ({meta['saved_path']}) from {meta['url']}",
            )

        if name == "browser_eval_js":
            val = await self.browser.eval_js(str(args["script"]), target=str(args.get("target", "work")))
            return {"result": val}

        if name == "browser_click":
            return await self.browser.click_selector(str(args["selector"]), target=str(args.get("target", "work")))

        if name == "http_fetch":
            async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
                resp = await client.request(str(args.get("method", "GET")).upper(), str(args["url"]))
                return {
                    "status_code": resp.status_code,
                    "url": str(resp.url),
                    "body": resp.text[:12000],
                }

        if name == "run_python":
            code = str(args["code"])
            lowered = code.lower()
            if ".env" in lowered or "storage_state" in lowered:
                return {"error": "Access to .env and storage_state files is blocked."}

            timeout = min(max(int(args.get("timeout_seconds", 30)), 1), 60)
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", dir=self.settings.workspace_dir, encoding="utf-8", delete=False
            ) as tmp:
                tmp.write(code)
                script_path = Path(tmp.name)
            try:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    str(script_path),
                    cwd=str(self.settings.workspace_dir),
                    env=_sanitized_env(),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                return {
                    "returncode": proc.returncode,
                    "stdout": stdout_b.decode("utf-8", errors="replace")[:8000],
                    "stderr": stderr_b.decode("utf-8", errors="replace")[:4000],
                }
            finally:
                script_path.unlink(missing_ok=True)

        if name == "workspace_list":
            ws = self.settings.workspace_dir
            return {"files": [str(p.relative_to(ws)) for p in sorted(ws.rglob("*")) if p.is_file()][:200]}

        if name == "workspace_read":
            target = _resolve_workspace_path(self.settings.workspace_dir, str(args["path"]))
            return {"path": target.name, "content": target.read_text(encoding="utf-8")[:12000]}

        if name == "workspace_write":
            target = _resolve_workspace_path(self.settings.workspace_dir, str(args["path"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(args["content"]), encoding="utf-8")
            return {"written": str(target.relative_to(self.settings.workspace_dir))}

        if name == "github_publish_files":
            return await self._github_publish(
                files=args["files"],
                commit_message=str(args.get("commit_message", "Publish GA6 chart files")),
                enable_pages=bool(args.get("enable_pages", True)),
            )

        if name == "mark_completed":
            self.state.mark_completed(float(args["score"]), str(args["summary"]))
            return {"ok": True}

        raise ValueError(f"Unknown tool: {name}")

    async def _github_publish(
        self,
        files: list[dict[str, Any]],
        commit_message: str,
        enable_pages: bool,
    ) -> dict[str, Any]:
        if not self.settings.github_token or not self.settings.github_repo:
            raise RuntimeError("GITHUB_TOKEN and GITHUB_REPO must be set in .env")
        if "/" not in self.settings.github_repo:
            raise ValueError("GITHUB_REPO must be formatted as 'owner/repo'")

        owner, repo = self.settings.github_repo.split("/", 1)
        branch = self.settings.github_branch
        if self.settings.dry_run:
            return {
                "dry_run": True,
                "repo": self.settings.github_repo,
                "paths": [f["path"] for f in files],
                "pages_url": f"https://{owner}.github.io/{repo}/",
            }

        headers = {
            "Authorization": f"Bearer {self.settings.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            repo_resp = await client.get(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
            if repo_resp.status_code == 404:
                create_resp = await client.post(
                    "https://api.github.com/user/repos",
                    headers=headers,
                    json={"name": repo, "private": False, "auto_init": True},
                )
                create_resp.raise_for_status()
            else:
                repo_resp.raise_for_status()

            published: list[dict[str, str]] = []
            for item in files:
                repo_path = str(item["path"]).lstrip("/")
                if "workspace_path" in item and item["workspace_path"]:
                    raw_bytes = _resolve_workspace_path(self.settings.workspace_dir, str(item["workspace_path"])).read_bytes()
                else:
                    raw_bytes = str(item.get("content", "")).encode("utf-8")

                api_url = f"https://api.github.com/repos/{owner}/{repo}/contents/{repo_path}"
                existing = await client.get(api_url, headers=headers, params={"ref": branch})
                body: dict[str, Any] = {
                    "message": commit_message,
                    "content": base64.b64encode(raw_bytes).decode("ascii"),
                    "branch": branch,
                }
                if existing.status_code == 200:
                    body["sha"] = existing.json()["sha"]

                put_resp = await client.put(api_url, headers=headers, json=body)
                put_resp.raise_for_status()
                published.append(
                    {
                        "path": repo_path,
                        "blob_url": f"https://github.com/{owner}/{repo}/blob/{branch}/{repo_path}",
                        "raw_url": f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{repo_path}",
                        "pages_url": f"https://{owner}.github.io/{repo}/{repo_path}",
                    }
                )

            pages_url = f"https://{owner}.github.io/{repo}/"
            if enable_pages:
                pages_resp = await client.post(
                    f"https://api.github.com/repos/{owner}/{repo}/pages",
                    headers=headers,
                    json={"source": {"branch": branch, "path": "/"}},
                )
                if pages_resp.status_code in {200, 201}:
                    pages_url = pages_resp.json().get("html_url", pages_url)
                elif pages_resp.status_code not in {409, 422}:
                    pages_resp.raise_for_status()

        return {
            "repo_url": f"https://github.com/{owner}/{repo}",
            "pages_url": pages_url,
            "files": published,
        }
