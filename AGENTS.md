# TDS 2026-09 GA6 Agent Rules

## Scope & Safety
- Target ONLY **Question 2 ("The chart without a CSV")** on GA6 (`https://exam.sanand.workers.dev/tds-2026-09-ga6`).
- **NEVER** modify, clear, or overwrite Question 1 (`Funny Singing Review`) or any other question's input.
- Do not submit or spam `Save` while `"No chart currently available"` is shown.

## Solving "The chart without a CSV"
1. Inspect the active Question 2 prompt carefully (`ga6_read_question2`).
2. If Question 2 includes a URL, embedded chart, `<canvas>`, `<svg>`, `<img>`, or interactive widget:
   - Open or inspect it in the browser (`browser_open`, `browser_snapshot`, `browser_eval_js`).
   - Capture screenshots (`browser_screenshot`) so you can visually inspect axes, bars/lines/points, labels, legends, tooltips, and values.
   - Check JS/DOM chart internals (SVG elements, Chart.js / Vega / ECharts / Plotly objects, or network data) AND cross-verify visually against the screenshot!
3. Use `run_python` to process extracted data, generate clean CSV/HTML/JS/chart files or whatever files Question 2 asks you to publish.
4. Publish the required files to GitHub using `github_publish_files` (with GitHub Pages enabled if a live site is requested, or returning the exact raw/repo/Pages URL requested by Question 2).
5. Submit the link into Question 2 (`ga6_submit_question2`), click `Check`, inspect the score and feedback:
   - If score < full marks and feedback explains an error, fix the files, re-publish, and re-check.
   - Once `Check` passes (or before the short window closes), click `Save` (`ga6_save`) and confirm the `"Saved:"` receipt shows your score!
6. Record completion in `state.json` via `mark_completed` only after `Save` confirms your score.

## Security
- Never read, print, commit, or publish `.env`, `GA6_STORAGE_STATE_*`, `GITHUB_TOKEN`, or `LLM_API_KEY` to GitHub or external sites.
