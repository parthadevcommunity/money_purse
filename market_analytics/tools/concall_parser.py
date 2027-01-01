"""Parse concall transcript PDFs into speaker turns and Q&A pairs.

The parser is generic: it uses PDF text layout (line breaks and bold fonts)
and text patterns, not per-company rules. It writes two tables:

- ``concall_segments``: one row per speaker turn (speaker, role, text).
- ``concall_qa``: one row per analyst question and the management answer
  that follows it (earnings call sections only).

Dry run is the default. Add ``--apply`` to write rows.

    python3 -m market_analytics.tools.concall_parser parse --symbols TCS RELIANCE INFY --apply
    python3 -m market_analytics.tools.concall_parser turns --symbol TCS --quarter 2026-09-30 --limit 10
    python3 -m market_analytics.tools.concall_parser qa --symbol TCS --quarter 2026-09-30 --limit 5
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"

SPEAKER_WORD = r"(?:[A-Z][A-Za-z.'’\-]*|[A-Z])"
NAME_RX = re.compile(
    rf"^(?:(?:Mr|Ms|Mrs|Sh|Shri|Dr)\.?\s+)?"
    rf"{SPEAKER_WORD}(?:\s+{SPEAKER_WORD}){{0,4}}$"
)
BAD_NAME_WORDS = {
    "transcript", "transcripts", "presentation", "presentations", "questions",
    "question", "session", "participants", "analysts", "analyst", "journalists",
    "highlights", "conclusion", "disclaimer", "introduction", "welcome",
    "earnings", "conference", "call", "media", "event", "contents", "index",
    "management", "comment", "comments", "opening", "closing", "notes",
    "meeting", "video", "link", "audio", "webcast", "duration", "participants",
    "note",
}
BAD_COLON_PREFIXES = {
    "sub", "subject", "date", "encl", "enclosure", "note", "ref", "re",
    "attention", "to", "from", "cc", "bcc", "duration", "venue", "time",
    "contact", "copy", "tel", "fax", "website", "email", "scrip", "symbol",
    "dear", "sirs", "madam", "yours", "thank", "thanks", "transcript",
    "presentation", "q&a", "q&a session", "call participants", "media",
    "meeting video", "meeting audio", "presentation link", "call participants",
}
MODERATOR_RX = re.compile(r"^(?:moderator|operator|coordinator|host)$", re.I)
TITLE_RX = re.compile(
    r"\b(chief executive|chief financial|chief operating|managing director|"
    r"executive director|director|president|vice president|head|controller|"
    r"company secretary|founder|chairman|ceo|cfo|coo|md)\b",
    re.I,
)
TIMESTAMP_RX = re.compile(
    r"^(.{2,90}?)\s+(\d{1,2}:\d{2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2}:\d{2})\b\s*(.*)$"
)
QA_HEADING_RX = re.compile(
    r"^(?:Q\s*&\s*A|Question\s*(?:and|&)\s*Answer)\s*(?:Session)?\b", re.I
)
QA_START_RX = re.compile(
    r"(?:begin|open|start|take)\s+(?:up\s+)?(?:the\s+|our\s+)?(?:with\s+)?(?:the\s+)?"
    r"(?:question[\s-]*(?:and|&)[\s-]*answer\s+session|"
    r"(?:the\s+)?line for questions|(?:the\s+)?floor for questions|"
    r"first question)|"
    r"first question (?:is )?from (?:the line of|the floor)|"
    r"next question (?:comes|is)?\s+from (?:the line of|the floor)?|"
    r"(?:we (?:will|shall) now (?:begin|open|start))",
    re.I,
)
SECTION_RULES = (
    (re.compile(r"\b(?:earnings|analyst)\s+(?:conference\s+)?call\b|"
                r"\banalyst meet\b", re.I), "earnings"),
    (re.compile(r"\b(?:media\s+conference\s+call|press\s+conference\s+call|"
                r"\bmedia\s+call\b)", re.I), "media"),
)
DESIGNATION_RX = re.compile(
    r"\b(chief|officer|director|head|president|controller|company secretary|"
    r"manager|partner|vice president|general manager)\b", re.I
)
TURN_START_RX = re.compile(r"^(?:Transcript|PRESENTATION)\s*:?\s*$", re.I)
COURTESY_RX = re.compile(
    r"^\s*(?:thanks?|thank you|got it|understood|noted|okay|ok|sure|yes|no|"
    r"right|alright|all right|great|good|perfect|excellent|that'?s helpful|"
    r"that is helpful|appreciate|i appreciate|makes sense|fair enough|"
    r"very well|all the best|best of luck|good luck)\b", re.I
)
QUESTION_RX = re.compile(
    r"\?|\b(?:could you|can you|would you|will you|why|how|what|when|where|"
    r"which|any update|any comment|your view|your thought|talk about|"
    r"comment on|clarify|first question|second question|last question|"
    r"one more question|my question (?:is|on|about)|have one question|"
    r"have a question|one question on|next question)\b",
    re.I,
)
CLOSING_RX = re.compile(
    r"(?:all the best|best of luck|good luck|wish you|that'?s it for me|"
    r"that is it for me|thanks? for (?:your time|taking|answering)|"
    r"thank you (?:so much|for (?:your time|taking|answering))|"
    r"thanks for your time)",
    re.I,
)


def _canon_name(name: str) -> str:
    name = re.sub(r"^(?:Mr|Ms|Mrs|Sh|Shri|Dr)\.?\s+", "", name.strip(), flags=re.I)
    name = " ".join(name.replace(":", " ").split())
    return name.strip(" ,.-")


def _is_name(text: str) -> bool:
    text = text.strip().rstrip(":")
    if not 2 <= len(text) <= 50:
        return False
    if ":" in text or any(ch.isdigit() for ch in text):
        return False
    words = text.split()
    if not 1 <= len(words) <= 5:
        return False
    if any(word.lower().strip(".,") in BAD_NAME_WORDS for word in words):
        return False
    return bool(NAME_RX.match(text))


def _is_designation(text: str) -> bool:
    text = text.strip()
    if len(text) > 110 or text.endswith("."):
        return False
    return bool(DESIGNATION_RX.search(text)) and len(text.split()) <= 10


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS concall_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concall_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            section TEXT,
            speaker TEXT NOT NULL,
            role TEXT NOT NULL,
            text TEXT NOT NULL,
            text_chars INTEGER NOT NULL,
            page_start INTEGER,
            page_end INTEGER,
            parsed_at TEXT NOT NULL,
            UNIQUE(concall_id, seq)
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS concall_qa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concall_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            section TEXT,
            question_speaker TEXT,
            question_firm TEXT,
            question_text TEXT NOT NULL,
            question_chars INTEGER NOT NULL,
            answer_speakers TEXT,
            answer_text TEXT,
            answer_chars INTEGER,
            parsed_at TEXT NOT NULL,
            UNIQUE(concall_id, seq)
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_concall_segments_call "
        "ON concall_segments(concall_id, seq)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_concall_qa_call ON concall_qa(concall_id, seq)"
    )
    db.commit()


def _pdf_lines(path: Path) -> list[dict[str, Any]]:
    """Return lines with page, text, bold flag. Drops repeated page headers."""
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:  # older PyMuPDF
        import fitz  # type: ignore
    doc = fitz.open(path)
    raw: list[dict[str, Any]] = []
    pages = doc.page_count
    try:
        for pno, page in enumerate(doc):
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    text = "".join(span.get("text", "") for span in spans)
                    text = (text.replace("\u2060", "").replace("\u200b", "")
                                .replace("\ufeff", "").replace("\xa0", " ").strip())
                    if not text:
                        continue
                    bold = any(
                        bool(span.get("flags", 0) & 16)
                        or "Bold" in span.get("font", "")
                        for span in spans
                    )
                    raw.append({"page": pno + 1, "text": text, "bold": bold})
    finally:
        doc.close()

    def noise(text: str) -> bool:
        if re.match(r"^(?:Page\s+)?\d+(?:\s+of\s+\d+)?$", text, re.I):
            return True
        if text.startswith("External Document ©") or text.startswith("©"):
            return True
        return False

    kept = [line for line in raw if not noise(line["text"])]
    page_counts: dict[str, set[int]] = {}
    for line in kept:
        if line["bold"] or len(line["text"]) > 120:
            continue
        page_counts.setdefault(line["text"], set()).add(line["page"])
    threshold = max(2, int(pages * 0.5))
    repeated = {text for text, seen in page_counts.items() if len(seen) >= threshold}
    return [line for line in kept if not (not line["bold"] and line["text"] in repeated)]


def _section_heading(text: str, bold: bool) -> str | None:
    if not bold or len(text) > 140:
        return None
    for pattern, name in SECTION_RULES:
        if pattern.search(text):
            return name
    return None


def _heading(
    text: str, bold: bool, next_text: str, mgmt_known: set[str],
    in_qa: bool = False,
) -> dict[str, Any] | None:
    """Return a speaker heading, a marker, or None for a body line."""
    if text.lstrip().startswith(("•", "●", "▪", "-")):
        return None
    if QA_HEADING_RX.match(text) and (bold or len(text) < 80):
        return {"marker": "qa_start"}

    # Explicit speaker labels work even when the PDF does not mark them bold.
    match = re.match(r"^Questioner\s*\((.+?)\)\s*:?\s*(.*)$", text, re.I)
    if match:
        body = match.group(1).strip()
        parts = re.split(r"\s*(?:[–—]|,\s*|\s-\s)\s*", body, maxsplit=1)
        name = _canon_name(parts[0])
        firm = parts[1].strip() if len(parts) > 1 else None
        return {
            "speaker": name, "firm": firm, "hint": "analyst",
            "inline": match.group(2).strip(), "style": "questioner",
        }

    match = re.match(r"^(?:Company\s+Speaker|Management)\s*\((.+?)\)\s*:?\s*(.*)$",
                     text, re.I)
    if match:
        return {
            "speaker": _canon_name(match.group(1)), "hint": "management",
            "inline": match.group(2).strip(), "style": "company_speaker",
        }

    # Colon speaker labels (Name: text) work even without bold in NSE transcripts.
    match = re.match(r"^([^:]{1,50}):\s*(.*)$", text)
    if match and not bold:
        raw_name = match.group(1).strip()
        if (raw_name.lower().strip() not in BAD_COLON_PREFIXES
                and _is_name(raw_name)):
            return {
                "speaker": _canon_name(raw_name), "hint": None,
                "inline": match.group(2).strip(), "style": "colon",
            }

    if bold:
        match = TIMESTAMP_RX.match(text)
        if match:
            name = match.group(1).strip()
            topic = match.group(4).strip()
            return {
                "speaker": _canon_name(name),
                "hint": None,
                "inline": "",
                "topic": topic,
                "style": "timestamp",
            }

        match = re.match(r"^(?:Analyst|Questioner)\s*:?\s*$", text, re.I)
        if match:
            return {"speaker": "Analyst", "hint": "analyst", "inline": "",
                    "style": "role_heading"}

        if MODERATOR_RX.match(text.rstrip(":")):
            return {"speaker": "Moderator", "hint": "moderator", "inline": "",
                    "style": "moderator"}

        if re.match(r"^Moderator\s*:", text, re.I):
            return {
                "speaker": "Moderator", "hint": "moderator",
                "inline": re.sub(r"^Moderator\s*:\s*", "", text, flags=re.I),
                "style": "moderator",
            }

        match = re.match(r"^([^:]{1,50}):\s*(.*)$", text)
        if match:
            raw_name = match.group(1).strip()
            if (raw_name.lower().strip() not in BAD_COLON_PREFIXES
                    and _is_name(raw_name)):
                return {
                    "speaker": _canon_name(raw_name), "hint": None,
                    "inline": match.group(2).strip(), "style": "colon",
                }

        # Speaker lines such as "Soumen Ray – Group Chief Financial Officer, ..."
        # or "Piyush Choudhary - HSBC".
        match = re.match(r"^(.+?)\s*[-–—]\s*(.+)$", text)
        if match:
            raw_name = match.group(1).strip()
            rest = match.group(2).strip()
            if _is_name(raw_name):
                if rest.lower() in ("moderator", "operator", "host", "coordinator"):
                    return {
                        "speaker": "Moderator", "hint": "moderator",
                        "inline": "", "style": "dash",
                    }
                return {
                    "speaker": _canon_name(raw_name), "hint": None,
                    "inline": "", "style": "dash",
                }

        single_word = len(text.split()) == 1
        if (_is_name(text)
                and not (single_word and _canon_name(text) not in mgmt_known)
                and (len(next_text) >= 50 or in_qa
                     or _canon_name(text) in mgmt_known)
                and not _is_designation(next_text)):
            honorific = bool(re.match(
                r"^(?:Sh|Shri|Mr|Ms|Mrs|Dr)\.?\s+", text, re.I
            ))
            return {
                "speaker": _canon_name(text),
                "hint": "management" if honorific else None,
                "inline": "",
                "style": "name_only",
            }
    return None


def _is_courtesy(text: str) -> bool:
    """True for closing turns such as "Thank you, all the best." (not a question)."""
    text = " ".join(text.split())
    if len(text) > 320:
        return False
    if "?" in text or QUESTION_RX.search(text):
        return False
    if COURTESY_RX.match(text):
        return True
    return bool(
        len(text) <= 220
        and CLOSING_RX.search(text)
        and re.match(r"^(?:hi|hello|well|all right|okay|ok|so|yes|yeah|thanks|"
                     r"thank|i appreciate)", text, re.I)
    )


def parse_pdf(path: Path) -> dict[str, Any]:
    """Parse one PDF into turns, speakers, and Q&A pairs."""
    lines = _pdf_lines(path)
    texts = [line["text"] for line in lines]
    total_text = " ".join(texts)
    if len(total_text) < 2000:
        raise ValueError(
            f"PDF too short ({len(total_text)} chars); likely a cover letter. "
            f"Skipping."
        )

    # Participant lists: name line followed by a designation / firm line.
    participant_mgmt: set[str] = set()
    participant_analyst: set[str] = set()
    skip_indices: set[int] = set()
    list_mode: str | None = None
    for index, line in enumerate(lines):
        text = line["text"].strip()
        upper = text.upper().rstrip(":")
        if line["bold"] and "CORPORATE PARTICIPANT" in upper:
            list_mode = "mgmt"
            skip_indices.add(index)
            continue
        if line["bold"] and re.match(
            r"^(?:JOURNALISTS|ANALYSTS|MEDIA)(?:\s+PARTICIPANTS)?\s*:?\s*$", upper
        ):
            list_mode = "analyst"
            skip_indices.add(index)
            continue
        if _section_heading(text, True) or (line["bold"] and MODERATOR_RX.match(text.rstrip(":"))):
            list_mode = None
            if line["bold"] and MODERATOR_RX.match(text.rstrip(":")):
                continue
        if list_mode and line["bold"] and _is_name(text) and index + 1 < len(lines):
            next_line = lines[index + 1]
            is_entry = (
                not next_line["bold"]
                and len(next_line["text"]) <= 85
                and not next_line["text"].startswith("External")
            )
            if is_entry:
                name = _canon_name(text)
                if list_mode == "mgmt":
                    participant_mgmt.add(name)
                elif name not in participant_mgmt:
                    participant_analyst.add(name)
                skip_indices.add(index)
                skip_indices.add(index + 1)
                continue
            # A bold name followed by a long body is a speaker, not a list entry.
            list_mode = None

    # Prose titles such as "Mr. K Krithivasan, Chief Executive Officer ...".
    prose_mgmt: set[str] = set()
    for index, text in enumerate(texts):
        window = " ".join(texts[index:index + 3])
        for match in re.finditer(
            r"(?:Mr\.?|Ms\.?|Mrs\.?|Shri|Sh)\s+"
            r"([A-Z][A-Za-z.'’\-]*(?:\s+(?:[A-Z][A-Za-z.'’\-]*|[A-Z])){0,4})"
            r"\s*[,–\-]\s*([^.;]{3,90})",
            window,
        ):
            name, role = match.group(1), match.group(2)
            if TITLE_RX.search(role):
                prose_mgmt.add(_canon_name(name))
                # Keep the multi-line title scan working on single lines too.
    management = participant_mgmt | prose_mgmt

    # Start at the transcript body when a "Transcript:" or "PRESENTATION" line
    # exists. This skips the cover letter and the cover-page TOC.
    start_index = 0
    for index, line in enumerate(lines):
        text = line["text"].strip()
        upper = text.upper()
        if (not line["bold"] and TURN_START_RX.match(text)) or (
            line["bold"] and upper == "PRESENTATION"
        ) or (
            "EARNINGS" in upper and "TRANSCRIPT" in upper and len(text) < 80
        ) or (
            upper.endswith("TRANSCRIPT") and len(text) < 80
        ):
            start_index = index + 1
            break
    parse_lines = [line for idx, line in enumerate(lines) if idx >= start_index and idx not in skip_indices]

    turns: list[dict[str, Any]] = []
    section: str | None = None
    section_qa = False
    current: dict[str, Any] | None = None
    mgmt_known: set[str] = set(management)

    def close_turn() -> None:
        nonlocal current
        if current is not None:
            body = " ".join(current["parts"]).strip()
            if body:
                turns.append(
                    {
                        "seq": len(turns) + 1,
                        "section": current["section"],
                        "speaker": current["speaker"],
                        "hint": current["hint"],
                        "qa": current["qa"],
                        "text": body,
                        "page_start": current["page"],
                        "page_end": current["page_end"],
                    }
                )
            current = None

    for index, line in enumerate(parse_lines):
        text = line["text"].strip()
        next_text = (
            parse_lines[index + 1]["text"].strip()
            if index + 1 < len(parse_lines) else ""
        )

        new_section = _section_heading(text, line["bold"])
        if new_section:
            close_turn()
            current = None
            if new_section != section:
                section = new_section
                section_qa = False
            continue

        heading = _heading(text, line["bold"], next_text, mgmt_known,
                           in_qa=section_qa)
        if heading and "marker" in heading:
            close_turn()
            current = None
            section_qa = True
            continue

        if heading:
            close_turn()
            if (participant_mgmt  # only use this heuristic when we have a reliable list
                    and not section_qa and len(turns) > 0
                    and heading["speaker"] not in ("Moderator",)
                    and heading["speaker"] not in management
                    and heading["speaker"] not in participant_mgmt
                    and heading.get("hint") not in ("management", "moderator")):
                section_qa = True
            current = {
                "speaker": heading["speaker"],
                "hint": heading.get("hint"),
                "firm": heading.get("firm"),
                "section": section,
                "qa": section_qa,
                "parts": [],
                "page": line["page"],
                "page_end": line["page"],
                "style": heading.get("style"),
            }
            if (not section_qa and not MODERATOR_RX.match(heading["speaker"])
                    and heading.get("hint") not in ("analyst", "moderator")):
                mgmt_known.add(heading["speaker"])
            if heading.get("hint") == "management":
                mgmt_known.add(heading["speaker"])
            if heading.get("topic"):
                current["topic"] = heading["topic"]
            inline = heading.get("inline") or ""
            if inline:
                current["parts"].append(inline)
            if not section_qa and QA_START_RX.search(inline or ""):
                section_qa = True
            if not section_qa and QA_START_RX.search(text):
                section_qa = True
            current["qa"] = section_qa
            continue

        if current is not None:
            current["parts"].append(text)
            if not section_qa and QA_START_RX.search(text):
                section_qa = True
            current["page_end"] = line["page"]
        # Lines before the first speaker are cover letter text and are skipped.

    close_turn()

    # Presentation speakers (non-moderator turns before Q&A starts) are management.
    # This also covers calls where the intro does not list names with titles.
    for turn in turns:
        if (turn["section"] != "media" and not turn["qa"]
                and not MODERATOR_RX.match(turn["speaker"])
                and turn.get("hint") not in ("analyst", "moderator")):
            management.add(turn["speaker"])

    # When no bold participant list was found (common in NSE transcripts),
    # use the speakers identified during parsing as management.
    management = management | mgmt_known

    # Roles: moderator, explicit hints, participant lists, then Q&A phase.
    for turn in turns:
        speaker = turn["speaker"]
        hint = turn.get("hint")
        if MODERATOR_RX.match(speaker) or hint == "moderator":
            role = "moderator"
        elif hint == "analyst" or speaker in participant_analyst:
            role = "analyst"
        elif hint == "management" or speaker in management:
            role = "management"
        elif not turn["qa"] and turn["section"] != "media":
            role = "management"
        else:
            role = "analyst"
        turn["role"] = role

    # Also rebuild qa_start per section for Q&A pairs.
    qa_pairs: list[dict[str, Any]] = []
    qa_active = False
    current_section: str | None = None
    current_pair: dict[str, Any] | None = None

    def close_pair() -> None:
        nonlocal current_pair
        if current_pair is not None:
            answer_text = " ".join(current_pair.pop("answer_parts")).strip()
            current_pair["answer_text"] = answer_text or None
            current_pair["answer_chars"] = len(answer_text)
            current_pair["answer_speakers"] = ", ".join(current_pair.pop("answer_names")) or None
            current_pair["question_chars"] = len(current_pair["question_text"])
            qa_pairs.append(current_pair)
            current_pair = None

    for turn in turns:
        if turn["section"] != current_section:
            close_pair()
            current_section = turn["section"]
            qa_active = False
        role = turn["role"]
        if role == "analyst" or turn.get("hint") == "analyst":
            if _is_courtesy(turn["text"]):
                continue
            if not qa_active:
                qa_active = True
            if (current_pair is not None and not current_pair["answer_parts"]
                    and current_pair["section"] == turn["section"]):
                # A follow-up or a repeat after an audio check before any answer.
                if turn["speaker"] != current_pair["question_speaker"]:
                    current_pair["question_speaker"] += ", " + turn["speaker"]
                current_pair["question_text"] += " " + turn["text"]
                continue
            close_pair()
            current_pair = {
                "seq": len(qa_pairs) + 1,
                "section": turn["section"],
                "question_speaker": turn["speaker"],
                "question_firm": None,
                "question_text": turn["text"],
                "answer_parts": [],
                "answer_names": [],
            }
        elif role == "management" and qa_active and current_pair is not None:
            current_pair["answer_parts"].append(turn["text"])
            if turn["speaker"] not in current_pair["answer_names"]:
                current_pair["answer_names"].append(turn["speaker"])
    close_pair()

    # Fill question firm from headings when the heading carried it.
    firm_by_speaker: dict[str, str] = {}
    # (Headings are stored in order; recover firms from raw lines for Questioner.)
    for index, line in enumerate(lines):
        match = re.match(r"^Questioner\s*\((.+?)\)", line["text"], re.I)
        if match:
            parts = re.split(r"\s*(?:[–—]|,\s*|\s-\s)\s*", match.group(1), maxsplit=1)
            if len(parts) > 1:
                firm_by_speaker[_canon_name(parts[0])] = parts[1].strip()
    for pair in qa_pairs:
        pair["question_firm"] = firm_by_speaker.get(pair["question_speaker"])

    role_counts: dict[str, int] = {}
    for turn in turns:
        role_counts[turn["role"]] = role_counts.get(turn["role"], 0) + 1
    earnings_turns = [t for t in turns if t["section"] != "media"]
    speakers = sorted({t["speaker"] for t in turns if t["role"] != "moderator"})
    stats = {
        "pages": lines[-1]["page"] if lines else 0,
        "turns": len(turns),
        "earnings_turns": len(earnings_turns),
        "speakers": len(speakers),
        "roles": role_counts,
        "qa_pairs": len(qa_pairs),
        "qa_with_answer": sum(1 for p in qa_pairs if p.get("answer_text")),
        "management_names": sorted(management),
        "sections": sorted({t["section"] or "main" for t in turns}),
        "labeled_chars": sum(len(t["text"]) for t in turns),
        "total_chars": sum(len(line["text"]) for line in lines),
    }
    stats["labeled_ratio"] = (
        round(stats["labeled_chars"] / stats["total_chars"], 2)
        if stats["total_chars"] else 0.0
    )
    return {"turns": turns, "qa": qa_pairs, "stats": stats}


def parse_text(text: str, chunk_size: int = 8) -> dict[str, Any]:
    """Parse a plain-text transcript (e.g. YouTube) into turns.

    YouTube transcripts have no speaker labels. We split the text into
    sentences, group them into turns using 'thank you' and 'over to you'
    as turn boundaries, detect speaker names from introductions, and
    tag turns that contain a question mark as analyst questions.
    Q&A pairs are extracted when a question turn is followed by an answer.
    Falls back to fixed-size sentence chunks when no boundaries are found.
    """
    body = " ".join((text or "").split())
    if not body:
        return {"turns": [], "qa": [], "stats": {
            "pages": 1, "turns": 0, "earnings_turns": 0, "speakers": 0,
            "roles": {}, "qa_pairs": 0, "qa_with_answer": 0,
            "management_names": [], "sections": [], "labeled_chars": 0,
            "total_chars": 0, "labeled_ratio": 0.0,
        }}
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]

    # Group sentences into turns. A turn ends at 'thank you' or 'over to you'.
    boundary_phrases = (
        "thank you", "over to you", "next question", "question from",
        "moving on", "i'll take the next", "i will take the next",
        "from the line of", "next in line", "we'll take the next",
        "we will take the next", "back to you", "over to the next",
    )
    turns_text: list[str] = []
    current: list[str] = []
    for sentence in sentences:
        current.append(sentence)
        lower = sentence.lower()
        if any(phrase in lower for phrase in boundary_phrases):
            turns_text.append(" ".join(current))
            current = []
    if current:
        turns_text.append(" ".join(current))

    # If too few boundaries, try splitting on speaker introductions.
    if len(turns_text) <= 2 and len(sentences) > 20:
        intro_turns: list[str] = []
        current = []
        for sentence in sentences:
            current.append(sentence)
            lower = sentence.lower()
            if (re.search(r"(?:i'm|i am|this is|my name is)\s+[A-Z]", sentence)
                    or "from the line of" in lower
                    or "moderator" in lower):
                if len(current) > 3:
                    intro_turns.append(" ".join(current))
                    current = []
        if current:
            intro_turns.append(" ".join(current))
        if len(intro_turns) > len(turns_text):
            turns_text = intro_turns

    # Fall back to fixed-size chunks if no boundaries were found.
    if len(turns_text) <= 1 and len(sentences) > chunk_size:
        turns_text = []
        for i in range(0, len(sentences), chunk_size):
            turns_text.append(" ".join(sentences[i:i + chunk_size]))

    # Detect speaker names from introductions and 'from the line of X'.
    speaker_names: list[str] = []
    for chunk in turns_text:
        m = re.search(
            r"(?:I'm|I am|this is|my name is)\s+"
            r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})",
            chunk,
        )
        if m:
            name = m.group(1).strip()
            if name not in speaker_names:
                speaker_names.append(name)
    # Also detect analyst names from 'from the line of X'.
    for m in re.finditer(r"from the line of ([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})", body):
        name = m.group(1).strip()
        if name not in speaker_names:
            speaker_names.append(name)

    turns: list[dict[str, Any]] = []
    for index, chunk in enumerate(turns_text, 1):
        if not chunk.strip():
            continue
        has_question = "?" in chunk
        # Detect a speaker name in this chunk.
        speaker = "Transcript"
        for name in speaker_names:
            if name in chunk:
                speaker = name
                break
        # Analyst turns: contain 'from the line of' or are short questions.
        is_analyst = ("from the line of" in chunk.lower()
                      or (has_question and len(chunk) < 800
                          and "thank you" not in chunk.lower()[:50]))
        role = "analyst" if is_analyst else "management"
        # Fallback: use generic role name if no specific speaker found.
        if speaker == "Transcript":
            speaker = "Management" if role == "management" else "Analyst"
        turns.append({
            "seq": index,
            "section": "main",
            "speaker": speaker,
            "hint": None,
            "qa": has_question,
            "text": chunk,
            "page_start": 1,
            "page_end": 1,
            "role": role,
        })

    # Extract Q&A pairs: a question turn followed by an answer turn.
    qa_pairs: list[dict[str, Any]] = []
    current_pair: dict[str, Any] | None = None
    for turn in turns:
        if turn["role"] == "analyst" and turn.get("qa"):
            if current_pair is not None:
                answer_text = " ".join(current_pair.pop("answer_parts")).strip()
                current_pair["answer_text"] = answer_text or None
                current_pair["answer_chars"] = len(answer_text)
                current_pair["answer_speakers"] = current_pair.pop("answer_speaker")
                current_pair["question_chars"] = len(current_pair["question_text"])
                qa_pairs.append(current_pair)
                current_pair = None
            current_pair = {
                "seq": len(qa_pairs) + 1,
                "section": "main",
                "question_speaker": turn["speaker"],
                "question_firm": None,
                "question_text": turn["text"],
                "answer_parts": [],
                "answer_speaker": turn["speaker"],
            }
        elif turn["role"] == "management" and current_pair is not None:
            current_pair["answer_parts"].append(turn["text"])
            current_pair["answer_speaker"] = turn["speaker"]
    if current_pair is not None:
        answer_text = " ".join(current_pair.pop("answer_parts")).strip()
        current_pair["answer_text"] = answer_text or None
        current_pair["answer_chars"] = len(answer_text)
        current_pair["answer_speaker"] = current_pair.pop("answer_speaker")
        current_pair["question_chars"] = len(current_pair["question_text"])
        qa_pairs.append(current_pair)

    role_counts: dict[str, int] = {}
    for t in turns:
        role_counts[t["role"]] = role_counts.get(t["role"], 0) + 1
    stats = {
        "pages": 1,
        "turns": len(turns),
        "earnings_turns": len(turns),
        "speakers": len(speaker_names) if speaker_names else (1 if turns else 0),
        "roles": role_counts,
        "qa_pairs": len(qa_pairs),
        "qa_with_answer": sum(1 for p in qa_pairs if p.get("answer_text")),
        "management_names": speaker_names,
        "sections": ["main"] if turns else [],
        "labeled_chars": len(body),
        "total_chars": len(body),
    }
    stats["labeled_ratio"] = 1.0 if body else 0.0
    return {"turns": turns, "qa": qa_pairs, "stats": stats}


def _save_parse(db: sqlite3.Connection, concall_id: int, parsed: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.execute("DELETE FROM concall_segments WHERE concall_id=?", (concall_id,))
    db.execute("DELETE FROM concall_qa WHERE concall_id=?", (concall_id,))
    for turn in parsed["turns"]:
        db.execute(
            """INSERT INTO concall_segments(
                concall_id, seq, section, speaker, role, text, text_chars,
                page_start, page_end, parsed_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                concall_id, turn["seq"], turn["section"] or "main",
                turn["speaker"], turn["role"], turn["text"], len(turn["text"]),
                turn["page_start"], turn["page_end"], now,
            ),
        )
    for pair in parsed["qa"]:
        db.execute(
            """INSERT INTO concall_qa(
                concall_id, seq, section, question_speaker, question_firm,
                question_text, question_chars, answer_speakers, answer_text,
                answer_chars, parsed_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                concall_id, pair["seq"], pair["section"] or "main",
                pair["question_speaker"], pair["question_firm"],
                pair["question_text"], pair["question_chars"],
                pair["answer_speakers"], pair["answer_text"],
                pair["answer_chars"], now,
            ),
        )
    db.commit()


def _rows_for_symbols(db: sqlite3.Connection, symbols: list[str] | None,
                      symbol: str | None = None,
                      quarter: str | None = None) -> list[tuple[Any, ...]]:
    where = ["fetch_status='ok'", "local_path IS NOT NULL"]
    params: list[Any] = []
    if symbol:
        where.append("symbol=?")
        params.append(symbol.upper())
    if symbols:
        placeholders = ",".join("?" for _ in symbols)
        where.append(f"symbol IN ({placeholders})")
        params.extend(s.upper() for s in symbols)
    if quarter:
        where.append("quarter_end=?")
        params.append(quarter)
    return db.execute(
        f"SELECT id, symbol, quarter, fy, quarter_end, local_path, transcript_chars "
        f"FROM concall_transcripts WHERE {' AND '.join(where)} "
        f"ORDER BY symbol, quarter_end DESC",
        params,
    ).fetchall()


def cmd_parse(db: sqlite3.Connection, symbols: list[str] | None,
              apply: bool, show_turns: int) -> None:
    _ensure_schema(db)
    rows = _rows_for_symbols(db, symbols)
    if not rows:
        print("No transcript PDFs found. Run concalls run --apply first.")
        return
    for concall_id, symbol, quarter, fy, quarter_end, local_path, chars in rows:
        path = ROOT / local_path
        if not path.exists():
            print(f"{symbol} {quarter} {fy} ({quarter_end}): MISSING {local_path}")
            continue
        try:
            parsed = parse_pdf(path)
        except Exception as error:  # noqa: BLE001 - show the failed file
            print(f"{symbol} {quarter} {fy} ({quarter_end}): FAIL "
                  f"{type(error).__name__}: {error}")
            continue
        stats = parsed["stats"]
        roles = stats["roles"]
        print(
            f"{symbol} {quarter} {fy} ({quarter_end}): "
            f"turns={stats['turns']} "
            f"(mgmt={roles.get('management', 0)}, analyst={roles.get('analyst', 0)}, "
            f"mod={roles.get('moderator', 0)}) "
            f"qa={stats['qa_pairs']} (with_answer={stats['qa_with_answer']}) "
            f"speakers={stats['speakers']} labeled={stats['labeled_ratio']:.0%} "
            f"sections={','.join(stats['sections'])}"
        )
        if show_turns:
            for turn in parsed["turns"][:show_turns]:
                print(f"    [{turn['seq']}] {turn['role']}: {turn['speaker']}: "
                      f"{turn['text'][:110]}")
        if apply:
            _save_parse(db, concall_id, parsed)
    if apply:
        seg = db.execute("SELECT COUNT(*) FROM concall_segments").fetchone()[0]
        qa = db.execute("SELECT COUNT(*) FROM concall_qa").fetchone()[0]
        print(f"Saved: concall_segments={seg}, concall_qa={qa}")


def cmd_turns(db: sqlite3.Connection, symbol: str, quarter: str | None,
              limit: int) -> None:
    params: list[Any] = [symbol.upper()]
    where = "c.symbol=?"
    if quarter:
        where += " AND c.quarter_end=?"
        params.append(quarter)
    rows = db.execute(
        f"SELECT c.symbol, c.quarter_end, s.seq, s.section, s.role, s.speaker, "
        f"s.text FROM concall_segments s JOIN concall_transcripts c "
        f"ON c.id=s.concall_id WHERE {where} "
        f"ORDER BY c.quarter_end DESC, s.seq LIMIT ?",
        params + [limit],
    ).fetchall()
    if not rows:
        print("No turns found. Run parse --apply first.")
        return
    for symbol_name, quarter_end, seq, section, role, speaker, text in rows:
        print(f"{symbol_name} {quarter_end} #{seq} [{section or 'main'}|{role}] "
              f"{speaker}: {' '.join(text.split())[:180]}")


def cmd_qa(db: sqlite3.Connection, symbol: str, quarter: str | None,
           limit: int) -> None:
    params: list[Any] = [symbol.upper()]
    where = "c.symbol=?"
    if quarter:
        where += " AND c.quarter_end=?"
        params.append(quarter)
    rows = db.execute(
        f"SELECT c.symbol, c.quarter_end, q.seq, q.question_speaker, "
        f"q.question_firm, q.question_text, q.answer_speakers, q.answer_text "
        f"FROM concall_qa q JOIN concall_transcripts c ON c.id=q.concall_id "
        f"WHERE {where} ORDER BY c.quarter_end DESC, q.seq LIMIT ?",
        params + [limit],
    ).fetchall()
    if not rows:
        print("No Q&A pairs found. Run parse --apply first.")
        return
    for symbol_name, quarter_end, seq, qspk, firm, qtext, aspk, atext in rows:
        print(f"{symbol_name} {quarter_end} Q{seq} "
              f"{qspk}{' (' + firm + ')' if firm else ''}: "
              f"{' '.join((qtext or '').split())[:140]}")
        if atext:
            print(f"    A [{aspk}]: {' '.join(atext.split())[:160]}")
        else:
            print("    A: NO ANSWER TURN FOUND")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    sub = parser.add_subparsers(dest="command")
    parse_p = sub.add_parser("parse", help="Parse PDF transcripts into turns and Q&A")
    parse_p.add_argument("--symbols", nargs="+")
    parse_p.add_argument("--apply", action="store_true")
    parse_p.add_argument("--show-turns", type=int, default=0)
    turns_p = sub.add_parser("turns", help="Show parsed speaker turns")
    turns_p.add_argument("--symbol", required=True)
    turns_p.add_argument("--quarter")
    turns_p.add_argument("--limit", type=int, default=20)
    qa_p = sub.add_parser("qa", help="Show parsed Q&A pairs")
    qa_p.add_argument("--symbol", required=True)
    qa_p.add_argument("--quarter")
    qa_p.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 1
    db = sqlite3.connect(args.database, timeout=60)
    try:
        if args.command == "parse":
            cmd_parse(db, args.symbols, args.apply, args.show_turns)
        elif args.command == "turns":
            cmd_turns(db, args.symbol, args.quarter, args.limit)
        elif args.command == "qa":
            cmd_qa(db, args.symbol, args.quarter, args.limit)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
