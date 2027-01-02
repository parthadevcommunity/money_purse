"""Local web app for fast search over the NSE ticker/company index."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from market_analytics import PROJECT_ROOT
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
from market_analytics.tools.nse_search_index import ensure_schema, build_index, search
from market_analytics.tools.research_context import build_context
from market_analytics.tools.concall_ai import (
    CompareError as ConcallCompareError,
    ask_question as ask_concall,
    run_compare as run_concall_compare,
    save_comparison as save_concall_comparison,
)
from market_analytics.tools.db_ask import ask_question as ask_database
from market_analytics.tools.concall_rag import answer_question as ask_rag
from market_analytics.tools.twitter_news import to_ist as _twitter_to_ist
from market_analytics.tools import ask_feedback
from market_analytics.tools import paper_trade
from market_analytics.tools import live_price

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
HTML = ROOT / "web" / "nse_search.html"
ASK_LOOP_HTML = ROOT / "web" / "ask_loop.html"
PAPER_TRADE_HTML = ROOT / "web" / "paper_trade.html"
DOCS = ROOT / "docs"
BACKTEST_STATE = ROOT / "logs" / "backtest-run.pid"
REFRESH_STATE = ROOT / "logs" / "daily-refresh-run.pid"


def _now_ist() -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%-d %b %Y, %-I:%M %p IST")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _backtest_pid() -> int | None:
    """Return the running backtest pid, or None when nothing runs."""
    import os
    import subprocess

    try:
        pid = int(BACKTEST_STATE.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    # A finished child of this server stays as a zombie, so check the state.
    try:
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return pid
    if not state or state.startswith("Z"):
        return None
    return pid


def _start_backtest() -> tuple[bool, str]:
    """Run the swing backtest in the background and save its JSON result."""
    import subprocess
    import sys

    if _backtest_pid():
        return False, "A backtest is already running."
    BACKTEST_STATE.parent.mkdir(parents=True, exist_ok=True)
    log = (ROOT / "logs" / "backtest-run.log").open("a", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "market_analytics.momentum.swing_backtest"],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    BACKTEST_STATE.write_text(str(process.pid))
    return True, f"Backtest started (pid {process.pid})."


def _refresh_pid() -> int | None:
    """Return the running daily refresh pid, or None when nothing runs."""
    import os
    import subprocess

    try:
        import market_analytics.scheduling.daily_refresh_publish as drp

        owner = drp.running_refresh()
        if owner:
            return int(owner.split()[0])
    except Exception:  # noqa: BLE001
        pass
    try:
        pid = int(REFRESH_STATE.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    try:
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return pid
    if not state or state.startswith("Z"):
        return None
    return pid


def _start_refresh() -> tuple[bool, str]:
    """Run the daily refresh in the background."""
    import subprocess
    import sys

    if _refresh_pid():
        return False, "A daily refresh is already running."
    REFRESH_STATE.parent.mkdir(parents=True, exist_ok=True)
    log = (ROOT / "logs" / "daily-refresh-run.log").open("a", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "daily_refresh_publish.py")],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    REFRESH_STATE.write_text(str(process.pid))
    return True, f"Daily refresh started (pid {process.pid})."


class NseSearchHandler(BaseHTTPRequestHandler):
    database_path: Path

    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)

        # Health check for monitoring and Docker.
        if route == "/api/health":
            self._respond_json(b'{"status":"ok"}')
            return

        # Portfolio management endpoints.
        if route == "/api/portfolio":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT symbol, added_at FROM portfolio_stocks ORDER BY added_at DESC"
                ).fetchall()
            finally:
                db.close()
            body = json.dumps({"symbols": [r["symbol"] for r in rows],
                               "items": [dict(r) for r in rows]}).encode()
            self._respond_json(body)
            return
        if route == "/api/portfolio/add":
            sym = query.get("symbol", [""])[0].strip().upper()
            if not sym:
                self._respond_json(json.dumps({"error": "symbol required"}).encode(), 400)
                return
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                db.execute(
                    "INSERT OR IGNORE INTO portfolio_stocks (symbol, added_at) VALUES (?, ?)",
                    (sym, datetime.now(timezone.utc).isoformat(timespec="seconds")),
                )
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({"ok": True, "symbol": sym}).encode())
            return
        if route == "/api/portfolio/remove":
            sym = query.get("symbol", [""])[0].strip().upper()
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                db.execute("DELETE FROM portfolio_stocks WHERE symbol = ?", (sym,))
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({"ok": True, "symbol": sym}).encode())
            return
        if route == "/api/portfolio/import-upstox":
            import os
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from market_analytics.tools.upstox_portfolio_import import load_local_env, HOLDINGS_URL, POSITIONS_URL, _get, _symbol_of
            load_local_env()
            token = os.environ.get("UPSTOX_ACCESS_TOKEN")
            if not token:
                self._respond_json(json.dumps({"error": "UPSTOX_ACCESS_TOKEN not set in .env"}).encode(), 400)
                return
            collected = {}
            for url, label in ((HOLDINGS_URL, "holdings"), (POSITIONS_URL, "positions")):
                try:
                    rows = _get(url, token)
                except Exception as exc:  # noqa: BLE001
                    self._respond_json(json.dumps({"error": f"{label}: {exc}"}).encode(), 500)
                    return
                for row in rows:
                    sym = _symbol_of(row)
                    if sym:
                        collected[sym] = row
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS portfolio_stocks ("
                    "symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)"
                )
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                added = 0
                for sym in collected:
                    cur = db.execute(
                        "INSERT OR IGNORE INTO portfolio_stocks (symbol, added_at) VALUES (?, ?)",
                        (sym, now),
                    )
                    added += cur.rowcount
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({
                "ok": True,
                "imported": added,
                "total": len(collected),
                "symbols": sorted(collected),
            }).encode())
            return
        if route == "/api/portfolio/import-angelone":
            import os
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from market_analytics.tools.angelone_portfolio_import import (
                load_local_env, login, fetch_holdings, _symbol_of, _public_ip,
            )
            load_local_env()
            api_key = os.environ.get("ANGEL_API_KEY")
            client_code = os.environ.get("ANGEL_CLIENT_CODE")
            password = os.environ.get("ANGEL_PASSWORD")
            totp = query.get("totp", [""])[0].strip()
            if not totp:
                totp = os.environ.get("ANGEL_TOTP")
            totp_secret = os.environ.get("ANGEL_TOTP_SECRET")
            if totp_secret and not totp:
                from market_analytics.tools.angelone_portfolio_import import totp_code
                totp = totp_code(totp_secret)
            if not (api_key and client_code and password and totp):
                self._respond_json(json.dumps({"error": "Angel One credentials or TOTP missing"}).encode(), 400)
                return
            public_ip = _public_ip()
            try:
                jwt = login(api_key, client_code, password, totp, public_ip)
                rows = fetch_holdings(api_key, jwt, public_ip)
            except Exception as exc:  # noqa: BLE001
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 500)
                return
            collected = {}
            for row in rows:
                sym = _symbol_of(row)
                if sym:
                    collected[sym] = row
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS portfolio_stocks ("
                    "symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)"
                )
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                added = 0
                for sym in collected:
                    cur = db.execute(
                        "INSERT OR IGNORE INTO portfolio_stocks (symbol, added_at) VALUES (?, ?)",
                        (sym, now),
                    )
                    added += cur.rowcount
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({
                "ok": True,
                "imported": added,
                "total": len(collected),
                "symbols": sorted(collected),
            }).encode())
            return

        # Paper trading endpoints (MegaBull-style, local).
        if route == "/api/paper/accounts":
            paper_trade.ensure_schema(self.database_path)
            body = json.dumps(paper_trade.list_accounts(self.database_path)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/account":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            body = json.dumps(paper_trade.account_summary(self.database_path, aid)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/account/create":
            name = query.get("name", [""])[0].strip()
            if not name:
                self._respond_json(json.dumps({"error": "name required"}).encode(), 400)
                return
            starting = query.get("starting_cash", [""])[0].strip()
            starting = float(starting) if starting else paper_trade.STARTING_CASH
            mode = query.get("mode", ["paper"])[0].strip() or "paper"
            start_date = query.get("start_date", [""])[0].strip() or None
            end_date = query.get("end_date", [""])[0].strip() or None
            try:
                res = paper_trade.create_account(self.database_path, name, starting, mode, start_date, end_date)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return
        if route == "/api/paper/account/delete":
            aid = query.get("account_id", [None])[0]
            if not aid:
                self._respond_json(json.dumps({"error": "account_id required"}).encode(), 400)
                return
            try:
                res = paper_trade.delete_account(self.database_path, int(aid))
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return
        if route == "/api/paper/ranks":
            paper_trade.ensure_schema(self.database_path)
            sym = query.get("symbol", [""])[0].strip().upper()
            if not sym:
                self._respond_json(json.dumps({"error": "symbol required"}).encode(), 400)
                return
            as_of = query.get("date", [None])[0]
            try:
                res = paper_trade.ranks(self.database_path, sym, as_of)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return
        if route == "/api/paper/backtest_variant":
            import subprocess
            import sys
            from pathlib import Path
            root = Path(self.database_path).resolve().parent
            key = query.get("key", [None])[0]
            cmd = [sys.executable, str(root / "market_analytics" / "momentum" / "run_all_variants.py")]
            if key:
                cmd += ["--keys", key]
            try:
                proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=590)
            except subprocess.TimeoutExpired:
                self._respond_json(json.dumps({"error": "timeout", "message": "backtest still running"}).encode(), 202)
                return
            result = {"returncode": proc.returncode, "stdout": proc.stdout[-3000:], "stderr": proc.stderr[-1000:]}
            if key:
                outpath = root / "docs" / "strategy-trades" / (key + "_trades.json")
                if outpath.exists():
                    try:
                        data = json.loads(outpath.read_text())
                        result["summary"] = data.get("summary")
                        result["trade_count"] = data.get("trade_count")
                    except Exception as exc:
                        result["parse_error"] = str(exc)
            self._respond_json(json.dumps(result).encode())
            return
        if route == "/api/paper/holdings":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            body = json.dumps(paper_trade.holdings(self.database_path, aid)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/orders":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            limit = int(query.get("limit", ["100"])[0])
            body = json.dumps(paper_trade.orders(self.database_path, aid, limit)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/price":
            sym = query.get("symbol", [""])[0].strip().upper()
            if not sym:
                self._respond_json(json.dumps({"error": "symbol required"}).encode(), 400)
                return
            td = query.get("trade_date", [None])[0]
            try:
                p = paper_trade.price(self.database_path, sym, td)
            except ValueError as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 404)
                return
            self._respond_json(json.dumps({"symbol": sym, "ltp": p, "tradeDate": td}).encode())
            return
        if route == "/api/paper/pnl":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            td = query.get("as_of_date", [None])[0]
            body = json.dumps(paper_trade.pnl(self.database_path, aid, td)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/realized_pnl":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            body = json.dumps(paper_trade.realized_pnl(self.database_path, aid)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/account_filter":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            body = json.dumps(paper_trade.account_filter(self.database_path, aid)).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/reset":
            paper_trade.ensure_schema(self.database_path)
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            body = json.dumps(paper_trade.reset(self.database_path, aid)).encode()
            self._respond_json(body)
            return
        if route == "/api/live-price":
            sym = query.get("symbol", [""])[0].strip().upper()
            if not sym:
                self._respond_json(json.dumps({"error": "symbol required"}).encode(), 400)
                return
            p = live_price.get_price(sym)
            if p is None:
                self._respond_json(json.dumps({"error": "price unavailable"}).encode(), 404)
                return
            self._respond_json(json.dumps({"symbol": sym, "price": p}).encode())
            return

        if route == "/api/paper/symbols":
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                rows = db.execute("SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol").fetchall()
            finally:
                db.close()
            body = json.dumps({"symbols": [r[0] for r in rows]}).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/filter_options":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                sectors = [r[0] for r in db.execute("SELECT DISTINCT sector FROM stock_classifications WHERE sector IS NOT NULL AND TRIM(sector)<>'' ORDER BY sector").fetchall()]
                caps = [r[0] for r in db.execute("SELECT DISTINCT category FROM market_cap_categories ORDER BY category").fetchall()]
            finally:
                db.close()
            body = json.dumps({"sectors": sectors, "market_cap_categories": caps}).encode()
            self._respond_json(body)
            return
        if route == "/api/paper/buy":
            sym = query.get("symbol", [""])[0].strip().upper()
            try:
                qty = int(query.get("qty", ["0"])[0])
            except ValueError:
                qty = 0
            limit_raw = query.get("limit", [""])[0].strip()
            limit = float(limit_raw) if limit_raw else None
            aid_raw = query.get("account_id", [""])[0].strip()
            aid = int(aid_raw) if aid_raw else None
            td = query.get("trade_date", [None])[0]
            strat = query.get("strategy", [None])[0]
            fd = query.get("filter_desc", [None])[0]
            try:
                res = paper_trade.buy(self.database_path, sym, qty, account_id=aid, limit=limit, trade_date=td, strategy=strat, filter_desc=fd)
            except (ValueError, Exception) as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return
        if route == "/api/paper/sell":
            sym = query.get("symbol", [""])[0].strip().upper()
            try:
                qty = int(query.get("qty", ["0"])[0])
            except ValueError:
                qty = 0
            limit_raw = query.get("limit", [""])[0].strip()
            limit = float(limit_raw) if limit_raw else None
            aid_raw = query.get("account_id", [""])[0].strip()
            aid = int(aid_raw) if aid_raw else None
            td = query.get("trade_date", [None])[0]
            strat = query.get("strategy", [None])[0]
            fd = query.get("filter_desc", [None])[0]
            try:
                res = paper_trade.sell(self.database_path, sym, qty, account_id=aid, limit=limit, trade_date=td, strategy=strat, filter_desc=fd)
            except (ValueError, Exception) as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return
        if route == "/api/paper/scenario":
            # Accepts JSON body via query param 'data' (base64) or POST-like query.
            # For simplicity, accept trades as comma-separated in query? No.
            # Instead, read from a temp approach: query param 'trades' as JSON string.
            import json as _j
            trades_raw = query.get("trades", [""])[0]
            try:
                trades = _j.loads(trades_raw)
            except Exception:
                self._respond_json(json.dumps({"error": "invalid trades JSON"}).encode(), 400)
                return
            name = query.get("name", [None])[0]
            sc = query.get("starting_cash", [""])[0].strip()
            starting = float(sc) if sc else paper_trade.STARTING_CASH
            try:
                res = paper_trade.run_scenario(self.database_path, trades, account_name=name, starting_cash=starting)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return

        if route == "/api/paper/scan":
            paper_trade.ensure_schema(self.database_path)
            mode = (query.get("mode", ["paper"])[0] or "paper").lower()
            start_date = query.get("start_date", [None])[0]
            end_date = query.get("end_date", [None])[0] or query.get("as_of", [None])[0]
            if mode == "backtest":
                if not start_date or not end_date:
                    self._respond_json(json.dumps({"error": "start_date and end_date required for backtest (YYYY-MM-DD)"}).encode(), 400)
                    return
            else:
                if not end_date:
                    import datetime as _dmod
                    end_date = _dmod.date.today().isoformat()
            if not end_date:
                self._respond_json(json.dumps({"error": "end_date required (YYYY-MM-DD)"}).encode(), 400)
                return
            filters = {}
            if start_date:
                filters["start_date"] = start_date
            def _qf(key, cast):
                v = query.get(key, [None])[0]
                if v is None or v == "":
                    return None
                try:
                    return cast(v)
                except Exception:
                    return None
            rsi_max = _qf("rsi_max", float)
            if rsi_max is not None: filters["rsi_max"] = rsi_max
            range_pos_max = _qf("range_pos_max", float)
            if range_pos_max is not None: filters["range_pos_max"] = range_pos_max
            mom10_max = _qf("mom10_max", float)
            if mom10_max is not None: filters["mom10_max"] = mom10_max
            mom6m_min = _qf("mom6m_min", float)
            if mom6m_min is not None: filters["mom6m_min"] = mom6m_min
            for key in ("require_ema50", "require_sma200", "growth_screen"):
                v = query.get(key, [None])[0]
                if v is not None and v != "":
                    filters[key] = v.lower() in ("1", "true", "yes")
            for key in ("market_cap_category", "sector"):
                v = query.get(key, [None])[0]
                if v is not None and v != "" and v.lower() != "all":
                    filters[key] = v
            for key, cast in (("market_cap_min", float), ("market_cap_max", float), ("volume_min", float), ("avg_volume_min", float)):
                v = _qf(key, cast)
                if v is not None:
                    filters[key] = v
            for key in ("mom_rank_max", "value_rank_max", "growth_rank_max"):
                v = _qf(key, int)
                if v is not None:
                    filters[key] = v
            rd = query.get("rank_date", [None])[0]
            if rd:
                filters["rank_date"] = rd
            try:
                rows = paper_trade.scan_entry_signals(self.database_path, end_date, filters)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps({"start_date": start_date, "end_date": end_date, "count": len(rows), "results": rows, "filters": filters}).encode())
            return
        if route == "/api/paper/sell_signals":
            paper_trade.ensure_schema(self.database_path)
            as_of = query.get("as_of", [None])[0]
            if not as_of:
                self._respond_json(json.dumps({"error": "as_of required (YYYY-MM-DD)"}).encode(), 400)
                return
            aid = query.get("account_id", [None])[0]
            aid = int(aid) if aid else None
            try:
                rows = paper_trade.sell_signals(self.database_path, as_of, aid)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps({"as_of": as_of, "results": rows}).encode())
            return
        if route == "/api/paper/run_backtest":
            paper_trade.ensure_schema(self.database_path)
            start_date = query.get("start_date", [None])[0]
            end_date = query.get("end_date", [None])[0]
            if not start_date or not end_date:
                self._respond_json(json.dumps({"error": "start_date and end_date required"}).encode(), 400)
                return
            name = query.get("name", ["backtest_run"])[0]
            try:
                qty = int(query.get("qty", ["1"])[0])
            except ValueError:
                qty = 1
            filters = {}
            def _qf(key, cast):
                v = query.get(key, [None])[0]
                if v is None or v == "":
                    return None
                try:
                    return cast(v)
                except Exception:
                    return None
            rsi_max = _qf("rsi_max", float)
            if rsi_max is not None: filters["rsi_max"] = rsi_max
            range_pos_max = _qf("range_pos_max", float)
            if range_pos_max is not None: filters["range_pos_max"] = range_pos_max
            mom10_max = _qf("mom10_max", float)
            if mom10_max is not None: filters["mom10_max"] = mom10_max
            mom6m_min = _qf("mom6m_min", float)
            if mom6m_min is not None: filters["mom6m_min"] = mom6m_min
            for key in ("require_ema50", "require_sma200", "growth_screen"):
                v = query.get(key, [None])[0]
                if v is not None and v != "":
                    filters[key] = v.lower() in ("1", "true", "yes")
            try:
                res = paper_trade.run_backtest(self.database_path, start_date, end_date, filters, account_name=name, qty=qty)
            except Exception as exc:
                self._respond_json(json.dumps({"error": str(exc)}).encode(), 400)
                return
            self._respond_json(json.dumps(res).encode())
            return

        if route == "/api/news/dates":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM trendlyne_news WHERE published_at_utc IS NOT NULL "
                    "ORDER BY day DESC"
                ).fetchall()
            finally:
                db.close()
            from datetime import datetime as _dt
            dates = []
            for (day,) in rows:
                try:
                    dates.append(_dt.strptime(day, "%Y-%m-%d").strftime("%d %b %Y"))
                except (TypeError, ValueError):
                    pass
            body = json.dumps({"dates": dates}).encode()
            self._respond_json(body)
            return

        if route == "/api/news":
            q = query.get("q", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            tagged = query.get("tagged", [""])[0].strip().lower() in ("1", "true", "yes")
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if q:
                    where.append("(title LIKE ? OR content LIKE ? OR category LIKE ? OR author LIKE ? OR published_at LIKE ?)")
                    params += [f"%{q}%"] * 5
                if date:
                    try:
                        from datetime import datetime as _dtp
                        day_iso = _dtp.strptime(date, "%d %b %Y").date().isoformat()
                    except ValueError:
                        day_iso = ""
                    if day_iso:
                        where.append(
                            "date(published_at_utc, '+330 minutes') = ?"
                        )
                        params.append(day_iso)
                if symbol:
                    where.append("symbols LIKE ?")
                    params.append(f"%{symbol}%")
                sql = (
                    "SELECT post_id, title, url, image_url, author, published_at, "
                    "category, content, published_at_utc, symbols, summary, "
                    "source, fetch_status, scraped_at, score, severity, rowid AS _sort_rowid "
                    "FROM trendlyne_news"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY rowid ASC"
                # limit applied after Python sort for news
                _limit = limit
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                for r in results:
                    c = r.get("content")
                    if c and len(c) > 300:
                        r["content"] = c[:300] + "…"
                # Sort by published date/time descending (latest first).
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    utc = r.get("published_at_utc")
                    if utc:
                        try:
                            return _dt.fromisoformat(utc)
                        except ValueError:
                            pass
                    pa = r.get("published_at") or ""
                    m = _re.search(r"(\d{1,2}) (\w{3}),? (\d{4}).*?(\d{1,2}):(\d{2}) (AM|PM)", pa)
                    if m:
                        day, mon, year, hh, mm, ap = m.groups()
                        try:
                            base = _dt.strptime(f"{day} {mon} {year}", "%d %b %Y")
                            h = int(hh); mnt = int(mm)
                            if ap == "PM" and h != 12:
                                h += 12
                            if ap == "AM" and h == 12:
                                h = 0
                            return base.replace(hour=h, minute=mnt)
                        except ValueError:
                            pass
                    m2 = _re.search(r"(\d{1,2}) (\w{3}),? (\d{4})", pa)
                    if m2:
                        try:
                            return _dt.strptime(f"{m2.group(1)} {m2.group(2)} {m2.group(3)}", "%d %b %Y")
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(
                    key=lambda r: (_key(r), r.get("_sort_rowid") or 0),
                    reverse=True,
                )
                for r in results:
                    r.pop("_sort_rowid", None)
                try:
                    severities = {
                        str(row[0]): row[1]
                        for row in db.execute(
                            "SELECT post_id, severity FROM news_alerts"
                        )
                    }
                except sqlite3.Error:
                    severities = {}
                for result in results:
                    if not result.get("severity"):
                        result["severity"] = severities.get(str(result.get("post_id")))
                if tagged:
                    results = [r for r in results if r.get("severity")]
                results = results[:_limit]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

        if route == "/api/twitter/dates":
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                rows = db.execute(
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM twitter_news WHERE published_at_utc IS NOT NULL "
                    "ORDER BY day DESC"
                ).fetchall()
            finally:
                db.close()
            from datetime import datetime as _dt
            dates = []
            for (day,) in rows:
                try:
                    dates.append(_dt.strptime(day, "%Y-%m-%d").strftime("%d %b %Y"))
                except (TypeError, ValueError):
                    pass
            self._respond_json(json.dumps({"dates": dates}).encode())
            return

        if route == "/api/twitter":
            q = query.get("q", [""])[0].strip()
            handle = query.get("handle", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            tagged = query.get("tagged", [""])[0].strip().lower() in ("1", "true", "yes")
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if q:
                    where.append(
                        "(text LIKE ? OR handle LIKE ? OR author LIKE ? "
                        "OR url LIKE ? OR published_at LIKE ?)"
                    )
                    params += [f"%{q}%"] * 5
                if handle:
                    where.append("handle = ?")
                    params.append(handle)
                if symbol:
                    where.append("symbols LIKE ?")
                    params.append(f"%{symbol}%")
                if date:
                    try:
                        from datetime import datetime as _dtp
                        day_iso = _dtp.strptime(date, "%d %b %Y").date().isoformat()
                    except ValueError:
                        day_iso = ""
                    if day_iso:
                        where.append(
                            "date(published_at_utc, '+330 minutes') = ?"
                        )
                        params.append(day_iso)
                sql = (
                    "SELECT post_id, handle, author, text, url, published_at, "
                    "scraped_at, published_at_utc, symbols, summary, source, "
                    "fetch_status, score, severity, rowid AS _sort_rowid FROM twitter_news"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                for _r in results:
                    _r["published_at"] = _twitter_to_ist(_r.get("published_at"))
                # Sort by published date/time descending (latest first).
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    utc = r.get("published_at_utc")
                    if utc:
                        try:
                            return _dt.fromisoformat(utc)
                        except ValueError:
                            pass
                    pa = r.get("published_at") or ""
                    m = _re.search(
                        r"(\w{3}) (\d{1,2}),? (\d{4}).*?(\d{1,2}):(\d{2}) (AM|PM)",
                        pa,
                    )
                    if m:
                        mon, day, year, hh, mm, ap = m.groups()
                        try:
                            base = _dt.strptime(
                                f"{day} {mon} {year}", "%d %b %Y"
                            )
                            h = int(hh); mnt = int(mm)
                            if ap == "PM" and h != 12:
                                h += 12
                            if ap == "AM" and h == 12:
                                h = 0
                            return base.replace(hour=h, minute=mnt)
                        except ValueError:
                            pass
                    m2 = _re.search(r"(\w{3}) (\d{1,2}),? (\d{4})", pa)
                    if m2:
                        try:
                            return _dt.strptime(
                                f"{m2.group(2)} {m2.group(1)} {m2.group(3)}",
                                "%d %b %Y",
                            )
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(
                    key=lambda r: (_key(r), r.get("_sort_rowid") or 0),
                    reverse=True,
                )
                for r in results:
                    r.pop("_sort_rowid", None)
                try:
                    severities = {
                        str(row[0]): row[1]
                        for row in db.execute(
                            "SELECT post_id, severity FROM news_alerts"
                        )
                    }
                except sqlite3.Error:
                    severities = {}
                for result in results:
                    if not result.get("severity"):
                        result["severity"] = severities.get(str(result.get("post_id")))
                if tagged:
                    results = [r for r in results if r.get("severity")]
                results = results[: max(1, min(limit, 500))]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

        if route == "/api/twitter/handles":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT DISTINCT handle FROM twitter_news "
                    "WHERE handle IS NOT NULL ORDER BY handle"
                ).fetchall()
            finally:
                db.close()
            body = json.dumps(
                {"handles": [r["handle"] for r in rows]}
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/telegram/dates":
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                rows = db.execute(
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM telegram_news WHERE published_at_utc IS NOT NULL "
                    "ORDER BY day DESC"
                ).fetchall()
            finally:
                db.close()
            from datetime import datetime as _dt
            dates = []
            for (day,) in rows:
                try:
                    dates.append(_dt.strptime(day, "%Y-%m-%d").strftime("%d %b %Y"))
                except (TypeError, ValueError):
                    pass
            self._respond_json(json.dumps({"dates": dates}).encode())
            return

        if route == "/api/telegram":
            q = query.get("q", [""])[0].strip()
            channel = query.get("channel", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            tagged = query.get("tagged", [""])[0].strip().lower() in ("1", "true", "yes")
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if q:
                    where.append(
                        "(text LIKE ? OR channel LIKE ? OR author LIKE ? "
                        "OR url LIKE ? OR published_at LIKE ?)"
                    )
                    params += [f"%{q}%"] * 5
                if channel:
                    where.append("channel = ?")
                    params.append(channel)
                if symbol:
                    where.append("symbols LIKE ?")
                    params.append(f"%{symbol}%")
                if date:
                    try:
                        from datetime import datetime as _dtp
                        day_iso = _dtp.strptime(date, "%d %b %Y").date().isoformat()
                    except ValueError:
                        day_iso = ""
                    if day_iso:
                        where.append(
                            "date(published_at_utc, '+330 minutes') = ?"
                        )
                        params.append(day_iso)
                sql = (
                    "SELECT post_id, channel, author, text, url, published_at, "
                    "scraped_at, published_at_utc, symbols, summary, source, "
                    "fetch_status, score, severity, rowid AS _sort_rowid FROM telegram_news"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    utc = r.get("published_at_utc")
                    if utc:
                        try:
                            return _dt.fromisoformat(utc)
                        except ValueError:
                            pass
                    pa = r.get("published_at") or ""
                    # ISO 8601, e.g. 2026-05-14T16:08:31+00:00
                    m = _re.search(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})", pa)
                    if m:
                        y, mo, d, hh, mm = m.groups()
                        try:
                            return _dt(int(y), int(mo), int(d), int(hh), int(mm))
                        except ValueError:
                            pass
                    m2 = _re.search(r"(\d{4})-(\d{2})-(\d{2})", pa)
                    if m2:
                        try:
                            return _dt.strptime(m2.group(0), "%Y-%m-%d")
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(
                    key=lambda r: (_key(r), r.get("_sort_rowid") or 0),
                    reverse=True,
                )
                for r in results:
                    r.pop("_sort_rowid", None)
                try:
                    severities = {
                        str(row[0]): row[1]
                        for row in db.execute(
                            "SELECT post_id, severity FROM news_alerts"
                        )
                    }
                except sqlite3.Error:
                    severities = {}
                for result in results:
                    if not result.get("severity"):
                        result["severity"] = severities.get(str(result.get("post_id")))
                if tagged:
                    results = [r for r in results if r.get("severity")]
                results = results[: max(1, min(limit, 500))]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

        if route == "/api/telegram/channels":
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT DISTINCT channel FROM telegram_news "
                    "WHERE channel IS NOT NULL ORDER BY channel"
                ).fetchall()
            finally:
                db.close()
            body = json.dumps(
                {"channels": [r["channel"] for r in rows]}
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/all-news/dates":
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                rows = db.execute(
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM trendlyne_news WHERE published_at_utc IS NOT NULL "
                    "UNION "
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM twitter_news WHERE published_at_utc IS NOT NULL "
                    "UNION "
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM telegram_news WHERE published_at_utc IS NOT NULL "
                    "UNION "
                    "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                    "FROM exchange_announcements WHERE published_at_utc IS NOT NULL "
                    "ORDER BY day DESC"
                ).fetchall()
            finally:
                db.close()
            from datetime import datetime as _dt
            dates = []
            for (day,) in rows:
                try:
                    dates.append(_dt.strptime(day, "%Y-%m-%d").strftime("%d %b %Y"))
                except (TypeError, ValueError):
                    pass
            self._respond_json(json.dumps({"dates": dates}).encode())
            return

        if route == "/api/all-news":
            q = query.get("q", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            tagged = query.get("tagged", [""])[0].strip().lower() in ("1", "true", "yes")
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                sql = """
                    WITH all_news AS (
                        SELECT post_id, 'trendlyne' AS source, title, content AS text,
                               author, url, published_at, published_at_utc, symbols,
                               summary, scraped_at, fetch_status, category AS channel,
                               score, severity, rowid AS _sort_rowid
                        FROM trendlyne_news
                        UNION ALL
                        SELECT post_id, 'twitter' AS source, NULL AS title, text,
                               author, url, published_at, published_at_utc, symbols,
                               summary, scraped_at, fetch_status, handle AS channel,
                               score, severity, rowid AS _sort_rowid
                        FROM twitter_news
                        UNION ALL
                        SELECT post_id, 'telegram' AS source, NULL AS title, text,
                               author, url, published_at, published_at_utc, symbols,
                               summary, scraped_at, fetch_status, channel,
                               score, severity, rowid AS _sort_rowid
                        FROM telegram_news
                        UNION ALL
                        SELECT post_id, COALESCE(source,'exchange') AS source,
                               title, text, company AS author, url,
                               published_at, published_at_utc, symbols,
                               summary, scraped_at, fetch_status, exchange AS channel,
                               score, severity, rowid AS _sort_rowid
                        FROM exchange_announcements
                    )
                    SELECT * FROM all_news
                """
                where = []
                params = []
                if q:
                    where.append(
                        "(COALESCE(title,'') LIKE ? OR COALESCE(text,'') LIKE ? "
                        "OR COALESCE(author,'') LIKE ? OR COALESCE(url,'') LIKE ? "
                        "OR COALESCE(channel,'') LIKE ? "
                        "OR COALESCE(published_at,'') LIKE ?)"
                    )
                    params += [f"%{q}%"] * 6
                if symbol:
                    where.append("COALESCE(symbols,'') LIKE ?")
                    params.append(f"%{symbol}%")
                if date:
                    try:
                        from datetime import datetime as _dtp
                        day_iso = _dtp.strptime(date, "%d %b %Y").date().isoformat()
                    except ValueError:
                        day_iso = ""
                    if day_iso:
                        where.append(
                            "date(published_at_utc, '+330 minutes') = ?"
                        )
                        params.append(day_iso)
                if where:
                    sql += " WHERE " + " AND ".join(where)
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                try:
                    severities = {
                        str(row[0]): row[1]
                        for row in db.execute(
                            "SELECT post_id, severity FROM news_alerts"
                        )
                    }
                except sqlite3.Error:
                    severities = {}
                for result in results:
                    if not result.get("severity"):
                        result["severity"] = severities.get(str(result.get("post_id")))
                if tagged:
                    results = [r for r in results if r.get("severity")]
                portfolio = query.get("portfolio", [""])[0].strip().lower() in ("1", "true", "yes")
                if portfolio:
                    pf_rows = db.execute("SELECT symbol FROM portfolio_stocks").fetchall()
                    pf_syms = {str(r[0]).upper() for r in pf_rows}
                    results = [
                        r for r in results
                        if any(
                            s.strip().upper() in pf_syms
                            for s in (r.get("symbols") or "").split(",")
                        )
                    ]
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    utc = r.get("published_at_utc")
                    if utc:
                        try:
                            return _dt.fromisoformat(utc)
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(
                    key=lambda r: (
                        _key(r), r.get("scraped_at") or "",
                        r.get("_sort_rowid") or 0,
                    ),
                    reverse=True,
                )
                for r in results:
                    r.pop("_sort_rowid", None)
                results = results[: max(1, min(limit, 500))]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

        if route == "/api/exchange/dates":
            ex = (query.get("exchange", [""])[0] or "").strip().lower()
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                if ex in ("nse", "bse"):
                    rows = db.execute(
                        "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                        "FROM exchange_announcements WHERE published_at_utc IS NOT NULL "
                        "AND lower(COALESCE(source,exchange)) = ? ORDER BY day DESC",
                        (ex,),
                    ).fetchall()
                else:
                    rows = db.execute(
                        "SELECT DISTINCT date(published_at_utc, '+330 minutes') AS day "
                        "FROM exchange_announcements WHERE published_at_utc IS NOT NULL "
                        "ORDER BY day DESC"
                    ).fetchall()
            finally:
                db.close()
            from datetime import datetime as _dt
            dates = []
            for (day,) in rows:
                try:
                    dates.append(_dt.strptime(day, "%Y-%m-%d").strftime("%d %b %Y"))
                except (TypeError, ValueError):
                    pass
            self._respond_json(json.dumps({"dates": dates}).encode())
            return

        if route == "/api/exchange":
            ex = (query.get("exchange", [""])[0] or "").strip().lower()
            q = query.get("q", [""])[0].strip()
            date = query.get("date", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            tagged = query.get("tagged", [""])[0].strip().lower() in ("1", "true", "yes")
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if ex in ("nse", "bse"):
                    where.append("lower(COALESCE(source,exchange)) = ?")
                    params.append(ex)
                if q:
                    where.append(
                        "(COALESCE(title,'') LIKE ? OR COALESCE(text,'') LIKE ? "
                        "OR COALESCE(company,'') LIKE ? OR COALESCE(url,'') LIKE ?)"
                    )
                    params += [f"%{q}%"] * 4
                if symbol:
                    where.append("COALESCE(symbols,'') LIKE ?")
                    params.append(f"%{symbol}%")
                if date:
                    try:
                        from datetime import datetime as _dtp
                        day_iso = _dtp.strptime(date, "%d %b %Y").date().isoformat()
                    except ValueError:
                        day_iso = ""
                    if day_iso:
                        where.append("date(published_at_utc, '+330 minutes') = ?")
                        params.append(day_iso)
                sql = (
                    "SELECT post_id, exchange, symbol, company, title, text, url, "
                    "category, published_at, published_at_utc, symbols, summary, "
                    "source, scraped_at, fetch_status, score, severity, rowid AS _sort_rowid "
                    "FROM exchange_announcements"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                rows = db.execute(sql, params).fetchall()
                results = [dict(r) for r in rows]
                try:
                    severities = {
                        str(row[0]): row[1]
                        for row in db.execute(
                            "SELECT post_id, severity FROM news_alerts"
                        )
                    }
                except sqlite3.Error:
                    severities = {}
                for result in results:
                    if not result.get("severity"):
                        result["severity"] = severities.get(str(result.get("post_id")))
                if tagged:
                    results = [r for r in results if r.get("severity")]
                portfolio = query.get("portfolio", [""])[0].strip().lower() in ("1", "true", "yes")
                if portfolio:
                    pf_rows = db.execute("SELECT symbol FROM portfolio_stocks").fetchall()
                    pf_syms = {str(r[0]).upper() for r in pf_rows}
                    results = [
                        r for r in results
                        if any(
                            s.strip().upper() in pf_syms
                            for s in (r.get("symbols") or "").split(",")
                        )
                    ]
                import re as _re
                from datetime import datetime as _dt
                def _key(r):
                    utc = r.get("published_at_utc")
                    if utc:
                        try:
                            return _dt.fromisoformat(utc)
                        except ValueError:
                            pass
                    return _dt.min
                results.sort(
                    key=lambda r: (
                        _key(r), r.get("scraped_at") or "",
                        r.get("_sort_rowid") or 0,
                    ),
                    reverse=True,
                )
                for r in results:
                    r.pop("_sort_rowid", None)
                results = results[: max(1, min(limit, 500))]
            finally:
                db.close()
            body = json.dumps({"results": results}).encode()
            self._respond_json(body)
            return

        if route == "/api/concall":
            symbol = query.get("symbol", [""])[0].strip().upper()
            try:
                limit = int(query.get("limit", ["8"])[0])
            except ValueError:
                limit = 8
            limit = max(1, min(limit, 50))
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = "WHERE symbol=?" if symbol else ""
                params = [symbol] if symbol else []
                rows = db.execute(
                    "SELECT symbol, quarter_end, fy, quarter, filed_date, title, "
                    "source, source_url, transcript_chars, fetched_at, "
                    "fetch_status, fetch_error FROM concall_transcripts "
                    + where + " ORDER BY quarter_end DESC, symbol LIMIT ?",
                    params + [limit],
                ).fetchall()
                total = db.execute(
                    "SELECT COUNT(*) FROM concall_transcripts " + where, params
                ).fetchone()[0]
            except sqlite3.Error as error:
                db.close()
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            finally:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            body = json.dumps(
                {
                    "symbol": symbol or None,
                    "count": total,
                    "results": [dict(r) for r in rows],
                },
                ensure_ascii=False,
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/concall/search":
            q = query.get("q", [""])[0].strip()
            symbol = query.get("symbol", [""])[0].strip().upper()
            try:
                limit = int(query.get("limit", ["5"])[0])
            except ValueError:
                limit = 5
            limit = max(1, min(limit, 25))
            if not q:
                self._respond_json(
                    json.dumps({"error": "q is required"}).encode(), status=400
                )
                return
            import re as _re
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                try:
                    rows = db.execute(
                        "SELECT c.symbol, c.quarter, c.fy, c.quarter_end, c.source, "
                        "c.title, c.source_url, c.transcript_text "
                        "FROM concall_search s JOIN concall_transcripts c "
                        "ON c.id=s.rowid WHERE concall_search MATCH ?"
                        + (" AND c.symbol=?" if symbol else "")
                        + " LIMIT ?",
                        [q] + ([symbol] if symbol else []) + [limit],
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = db.execute(
                        "SELECT symbol, quarter, fy, quarter_end, source, title, "
                        "source_url, transcript_text FROM concall_transcripts "
                        "WHERE transcript_text LIKE ?"
                        + (" AND symbol=?" if symbol else "")
                        + " LIMIT ?",
                        [f"%{q}%"] + ([symbol] if symbol else []) + [limit],
                    ).fetchall()
            except sqlite3.Error as error:
                db.close()
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            finally:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            results = []
            for sym, quarter, fy, quarter_end, source, title, url, text in rows:
                match = _re.search(_re.escape(q), text or "", _re.I)
                start = max(0, (match.start() if match else 0) - 120)
                snippet = " ".join((text or "")[start:start + 300].split())
                results.append(
                    {
                        "symbol": sym, "quarter": quarter, "fy": fy,
                        "quarter_end": quarter_end, "source": source,
                        "title": title, "source_url": url, "snippet": snippet,
                    }
                )
            body = json.dumps(
                {"q": q, "symbol": symbol or None, "results": results},
                ensure_ascii=False,
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/context":
            symbol = query.get("symbol", [""])[0].strip().upper()
            if not symbol:
                self._respond_json(
                    json.dumps({"error": "symbol is required"}).encode(),
                    status=400,
                )
                return
            try:
                brief = build_context(symbol, self.database_path)
            except Exception as error:  # noqa: BLE001 - report, do not crash
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            status = 404 if brief.get("error") else 200
            self._respond_json(
                json.dumps(brief, ensure_ascii=False).encode(), status=status
            )
            return

        if route == "/api/system":
            self._respond_json(json.dumps(self._system_state(), ensure_ascii=False).encode())
            return

        if route == "/api/llm/health":
            import urllib.request
            try:
                req = urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=5)
                data = json.loads(req.read())
                version = data.get("version", "unknown")
                # Check if model is available.
                models_req = urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5)
                models_data = json.loads(models_req.read())
                model_names = [m.get("name", "") for m in models_data.get("models", [])]
                has_model = any("qwen3" in m for m in model_names)
                self._respond_json(json.dumps({
                    "ok": True,
                    "version": version,
                    "models": model_names,
                    "has_qwen3": has_model,
                }).encode())
            except Exception as e:
                self._respond_json(json.dumps({
                    "ok": False,
                    "error": str(e),
                }).encode())
            return

        if route == "/api/daemon/workers":
            # Set worker count for parallel_llm.
            try:
                n = int(query.get("n", ["3"])[0])
            except ValueError:
                n = 3
            n = max(1, min(n, 8))
            self._DAEMON_DEFS["parallel_llm"]["cmd"] = [
                "python3", "-u", "scripts/run_concall_llm_parallel.py", "--workers", str(n)
            ]
            self._respond_json(json.dumps({"ok": True, "workers": n}).encode())
            return

        if route == "/api/daemon/rag-workers":
            try:
                n = int(query.get("n", ["2"])[0])
            except ValueError:
                n = 2
            n = max(1, min(n, 8))
            self._DAEMON_DEFS["rag_summary"]["cmd"] = [
                "python3", "-u", "scripts/run_concall_rag_summary_parallel.py", "--workers", str(n)
            ]
            self._respond_json(json.dumps({"ok": True, "workers": n}).encode())
            return

        if route == "/api/daemon/stop":
            name = query.get("name", [""])[0].strip()
            ok, msg = self._stop_daemon(name)
            self._respond_json(json.dumps({"ok": ok, "message": msg}).encode())
            return

        if route == "/api/daemon/start":
            name = query.get("name", [""])[0].strip()
            ok, msg = self._start_daemon(name)
            self._respond_json(json.dumps({"ok": ok, "message": msg}).encode())
            return

        if route == "/api/daemons/pause":
            ok, msg = self._pause_all_daemons()
            self._respond_json(json.dumps({"ok": ok, "message": msg, "paused": True}).encode())
            return

        if route == "/api/daemons/resume":
            ok, msg = self._resume_all_daemons()
            self._respond_json(json.dumps({"ok": ok, "message": msg, "paused": False}).encode())
            return

        if route == "/api/pipelines":
            self._respond_json(json.dumps(self._pipeline_status()).encode())
            return

        if route == "/api/pipeline/run":
            name = query.get("name", [""])[0].strip()
            ok, msg = self._start_pipeline(name)
            self._respond_json(json.dumps({"ok": ok, "message": msg}).encode())
            return

        if route == "/api/log":
            name = query.get("name", [""])[0].strip()
            lines = int((query.get("lines") or ["50"])[0])
            lines = max(1, min(lines, 500))
            log_map = {
                "parallel_llm": "logs/concall_llm_parallel.log",
                "rag_summary": "logs/concall_rag_summary_all.log",
                "rag_summary_parallel": "logs/concall_rag_summary_parallel.log",
                "rag_background": "logs/rag_background.log",
                "rag_simple": "logs/rag_simple.log",
                "rag_bg_1": "logs/rag_bg_1.log",
                "rag_bg_2": "logs/rag_bg_2.log",
                "rag_bg_3": "logs/rag_bg_3.log",
                "llm_batch": "logs/concall_llm_all.log",
                "tag_daemon": "logs/news_llm_tag_daemon.log",
            }
            # Add pipeline stage logs dynamically.
            _defs = getattr(self, "_PIPELINE_DEFS", None)
            if _defs is None:
                _defs = _PIPELINE_DEFS if "_PIPELINE_DEFS" in globals() else {}
            for _pk, _info in (_defs or {}).items():
                for _st in _info.get("stages", []):
                    _log_rel = _st.get("log")
                    if _log_rel:
                        _safe = _st["name"].replace(" ", "_").replace("/", "-")
                        log_map[f"pipeline-{_pk}-{_safe}"] = _log_rel
                        log_map[f"pipeline-{_pk}-{_st['name']}"] = _log_rel
            if name not in log_map:
                self._respond_json(json.dumps({"error": "unknown log"}).encode(), status=400)
                return
            log_path = ROOT / log_map[name]
            if not log_path.exists():
                self._respond_json(json.dumps({"lines": [], "name": name}).encode())
                return
            try:
                with log_path.open("r", encoding="utf-8", errors="replace") as f:
                    all_lines = f.readlines()
                tail = [l.rstrip("\n") for l in all_lines[-lines:]]
                self._respond_json(json.dumps({"name": name, "lines": tail, "total": len(all_lines)}).encode())
            except OSError as e:
                self._respond_json(json.dumps({"error": str(e)}).encode(), status=500)
            return

        if route == "/api/news/untagged":
            params = parse_qs(urlparse(self.path).query)
            table = (params.get("table") or ["telegram_news"])[0]
            limit = int((params.get("limit") or ["20"])[0])
            if table not in ("trendlyne_news", "twitter_news", "telegram_news"):
                self._respond_json(json.dumps({"error": "bad table"}).encode(), status=400)
                return
            try:
                db = sqlite3.connect(self.database_path, timeout=30)
                db.row_factory = sqlite3.Row
                if table == "trendlyne_news":
                    text_col = "COALESCE(title,'') || ' ' || COALESCE(content,'')"
                else:
                    text_col = "COALESCE(text,'')"
                rows = db.execute(
                    f"SELECT post_id, {text_col} AS text, published_at, symbols, manual_tag_pending "
                    f"FROM {table} WHERE (symbols IS NULL OR symbols='' OR manual_tag_pending=1) "
                    f"ORDER BY published_at DESC LIMIT ?", (limit,)
                ).fetchall()
                out = [{"post_id": r["post_id"], "text": (r["text"] or "")[:300],
                        "published_at": r["published_at"], "symbols": r["symbols"],
                        "pending": r["manual_tag_pending"]} for r in rows]
                db.close()
                self._respond_json(json.dumps({"table": table, "rows": out}, ensure_ascii=False).encode())
            except Exception as e:
                self._respond_json(json.dumps({"error": str(e)}).encode(), status=500)
            return

        if route == "/api/news/tag":
            params = parse_qs(urlparse(self.path).query)
            table = (params.get("table") or [""])[0]
            post_id = (params.get("post_id") or [""])[0]
            symbols = (params.get("symbols") or [""])[0]
            if table not in ("trendlyne_news", "twitter_news", "telegram_news"):
                self._respond_json(json.dumps({"error": "bad table"}).encode(), status=400)
                return
            if not post_id or not symbols:
                self._respond_json(json.dumps({"error": "post_id and symbols required"}).encode(), status=400)
                return
            syms = [s.strip().upper() for s in symbols.split(",") if s.strip()]
            try:
                db = sqlite3.connect(self.database_path, timeout=30)
                db.row_factory = sqlite3.Row
                # ensure columns/table exist
                cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
                if "manual_tag_pending" not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN manual_tag_pending INTEGER NOT NULL DEFAULT 0")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS news_tag_feedback (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        table_name TEXT NOT NULL,
                        post_id TEXT NOT NULL,
                        text TEXT,
                        symbols TEXT NOT NULL,
                        source TEXT DEFAULT 'manual',
                        created_at TEXT NOT NULL
                    )"""
                )
                if table == "trendlyne_news":
                    text_col = "COALESCE(title,'') || ' ' || COALESCE(content,'')"
                else:
                    text_col = "COALESCE(text,'')"
                text = db.execute(
                    f"SELECT {text_col} FROM {table} WHERE post_id=?", (post_id,)
                ).fetchone()
                if text is None:
                    db.close()
                    self._respond_json(json.dumps({"error": "post_id not found"}).encode(), status=404)
                    return
                db.execute(
                    f"UPDATE {table} SET symbols=?, manual_tag_pending=0 WHERE post_id=?",
                    (",".join(syms), post_id),
                )
                from datetime import datetime, timezone
                db.execute(
                    "INSERT INTO news_tag_feedback (table_name, post_id, text, symbols, source, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (table, post_id, text[0], ",".join(syms), "manual",
                     datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")),
                )
                db.commit()
                db.close()
                self._respond_json(json.dumps({"ok": True, "table": table, "post_id": post_id, "symbols": syms}).encode())
            except Exception as e:
                self._respond_json(json.dumps({"error": str(e)}).encode(), status=500)
            return

        if route == "/api/news/bulk-tag":
            params = parse_qs(urlparse(self.path).query)
            table = (params.get("table") or [""])[0]
            symbols = (params.get("symbols") or [""])[0]
            post_ids = (params.get("post_ids") or [""])[0]
            if table not in ("trendlyne_news", "twitter_news", "telegram_news"):
                self._respond_json(json.dumps({"error": "bad table"}).encode(), status=400)
                return
            if not symbols or not post_ids:
                self._respond_json(json.dumps({"error": "symbols and post_ids required"}).encode(), status=400)
                return
            syms = [s.strip().upper() for s in symbols.split(",") if s.strip()]
            ids = [p.strip() for p in post_ids.split(",") if p.strip()]
            if not syms or not ids:
                self._respond_json(json.dumps({"error": "bad input"}).encode(), status=400)
                return
            sym_str = ",".join(syms)
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
                if "manual_tag_pending" not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN manual_tag_pending INTEGER NOT NULL DEFAULT 0")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS news_tag_feedback (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        table_name TEXT NOT NULL,
                        post_id TEXT NOT NULL,
                        text TEXT,
                        symbols TEXT NOT NULL,
                        source TEXT DEFAULT 'manual',
                        created_at TEXT NOT NULL
                    )"""
                )
                if table == "trendlyne_news":
                    text_col = "COALESCE(title,'') || ' ' || COALESCE(content,'')"
                else:
                    text_col = "COALESCE(text,'')"
                from datetime import datetime, timezone
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                tagged = 0
                for pid in ids:
                    text = db.execute(
                        f"SELECT {text_col} FROM {table} WHERE post_id=?", (pid,)
                    ).fetchone()
                    if text is None:
                        continue
                    db.execute(
                        f"UPDATE {table} SET symbols=?, manual_tag_pending=0 WHERE post_id=?",
                        (sym_str, pid),
                    )
                    db.execute(
                        "INSERT INTO news_tag_feedback (table_name, post_id, text, symbols, source, created_at) VALUES (?,?,?,?,?,?)",
                        (table, pid, text[0], sym_str, "manual_bulk", now),
                    )
                    tagged += 1
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({"ok": True, "table": table, "tagged": tagged, "symbols": sym_str}).encode())
            return

        if route == "/api/news/score":
            params = parse_qs(urlparse(self.path).query)
            table = (params.get("table") or [""])[0]
            post_id = (params.get("post_id") or [""])[0]
            score_str = params.get("score", [""])[0].strip()
            severity = params.get("severity", [""])[0].strip().lower()
            if table not in ("trendlyne_news", "twitter_news", "telegram_news", "exchange_announcements"):
                self._respond_json(json.dumps({"error": "bad table"}).encode(), status=400)
                return
            if not post_id:
                self._respond_json(json.dumps({"error": "post_id required"}).encode(), status=400)
                return
            try:
                score = float(score_str) if score_str else None
            except ValueError:
                self._respond_json(json.dumps({"error": "score must be a number"}).encode(), status=400)
                return
            if severity not in ("great", "worst", ""):
                self._respond_json(json.dumps({"error": "severity must be great or worst"}).encode(), status=400)
                return
            if not severity and score is not None:
                severity = "great" if score >= 0 else "worst"
            db = sqlite3.connect(self.database_path, timeout=30)
            try:
                cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
                if "score" not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN score REAL")
                if "severity" not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN severity TEXT")
                db.execute(
                    f"UPDATE {table} SET score=?, severity=? WHERE post_id=?",
                    (score, severity or None, post_id),
                )
                db.commit()
                # Also update news_alerts if an alert exists for this post
                db.execute(
                    "UPDATE news_alerts SET score=?, severity=? WHERE post_id=?",
                    (score, severity or None, post_id),
                )
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({"ok": True, "table": table, "post_id": post_id, "score": score, "severity": severity}).encode())
            return

        if route == "/api/alerts":
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            severity = query.get("severity", [""])[0].strip().lower()
            symbol = query.get("symbol", [""])[0].strip().upper()
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                where = []
                params = []
                if severity in ("great", "worst"):
                    where.append("severity = ?")
                    params.append(severity)
                if symbol:
                    where.append("symbol = ?")
                    params.append(symbol)
                sql = (
                    "SELECT id, created_at, post_id, source, symbol, severity, "
                    "score, impact, title, summary, url, published_at_utc, "
                    "sent, sent_log, sent_telegram, sent_ntfy "
                    "FROM news_alerts"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY id DESC LIMIT ?"
                params.append(limit)
                rows = db.execute(sql, params).fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    # Convert published_at_utc to IST for display
                    pub = d.get("published_at_utc")
                    if pub:
                        try:
                            from datetime import datetime as _dt
                            from zoneinfo import ZoneInfo
                            dt = _dt.fromisoformat(pub.replace("Z", "+00:00"))
                            d["published_at_ist"] = dt.astimezone(
                                ZoneInfo("Asia/Kolkata")
                            ).strftime("%d %b %Y, %I:%M %p IST")
                        except ValueError:
                            d["published_at_ist"] = pub
                    results.append(d)
            finally:
                db.close()
            body = json.dumps({"results": results, "count": len(results)}).encode()
            self._respond_json(body)
            return

        if route == "/api/alerts/score":
            params = parse_qs(urlparse(self.path).query)
            try:
                alert_id = int(params.get("id", [""])[0])
            except (ValueError, TypeError):
                self._respond_json(json.dumps({"error": "id required"}).encode(), status=400)
                return
            new_score_str = params.get("score", [""])[0].strip()
            new_severity = params.get("severity", [""])[0].strip().lower()
            reason = params.get("reason", [""])[0].strip()
            if new_severity not in ("great", "worst", ""):
                self._respond_json(json.dumps({"error": "severity must be great or worst"}).encode(), status=400)
                return
            try:
                new_score = float(new_score_str) if new_score_str else None
            except ValueError:
                self._respond_json(json.dumps({"error": "score must be a number"}).encode(), status=400)
                return
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                row = db.execute(
                    "SELECT id, post_id, symbol, score, severity FROM news_alerts WHERE id=?",
                    (alert_id,),
                ).fetchone()
                if row is None:
                    self._respond_json(json.dumps({"error": "alert not found"}).encode(), status=404)
                    return
                old_score = row["score"]
                old_severity = row["severity"]
                if new_score is None:
                    new_score = old_score
                if not new_severity:
                    new_severity = "great" if new_score >= 0 else "worst"
                # Determine severity from score if not explicitly set
                if new_severity not in ("great", "worst"):
                    new_severity = "great" if new_score >= 0 else "worst"
                db.execute(
                    "UPDATE news_alerts SET score=?, severity=? WHERE id=?",
                    (new_score, new_severity, alert_id),
                )
                from datetime import datetime, timezone
                db.execute(
                    "INSERT INTO alert_score_feedback (alert_id, post_id, symbol, "
                    "old_score, new_score, old_severity, new_severity, reason, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (alert_id, row["post_id"], row["symbol"], old_score,
                     new_score, old_severity, new_severity, reason,
                     datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")),
                )
                db.commit()
            finally:
                db.close()
            self._respond_json(json.dumps({
                "ok": True, "id": alert_id,
                "old_score": old_score, "new_score": new_score,
                "old_severity": old_severity, "new_severity": new_severity,
            }).encode())
            return

        if route == "/api/backtest":
            payload = _read_json(DOCS / "swing-backtest.json")
            body = json.dumps(
                {"running": _backtest_pid(), "result": payload}, ensure_ascii=False
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/backtest/run":
            started, note = _start_backtest()
            self._respond_json(
                json.dumps({"started": started, "note": note}).encode()
            )
            return

        if route == "/api/refresh/run":
            started, note = _start_refresh()
            self._respond_json(
                json.dumps({"started": started, "note": note}).encode()
            )
            return

        if route == "/api/refresh-log":
            import glob as _glob
            log_dir = ROOT / "logs"
            files = sorted(
                log_dir.glob("daily_refresh_publish_*.log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            out_file = files[0] if files else None
            err_candidates = []
            if out_file is not None:
                err_candidates = list(log_dir.glob(out_file.name.replace(".log", "_error.log")))
            err_file = err_candidates[0] if err_candidates else None
            def _tail(path, n=100):
                if path is None or not path.exists():
                    return []
                try:
                    with path.open("r", encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                except OSError:
                    return []
                return [ln.rstrip("\n") for ln in lines[-n:]]
            body = json.dumps({
                "file": str(out_file.relative_to(ROOT)) if out_file else None,
                "lines": _tail(out_file),
                "error_file": str(err_file.relative_to(ROOT)) if err_file else None,
                "error_lines": _tail(err_file),
            }, ensure_ascii=False).encode()
            self._respond_json(body)
            return

        if route == "/api/search":
            q = query.get("q", [""])[0]
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                ensure_schema(db)
                rows = search(db, q, limit)
            finally:
                db.close()
            body = json.dumps({"results": rows}).encode()
            self._respond_json(body)
            return

        if route == "/api/rebuild":
            db = sqlite3.connect(self.database_path, timeout=60)
            db.row_factory = sqlite3.Row
            try:
                ensure_schema(db)
                result = build_index(db)
            finally:
                db.close()
            body = json.dumps(result).encode()
            self._respond_json(body)
            return

        if route == "/api/compare":
            symbol_a = query.get("a", [""])[0].strip().upper()
            symbol_b = query.get("b", [""])[0].strip().upper()
            pair = query.get("symbols", [""])[0].strip()
            if pair:
                parts = [part.strip().upper() for part in pair.replace(";", ",").split(",")
                         if part.strip()]
                if len(parts) >= 2:
                    symbol_a, symbol_b = parts[0], parts[1]
            if not symbol_a or not symbol_b:
                self._respond_json(
                    json.dumps({"error": "Give two symbols, for example ?a=TCS&b=INFY"}).encode(),
                    status=400,
                )
                return
            quarter = query.get("quarter", [""])[0].strip() or None
            try:
                quarters = int(query.get("quarters", ["4"])[0])
            except ValueError:
                quarters = 4
            quarters = max(1, min(quarters, 12))
            model = query.get("model", [DEFAULT_MODEL])[0].strip() or DEFAULT_MODEL
            apply_row = query.get("apply", ["0"])[0].strip().lower() in ("1", "true", "yes")
            db = sqlite3.connect(self.database_path, timeout=60)
            db.row_factory = sqlite3.Row
            try:
                bundle = run_concall_compare(db, symbol_a, symbol_b, quarter,
                                             quarters, model)
                saved_id = None
                if apply_row:
                    saved_id = save_concall_comparison(
                        db, bundle["symbol_a"], bundle["symbol_b"],
                        bundle["quarter_a"], bundle["quarter_b"],
                        bundle["result"],
                        {"stock_a": bundle["dossiers"][0],
                         "stock_b": bundle["dossiers"][1]},
                        bundle["markdown"], model,
                    )
            except ConcallCompareError as error:
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=400
                )
                return
            except Exception as error:  # noqa: BLE001 - report, do not crash
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            finally:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            body = json.dumps(
                {
                    "symbol_a": bundle["symbol_a"],
                    "symbol_b": bundle["symbol_b"],
                    "quarter_a": bundle["quarter_a"],
                    "quarter_b": bundle["quarter_b"],
                    "model": bundle["model"],
                    "tokens": bundle["tokens"],
                    "notes": bundle["notes"],
                    "problems": bundle["problems"],
                    "result": bundle["result"],
                    "markdown": bundle["markdown"],
                    "saved_id": saved_id,
                },
                ensure_ascii=False,
            ).encode()
            self._respond_json(body)
            return

        if route == "/api/ask-loop":
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            limit = max(1, min(limit, 200))
            db = sqlite3.connect(self.database_path, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                data = ask_feedback.status(db, limit)
            except sqlite3.Error as error:
                db.close()
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            finally:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            data["generated_at_ist"] = _now_ist()
            body = json.dumps(data, ensure_ascii=False).encode()
            self._respond_json(body)
            return

        if route == "/api/ask":
            question = query.get("q", [""])[0].strip()
            if not question:
                question = query.get("question", [""])[0].strip()
            scope = query.get("scope", ["db"])[0].strip().lower()
            symbol = query.get("symbol", [""])[0].strip().upper()
            quarter = query.get("quarter", [""])[0].strip() or None
            sector = query.get("sector", [""])[0].strip() or None
            try:
                top = int(query.get("top", ["6"])[0])
            except ValueError:
                top = 6
            top = max(1, min(top, 12))
            mode = query.get("mode", ["hybrid"])[0].strip().lower()
            if mode not in ("hybrid", "vector", "keyword"):
                mode = "hybrid"
            model = query.get("model", [DEFAULT_MODEL])[0].strip() or DEFAULT_MODEL
            try:
                if scope in ("rag", "concall_rag"):
                    result = ask_rag(
                        question, database=self.database_path,
                        symbol=symbol or None, quarter_end=quarter,
                        sector=sector, k=top, mode=mode, model=model,
                    )
                elif scope == "transcript":
                    if not symbol:
                        self._respond_json(
                            json.dumps({"error": "symbol is required for transcript scope"}).encode(),
                            status=400,
                        )
                        return
                    result = ask_concall(
                        symbol, question, quarter=quarter,
                        database=self.database_path, model=model,
                    )
                else:
                    result = ask_database(
                        question, database=str(self.database_path), model=model,
                    )
            except Exception as error:  # noqa: BLE001 - report, do not crash
                self._respond_json(
                    json.dumps({"error": str(error)}).encode(), status=500
                )
                return
            self._respond_json(json.dumps(result, ensure_ascii=False).encode())
            return

        if route in ("/", "/index.html"):
            try:
                body = HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if route in ("/paper-trade", "/paper_trade.html", "/paper-trade.html"):
            try:
                body = PAPER_TRADE_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        EXCHANGE_HTML = ROOT / "web" / "exchange.html"
        if route in ("/exchange", "/exchange.html"):
            try:
                body = EXCHANGE_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if route in ("/paper-trade", "/paper_trade.html", "/paper-trade.html"):
            try:
                body = PAPER_TRADE_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if route in ("/ask-loop", "/ask-loop.html"):
            try:
                body = ASK_LOOP_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if route in ("/paper-trade", "/paper_trade.html", "/paper-trade.html"):
            try:
                body = PAPER_TRADE_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        MANUAL_TAG_HTML = ROOT / "web" / "manual_tag.html"
        if route in ("/manual-tag", "/manual-tag.html", "/manual_tag.html"):
            try:
                body = MANUAL_TAG_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if route in ("/paper-trade", "/paper_trade.html", "/paper-trade.html"):
            try:
                body = PAPER_TRADE_HTML.read_bytes()
            except OSError as error:
                self.send_error(500, str(error))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_error(404, "Not found")

    def _daemon_status(self) -> dict:
        """Return status of background daemon/batch processes."""
        import os
        import subprocess

        daemons = [
            ("tag_daemon", "run_news_llm_tag_daemon.py", "logs/news_llm_tag_daemon.log"),
            ("alias_generator", "run_news_alias_llm.py", "logs/news_alias_llm.log"),
            ("llm_batch", "run_concall_llm_all.py", "logs/concall_llm_all.log"),
            ("parallel_llm", "run_concall_llm_parallel.py", "logs/concall_llm_parallel.log"),
            ("rag_summary", "run_concall_rag_summary_all.py", "logs/concall_rag_summary_all.log"),
            ("rag_summary_parallel", "run_concall_rag_summary_parallel.py", "logs/concall_rag_summary_parallel.log"),
            ("parse_batch", "run_concall_parse_all.py", "logs/concall_parse_all.log"),
            ("fetch_batch", "run_concall_fetch_all.py", "logs/concall_fetch_all.log"),
            ("news_poller_nse", "news_poller.py --source nse", "logs/poll_nse.log"),
            ("news_poller_bse", "news_poller.py --source bse", "logs/poll_bse.log"),
            ("news_poller_trendlyne", "news_poller.py --source trendlyne", "logs/poll_trendlyne.log"),
            ("news_poller_telegram", "news_poller.py --source telegram", "logs/poll_telegram.log"),
            ("news_poller_twitter", "news_poller.py --source twitter", "logs/poll_twitter.log"),
        ]
        result = {}
        for name, script, log_path in daemons:
            pid = None
            rss_kb = 0
            cpu_pct = 0.0
            uptime = ""
            matched_line = ""
            try:
                out = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True, timeout=5
                ).stdout
                for line in out.splitlines():
                    if script.split()[0] not in line:
                        continue
                    if "grep" in line or "nse_search_app" in line:
                        continue
                    # For multi-word scripts, check all parts.
                    parts_script = script.split()
                    if all(p in line for p in parts_script):
                        cols = line.split()
                        if len(cols) >= 2:
                            pid = int(cols[1])
                            matched_line = line
                            # RSS is column 6 (0-indexed: 5) in ps aux.
                            try:
                                rss_kb = int(cols[5])
                            except (ValueError, IndexError):
                                rss_kb = 0
                            try:
                                cpu_pct = float(cols[2])
                            except (ValueError, IndexError):
                                cpu_pct = 0.0
                            break
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            # Get uptime via ps -o etime.
            if pid is not None:
                try:
                    out = subprocess.run(
                        ["ps", "-o", "etime=", "-p", str(pid)],
                        capture_output=True, text=True, timeout=5,
                    ).stdout.strip()
                    uptime = out
                except (OSError, subprocess.SubprocessError):
                    uptime = ""
            # Read last log line for progress.
            last_line = ""
            log_file = ROOT / log_path
            if log_file.exists():
                try:
                    with log_file.open("r", encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                    if lines:
                        last_line = lines[-1].strip()[:200]
                except OSError:
                    pass
            # Extract worker count from process command line.
            workers = None
            if matched_line:
                import re as _re2
                wm = _re2.search(r"--workers\s+(\d+)", matched_line)
                if wm:
                    workers = int(wm.group(1))
                elif name == "rag_summary" and pid is not None:
                    workers = 1

            # Try to extract progress percentage from last log line.
            progress = ""
            import re as _re
            m = _re.search(r"\[(\d+)/(\d+)\]", last_line)
            if m:
                done_n = int(m.group(1))
                total_n = int(m.group(2))
                if total_n > 0:
                    pct = round(done_n / total_n * 100, 1)
                    progress = f"{done_n}/{total_n} ({pct}%)"
            # For concall LLM, also show DB-based overall progress.
            if name in ("parallel_llm", "llm_batch", "rag_summary", "rag_summary_parallel"):
                try:
                    db = sqlite3.connect(str(ROOT / "nse_stock_prices.sqlite3"))
                    if name.startswith("rag"):
                        done = db.execute("SELECT COUNT(*) FROM concall_rag_summary").fetchone()[0]
                        total = db.execute("SELECT COUNT(DISTINCT symbol || '|' || quarter_end) FROM concall_transcripts").fetchone()[0]
                    else:
                        done = db.execute("SELECT COUNT(*) FROM concall_summary").fetchone()[0]
                        total = db.execute("SELECT COUNT(DISTINCT symbol || '|' || quarter_end) FROM concall_transcripts").fetchone()[0]
                    db.close()
                    if total > 0:
                        pct = round(done / total * 100, 1)
                        db_prog = f"DB: {done}/{total} ({pct}%)"
                        progress = (db_prog + "  |  " + progress) if progress else db_prog
                except Exception:
                    pass
            result[name] = {
                "running": pid is not None,
                "pid": pid,
                "rss_mb": round(rss_kb / 1024, 1),
                "cpu_pct": round(cpu_pct, 1),
                "uptime": uptime,
                "last_log": last_line,
                "progress": progress,
                "workers": workers,
            }
        return result

    import json as _json
    import os as _os
    _cfg_path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.dirname(__file__))), "config", "daemons.json")
    try:
        with open(_cfg_path) as _f:
            _DAEMON_DEFS = _json.load(_f)
    except (OSError, ValueError):
        _DAEMON_DEFS = {}

    # Load pipeline definitions (Growth, Value, Momentum, Daily refresh).
    import json as _json2
    import os as _os2
    _pipe_path = _os2.path.join(
        _os2.path.dirname(_os2.path.dirname(_os2.path.dirname(__file__))),
        "config", "pipelines.json",
    )
    try:
        with open(_pipe_path) as _f:
            _PIPELINE_DEFS = _json2.load(_f)
    except (OSError, ValueError):
        _PIPELINE_DEFS = {}

    def _daemon_pause_path(self):
        from pathlib import Path
        return ROOT / "reports" / "daemon_pause_state.json"

    def _daemon_paused_state(self) -> dict:
        import json
        from pathlib import Path
        p = self._daemon_pause_path()
        if not p.exists():
            return {"paused": False, "running_before": []}
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                return {"paused": False, "running_before": []}
            d.setdefault("paused", False)
            d.setdefault("running_before", [])
            return d
        except (OSError, ValueError):
            return {"paused": False, "running_before": []}

    def _pause_all_daemons(self) -> tuple[bool, str]:
        import json
        st = self._daemon_paused_state()
        if st.get("paused"):
            return True, "Already paused"
        status = self._daemon_status()
        running_names = [n for n, info in status.items() if info.get("running")]
        stopped = []
        for name in running_names:
            try:
                self._stop_daemon(name)
                stopped.append(name)
            except Exception:
                pass
        new_state = {
            "paused": True,
            "paused_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
            "running_before": stopped,
        }
        try:
            self._daemon_pause_path().parent.mkdir(parents=True, exist_ok=True)
            self._daemon_pause_path().write_text(json.dumps(new_state, indent=2), encoding="utf-8")
        except OSError:
            pass
        return True, f"Paused {len(stopped)} daemon(s)"

    def _resume_all_daemons(self) -> tuple[bool, str]:
        import json
        st = self._daemon_paused_state()
        if not st.get("paused"):
            return True, "Not paused"
        names = st.get("running_before", []) or []
        # Clear paused flag first so _start_daemon is not blocked.
        try:
            self._daemon_pause_path().write_text(json.dumps({"paused": False, "running_before": []}, indent=2), encoding="utf-8")
        except OSError:
            pass
        started = []
        for name in names:
            try:
                ok, _ = self._start_daemon(name)
                if ok:
                    started.append(name)
            except Exception:
                pass
        return True, f"Resumed {len(started)} daemon(s)"

    def _stop_daemon(self, name: str) -> tuple[bool, str]:
        import os
        import subprocess

        if name not in self._DAEMON_DEFS:
            return False, f"Unknown daemon: {name}"
        d = self._DAEMON_DEFS[name]
        if d["type"] == "launchd":
            plist = os.path.expanduser(f"~/Library/LaunchAgents/{d['plist']}")
            try:
                subprocess.run(
                    ["launchctl", "bootout", f"gui/{os.getuid()}", plist],
                    capture_output=True, text=True, timeout=10,
                )
                return True, f"Stopped {name}"
            except (OSError, subprocess.SubprocessError) as e:
                return False, str(e)
        else:
            # Manual: kill the screen session and the process.
            try:
                screen_name = name.replace("_", "-")
                subprocess.run(
                    ["screen", "-S", screen_name, "-X", "quit"],
                    capture_output=True, text=True, timeout=5,
                )
                # Also kill any remaining process by script name.
                out = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True, timeout=5
                ).stdout
                match_script = None
                for part in d["cmd"]:
                    if part.endswith(".py"):
                        match_script = part
                        break
                for line in out.splitlines():
                    if match_script and match_script in line and "grep" not in line and "screen" not in line:
                        cols = line.split()
                        if len(cols) >= 2:
                            try:
                                pid = int(cols[1])
                                os.kill(pid, 9)
                            except (ValueError, ProcessLookupError, PermissionError):
                                pass
                return True, f"Stopped {name}"
            except (OSError, subprocess.SubprocessError) as e:
                return False, str(e)

    def _start_daemon(self, name: str) -> tuple[bool, str]:
        import os
        import subprocess
        import sys

        if self._daemon_paused_state().get("paused"):
            return False, "Paused: resume daemons first"
        if name not in self._DAEMON_DEFS:
            return False, f"Unknown daemon: {name}"
        d = self._DAEMON_DEFS[name]
        if d["type"] == "launchd":
            plist = os.path.expanduser(f"~/Library/LaunchAgents/{d['plist']}")
            try:
                subprocess.run(
                    ["launchctl", "bootstrap", f"gui/{os.getuid()}", plist],
                    capture_output=True, text=True, timeout=10,
                )
                return True, f"Started {name}"
            except (OSError, subprocess.SubprocessError) as e:
                return False, str(e)
        else:
            log_path = ROOT / d["log"]
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Use screen so the process survives after the HTTP handler returns.
                screen_name = name.replace("_", "-")
                env = "export PATH=/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin; export PYTHONPATH=" + str(ROOT)
                cmd_str = env + " && cd " + str(ROOT) + " && " + " ".join(d["cmd"]) + " >> " + str(log_path) + " 2>&1"
                subprocess.run(
                    ["screen", "-dmS", screen_name, "bash", "-c", cmd_str],
                    capture_output=True, text=True, timeout=10,
                )
                return True, f"Started {name} via screen"
            except (OSError, subprocess.SubprocessError) as e:
                return False, str(e)

    def _pipeline_status(self) -> dict:
        """Return status of configured pipelines and their stages."""
        import os
        import subprocess
        from pathlib import Path

        defs = getattr(self, "_PIPELINE_DEFS", None)
        if defs is None:
            defs = _PIPELINE_DEFS if "_PIPELINE_DEFS" in globals() else {}
        result = {}
        for key, info in (defs or {}).items():
            stages = []
            for stage in info.get("stages", []):
                name = stage["name"]
                log_rel = stage.get("log", "")
                log_path = ROOT / log_rel if log_rel else None
                # Check if the stage command is currently running.
                running = False
                pid = None
                # Build a distinctive signature from the command so module-based
                # commands (python -m ...) are also detected.
                signature = None
                for part in stage.get("cmd", []):
                    if "backfill_market_cap" in part:
                        signature = "backfill_market_cap"
                        break
                    if part in ("python3", "python", "-u", "-m", "-c"):
                        continue
                    if part.startswith("-"):
                        continue
                    if "market_analytics" in part or ".py" in part or ".sh" in part or "_" in part:
                        signature = part.split("/")[-1]
                        break
                if signature:
                    try:
                        out = subprocess.run(
                            ["ps", "aux"], capture_output=True, text=True, timeout=5
                        ).stdout
                        for line in out.splitlines():
                            if signature in line and "grep" not in line and "nse_search_app" not in line and "run_pipeline" not in line:
                                # Exclude the screen/login wrapper lines; prefer the python process.
                                if "python" in line.lower():
                                    cols = line.split()
                                    if len(cols) >= 2:
                                        try:
                                            pid = int(cols[1])
                                            running = True
                                            break
                                        except ValueError:
                                            pass
                    except (OSError, subprocess.SubprocessError):
                        pass
                # Read last log line.
                last_log = ""
                if log_path and log_path.exists():
                    try:
                        with log_path.open("r", encoding="utf-8", errors="replace") as f:
                            lines = f.readlines()
                        if lines:
                            last_log = lines[-1].strip()[:200]
                    except OSError:
                        pass
                stages.append({
                    "name": name,
                    "running": running,
                    "pid": pid,
                    "log": log_rel,
                    "last_log": last_log,
                })
            result[key] = {
                "title": info.get("title", key),
                "running": any(s["running"] for s in stages),
                "stages": stages,
            }
        return result

    def _start_pipeline(self, name: str) -> tuple[bool, str]:
        import os
        import subprocess
        import sys

        defs = getattr(self, "_PIPELINE_DEFS", None)
        if defs is None:
            defs = _PIPELINE_DEFS if "_PIPELINE_DEFS" in globals() else {}
        if name not in (defs or {}):
            return False, f"Unknown pipeline: {name}"
        try:
            screen_name = f"pipeline-{name}"
            env = "export PATH=/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin; export PYTHONPATH=" + str(ROOT)
            cmd_str = env + " && cd " + str(ROOT) + " && " + sys.executable + " scripts/run_pipeline.py " + name + " >> logs/pipeline-" + name + "-run.log 2>&1"
            subprocess.run(
                ["screen", "-dmS", screen_name, "bash", "-c", cmd_str],
                capture_output=True, text=True, timeout=10,
            )
            return True, f"Started pipeline {name} via screen"
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)

    def _memory_usage(self) -> dict:
        """Return system and money_purse process memory usage."""
        import subprocess

        # System memory.
        try:
            out = subprocess.run(
                ["vm_stat"], capture_output=True, text=True, timeout=5
            ).stdout
            page_size = 16384
            free = active = wired = 0
            for line in out.splitlines():
                if "Pages free" in line:
                    free = int(line.split(":")[1].strip().rstrip("."))
                elif "Pages active" in line:
                    active = int(line.split(":")[1].strip().rstrip("."))
                elif "Pages wired down" in line:
                    wired = int(line.split(":")[1].strip().rstrip("."))
            total_bytes = 16 * 1024 * 1024 * 1024  # 16 GB
            used_bytes = (active + wired) * page_size
            return {
                "total_mb": round(total_bytes / 1048576, 0),
                "used_mb": round(used_bytes / 1048576, 0),
                "free_mb": round(free * page_size / 1048576, 0),
                "wired_mb": round(wired * page_size / 1048576, 0),
            }
        except (OSError, subprocess.SubprocessError, ValueError):
            return {"total_mb": 0, "used_mb": 0, "free_mb": 0, "wired_mb": 0}

    def _system_state(self) -> dict:
        size = self.database_path.stat().st_size if self.database_path.exists() else 0
        wal_path = self.database_path.with_name(self.database_path.name + "-wal")
        db = sqlite3.connect(self.database_path, timeout=60)
        db.row_factory = sqlite3.Row
        try:
            tables = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            empty = []
            for row in tables:
                if db.execute(f'SELECT 1 FROM "{row["name"]}" LIMIT 1').fetchone() is None:
                    empty.append(row["name"])
            history = {}
            for row in db.execute(
                "SELECT model, COUNT(*) rows, COUNT(DISTINCT snapshot_date) days, "
                "MIN(snapshot_date) first, MAX(snapshot_date) last "
                "FROM momentum_rank_history GROUP BY model"
            ):
                history[row["model"]] = dict(row)
            counts = {}
            for table in (
                "daily_prices",
                "trendlyne_news",
                "twitter_news",
                "news_alerts",
                "news_signals",
                "rank_forward_outcomes",
            ):
                row = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                counts[table] = row[0]
            latest = db.execute(
                "SELECT snapshot_date, COUNT(*) symbols FROM momentum_rank_history "
                "WHERE model='V2' GROUP BY snapshot_date "
                "ORDER BY snapshot_date DESC LIMIT 1"
            ).fetchone()
        finally:
            db.close()

        refresh = None
        runs = _read_json(ROOT / "reports" / "run-history.json")
        if isinstance(runs, list) and runs:
            refresh = runs[-1]

        alert_log = ROOT / "logs" / "alerts.log"
        alert_lines = 0
        last_alert = ""
        if alert_log.exists():
            with alert_log.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if line.strip():
                        alert_lines += 1
                        last_alert = line.strip()

        backtest = _read_json(DOCS / "swing-backtest.json") or {}
        return {
            "generated_at_ist": _now_ist(),
            "database": {
                "path": str(self.database_path),
                "size_mb": round(size / 1048576, 1),
                "wal_mb": round(wal_path.stat().st_size / 1048576, 1) if wal_path.exists() else 0,
                "tables": len(tables),
                "empty_tables": empty,
            },
            "table_rows": counts,
            "momentum_history": {
                "models": history,
                "latest_snapshot": latest["snapshot_date"] if latest else None,
                "latest_symbols": latest["symbols"] if latest else 0,
            },
            "alerts_log": {"lines": alert_lines, "last": last_alert[:200]},
            "last_refresh": refresh,
            "refresh": {
                "running": _refresh_pid(),
            },
            "daemons": self._daemon_status(),
            "daemon_paused": self._daemon_paused_state().get("paused", False),
            "paused_daemons": self._daemon_paused_state().get("running_before", []),
            "memory": self._memory_usage(),
            "backtest": {
                "running": _backtest_pid(),
                "generated_at_ist": backtest.get("generated_at_ist"),
                "config": backtest.get("config"),
                "summary": backtest.get("summary"),
            },
        }

    def _respond_json(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()
    # Ensure portfolio table exists.
    _db = sqlite3.connect(args.database, timeout=30)
    _db.execute(
        "CREATE TABLE IF NOT EXISTS portfolio_stocks ("
        "symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)"
    )
    _db.commit()
    _db.close()
    NseSearchHandler.database_path = args.database
    server = ThreadingHTTPServer(("127.0.0.1", args.port), NseSearchHandler)
    print(f"NSE search index: {args.database}\nOpen http://127.0.0.1:{args.port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSearch app stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
