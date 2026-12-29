# Concall transcript parser

## What it does

`market_analytics/tools/concall_parser.py` reads concall transcript PDFs and splits
them into speaker turns and question-answer pairs.

It writes two tables:

- `concall_segments`: one row per speaker turn. Columns: concall_id, seq,
  section, speaker, role, text, text_chars, page_start, page_end, parsed_at.
- `concall_qa`: one row per analyst question and the management answer that
  follows it. Columns: concall_id, seq, section, question_speaker,
  question_firm, question_text, question_chars, answer_speakers, answer_text,
  answer_chars, parsed_at.

Dry run is the default. Add `--apply` to write rows.

    python3 -m market_analytics.tools.concall_parser parse --symbols TCS RELIANCE INFY --apply
    python3 -m market_analytics.tools.concall_parser turns --symbol TCS --quarter 2026-09-30 --limit 10
    python3 -m market_analytics.tools.concall_parser qa --symbol TCS --quarter 2026-09-30 --limit 5

## How it works

1. Read PDF lines with page, text, and bold flag (`_pdf_lines`).
2. Drop repeated page headers and noise lines.
3. Find participant lists (corporate participants and analysts) to learn
   management and analyst names.
4. Find the transcript body after a "Transcript:" or "PRESENTATION" line.
5. Detect section headings: earnings (or analyst) calls and media calls.
6. Detect speaker headings using layout and text patterns:
   - bold names
   - colon labels such as `Name: text`
   - dash labels such as `Name – Title` or `Name - Firm`
   - `Questioner (name – firm)` and `Moderator` labels
7. Group lines into turns.
8. Mark Q&A start and pair analyst questions with management answers.
9. Save turns and Q&A pairs.

## Improvements made

- Bold detection now uses any bold span in a line, not only the first span.
- Speaker detection now handles dash labels such as `Name – Title` and
  `Name - Firm`.
- Q&A start detection now matches more phrases, including
  "We will now begin the Q&A session", "next question comes from", and
  "first question from the line of".
- Q&A start also falls back to the first non-management speaker after
  management turns.
- Media-section Q&A is now included instead of being skipped.

## Test results on 10 more large-cap companies

Tested on HDFCBANK, ICICIBANK, SBIN, BHARTIARTL, ITC, LT, AXISBANK,
KOTAKBANK, SUNPHARMA, and MARUTI (2 quarters each).

Worked well on PDF transcripts with standard layouts:
- HDFCBANK: 78 and 73 turns, 21 and 16 Q&A pairs.
- ICICIBANK: 149 and 168 turns, 38 and 26 Q&A pairs.
- BHARTIARTL: 118 and 98 turns, 31 and 17 Q&A pairs.
- SUNPHARMA: 117 and 135 turns, 37 and 42 Q&A pairs.

Did not work well or at all:
- AXISBANK, KOTAKBANK, LT: NSE PDFs were short cover letters or links,
  not full transcripts.
- SBIN, MARUTI, ITC: only YouTube transcripts were available; the parser
  supports PDF files only.

## Limits

- The parser reads PDF files only. YouTube transcript text stored in the
  database is not parsed into turns.
- Very short or cover-letter PDFs do not contain speaker turns.
- Layouts that do not use bold speaker labels or colon/dash labels may
  not be detected.
- Media-call Q&A is now included, so journalist questions may appear
  in `concall_qa`.
