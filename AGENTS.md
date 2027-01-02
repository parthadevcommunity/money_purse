# Agent Rules

These rules apply to every AI agent that works in this repository
(Freebuff, Codex, Cursor, Claude Code, and any other tool).
The goal is simple: no work and no conversation is lost.

## 0. Ask before you act

- Ask the user before you edit files, run jobs, delete data, or push.
- Always state the plan first. Do not start work until the user confirms.
- State the plan and wait for a yes. Do nothing until the user confirms.

## 1. Start of every session

1. Read `CHAT_SUMMARY.md`.
2. Read `docs/conversation-log.md` (last ~200 lines is enough).
3. Read `README.md` when the task touches data pipelines.
4. Check `git status` before you edit files.

## 2. End of every session

Append one entry to `docs/conversation-log.md`.
Use `scripts/log_session.py` or write the block by hand.
Each entry must have:

- Date and time (Asia/Kolkata).
- One-line goal.
- What changed (files and tables).
- What was checked and the result.
- What is still open or blocked.
- The next step.

If a session produces a big analysis, also write it as a standalone
file under `docs/` and link it from the log entry.

## 3. Save conversations in Markdown and DOCX

- The source of truth is Markdown. Keep it in `docs/`.
- To make a `.docx` copy, run `python3 scripts/md_to_docx.py <file.md>`.
- Do not edit the `.docx` by hand. Regenerate it from the Markdown.

## 4. Do not lose data

- Never fill missing values with zero. Write `NULL` and record the reason.
- Keep the source, period, unit, and fetch time for every value.
- Do not delete rows you did not create. Mark them instead.
- Keep raw snapshots before you transform them.

## 5. Time and money conventions

- Store every timestamp in the database as ISO 8601 UTC.
- Show times to the user in IST (Asia/Kolkata).
- Store money in INR crore and say so in the column or JSON key.
- Never guess a currency or a share count.

## 6. News conventions

- Keep one row per post. Use the source post id as the primary key.
- Keep `published_at`, `scraped_at`, `source`, `url`, and `text`.
- Add `symbols` (comma-separated tickers) when you can link a post to stocks.
- Store a short `summary` when the full text is too long.
- A failed fetch is data too: record the error and the attempt time.

## 7. Checks

- Run the smallest check that covers the change.
- For Python edits, run `python3 -m py_compile <file>`.
- For data edits, run one focused SQL query and show the result.
- Say clearly what you did not check.

## 7a. Setup instructions for a fresh clone

- When you add a Python package, system tool, model, or data file, update
  `README.md` (section "New machine setup (fresh clone)") and
  `scripts/setup_all.sh` in the same change.
- A clone must work after: `pip install -r requirements.txt` and
  `./scripts/setup_all.sh`, then copy or rebuild data as README says.

## 8. Secrets

- Keep API keys in `.env`. Never commit `.env`.
- Never print a key, token, or password in chat or logs.

## 9. File map

- `CHAT_SUMMARY.md`: short rolling project state.
- `docs/conversation-log.md`: append-only list of AI sessions.
- `docs/project-audit-and-roadmap.md`: analysis and plan.
- `docs/llm-data-guide.md`: where an LLM gets each kind of stock data.
- `docs/data-contract.md`: how to store data for fast AI use.
- `scripts/md_to_docx.py`: Markdown to DOCX converter.
- `scripts/log_session.py`: appends a dated entry to the log.

## 10. Update `CHAT_SUMMARY.md`

After a session that changes project state, add a short dated section
to `CHAT_SUMMARY.md`. Keep it factual and under 20 lines.
