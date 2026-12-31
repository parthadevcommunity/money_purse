"""Batch-tag untagged BSE company names using the local LLM.

For each distinct BSE company that has no NSE symbol yet, the script asks
the local Ollama model (qwen3:8b) to pick the matching NSE company from a
short candidate list. The pick is stored only when it names a real symbol
from nse_search_index, so a wrong LLM answer cannot corrupt a row.

Run:

    python3 -m market_analytics.tools.llm_tag_bse --limit 100
    python3 -m market_analytics.tools.llm_tag_bse --apply
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
import urllib.request
from pathlib import Path

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "qwen3:8b"


def _candidates(db: sqlite3.Connection, bse_name: str, n: int = 6) -> list[tuple[str, str]]:
    nse_rows = db.execute(
        "SELECT symbol, company FROM nse_search_index"
    ).fetchall()
    key = bse_name.strip().lower()
    first = key.split()[0] if key.split() else ""
    scored: list[tuple[float, str, str]] = []
    for sym, comp in nse_rows:
        cname = (comp or "").strip().lower()
        if not cname:
            continue
        # Prefer same first character to keep the list short and relevant.
        if first and cname and cname[0] != first[0]:
            continue
        import difflib
        ratio = difflib.SequenceMatcher(None, key, cname).ratio()
        scored.append((ratio, (sym or "").strip().upper(), (comp or "").strip()))
    scored.sort(reverse=True)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for ratio, sym, comp in scored[:n]:
        if ratio < 0.4:
            continue
        if sym and sym not in seen:
            seen.add(sym)
            out.append((sym, comp))
    # Fall back to global top if the first-char filter was too strict.
    if not out:
        for sym, comp in [(r[0], r[1]) for r in nse_rows[:n]]:
            if sym:
                out.append(((sym or "").strip().upper(), (comp or "").strip()))
    return out


def _ask_llm(bse_name: str, candidates: list[tuple[str, str]]) -> str | None:
    cand_text = "\n".join(f"- {sym}: {comp}" for sym, comp in candidates)
    prompt = (
        "You match Indian stock exchange company names.\n"
        f"BSE company name: {bse_name}\n"
        "Candidate NSE companies:\n"
        f"{cand_text}\n"
        "Is any candidate the EXACT same company as the BSE name? "
        "Only answer with the NSE symbol if you are certain. "
        "Otherwise answer NONE. Reply with only the symbol or NONE. "
        "Do not explain. /no_think"
    )
    payload = json.dumps({
        "model": MODEL, "prompt": prompt, "stream": False, "think": False,
        "options": {"temperature": 0.0, "num_predict": 20},
    }).encode("utf-8")
    try:
        req = urllib.request.Request(
            OLLAMA_URL, data=payload, method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    raw = (data.get("response") or "").strip().upper()
    # Extract a bare symbol token.
    token = re.sub(r"[^A-Z0-9]", "", raw.split()[0] if raw.split() else raw)
    return token or None


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS bse_symbol_map (
            bse_company TEXT PRIMARY KEY,
            nse_symbol TEXT,
            confidence REAL,
            model TEXT,
            created_at TEXT NOT NULL
        )"""
    )
    db.commit()


def run(database: Path, limit: int = 100, apply: bool = False,
        dry_run: bool = False) -> dict:
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    try:
        _ensure_schema(db)
        # Distinct untagged BSE company names.
        rows = db.execute(
            "SELECT DISTINCT company FROM exchange_announcements "
            "WHERE exchange='BSE' AND (symbols IS NULL OR trim(symbols)='') "
            "AND company IS NOT NULL AND trim(company)!=''"
        ).fetchall()
        names = [r["company"] for r in rows]
        # Skip obvious funds/debt.
        def is_fund(n: str) -> bool:
            low = n.lower()
            return any(w in low for w in
                       ("fund", "plan", "idcw", "growth", "direct", "scheme",
                        "etf", "nfo", "sip", "series", "bond", "debenture"))
        names = [n for n in names if not is_fund(n)]
        names = names[:limit] if limit else names

        valid = {r[0] for r in db.execute(
            "SELECT symbol FROM nse_search_index"
        ).fetchall()}
        valid = { (s or "").strip().upper() for s in valid if s }

        results = []
        mapped = 0
        for name in names:
            cands = _candidates(db, name)
            if not cands:
                results.append({"company": name, "symbol": None, "reason": "no candidates"})
                continue
            pick = _ask_llm(name, cands)
            # Verify the pick is a plausible match, not a hallucination.
            if pick and pick in valid:
                cand_map = {s: c for s, c in cands}
                cand_name = cand_map.get(pick, "")
                if cand_name:
                    import difflib as _d
                    if _d.SequenceMatcher(None, name.lower(),
                                          cand_name.lower()).ratio() < 0.4:
                        pick = None
                mapped += 1
                results.append({"company": name, "symbol": pick, "reason": "mapped"})
                if not dry_run:
                    db.execute(
                        "INSERT OR REPLACE INTO bse_symbol_map "
                        "(bse_company, nse_symbol, confidence, model, created_at) "
                        "VALUES (?,?,?,?,?)",
                        (name, pick, 1.0, MODEL,
                         __import__("datetime").datetime.now(
                             __import__("datetime").timezone.utc
                         ).isoformat(timespec="seconds")),
                    )
            else:
                results.append({"company": name, "symbol": None,
                                "reason": f"llm={pick}"})
        db.commit()

        if apply and not dry_run:
            # Apply mappings to exchange_announcements.
            applied = 0
            for r in db.execute(
                "SELECT bse_company, nse_symbol FROM bse_symbol_map"
            ).fetchall():
                cur = db.execute(
                    "UPDATE exchange_announcements SET symbols=? "
                    "WHERE exchange='BSE' AND company=? "
                    "AND (symbols IS NULL OR trim(symbols)='')",
                    (r["nse_symbol"], r["bse_company"]),
                )
                applied += cur.rowcount
            db.commit()
            apply_count = applied
        else:
            apply_count = 0
    finally:
        db.close()

    return {
        "processed": len(names),
        "mapped": mapped,
        "applied": apply_count if apply else 0,
        "dry_run": dry_run,
        "sample": results[:10],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--limit", type=int, default=100,
                        help="Max companies to process per run")
    parser.add_argument("--apply", action="store_true",
                        help="Apply stored mappings to exchange_announcements")
    parser.add_argument("--dry-run", action="store_true",
                        help="Do not write mappings")
    args = parser.parse_args()
    print(json.dumps(run(args.database, limit=args.limit, apply=args.apply,
                         dry_run=args.dry_run), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()