# TDS 2026-09 GA6 Autonomous Agent

Autonomous Playwright + Multimodal LLM agent for GA6 Question 2 (**"The chart without a CSV"**).

## Credit Isolation Strategy (Protects Your Project 2 Bot!)
- **Hosting**: Deploy `tds-ga6-agent` **separately** from your Project 2 Railway account (since Playwright Chromium uses ~300–600 MB RAM). Use either:
  - A **separate free account** (e.g. second Railway trial / Koyeb), **OR**
  - A **free Linux VM** (Oracle Cloud Always Free / AWS EC2 Free Tier) running Docker.
- **LLM Quota**: Uses **Google AI Studio (`gemini-2.5-flash`)** by default (separate free quota from AI Pipe, with native vision to visually read charts!) and makes **zero LLM calls** while `"No chart currently available"` is shown.

## Setup
1. Install dependencies & Chromium locally:
   ```powershell
   cd c:\Users\khand\Downloads\tds-ga6-agent
   uv sync
   uv run playwright install chromium
   ```
2. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
   Fill in:
   - `LLM_API_KEY` (free key from https://aistudio.google.com/apikey)
   - `GITHUB_TOKEN` (fine-grained PAT with **Contents: Read & Write** + **Pages: Write** on `GITHUB_REPO`)
   - `GITHUB_REPO` (e.g. `rishab-khandelwal-1011/tds-ga6-chart`)
3. Sign in to GA6 once in a real browser to capture your Google session:
   ```powershell
   uv run ga6-auth
   ```
   Copy the printed `GA6_STORAGE_STATE_B64=...` into `.env` (and into your cloud host's Variables).
4. Test safely once:
   ```powershell
   uv run ga6-agent --dry-run --once
   ```
5. Deploy via `Dockerfile` (push to a **private** GitHub repo, never committing `.env` or `data/`).
