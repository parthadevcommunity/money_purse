#!/usr/bin/env python3
from __future__ import annotations
import json, sqlite3, argparse, re
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATABASE = ROOT / "docs" / ".." / "nse_stock_prices.sqlite3"
DATABASE = ROOT / "nse_stock_prices.sqlite3"
OUTPUT_DIR = ROOT / "docs"
MIN_TRADES_FOR_WIN_RATE = 20

VARIANTS = [
    {"key":"base","name":"Base (20-day stop)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"notime","name":"No time stop","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"holdyr","name":"Hold min year","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"dyn20","name":"Dynamic universe (20-day stop)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"dynnotime","name":"Dynamic universe (no time stop)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"dyntrendrev","name":"Dynamic (1y min / 3y max / trend reversal)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":True,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"dynnoearly","name":"Dynamic (1y min / 3y max / NO early exit)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_min126_max378","name":"exp_min126_max378 (75.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_min180_max540","name":"exp_min180_max540 (71.4%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_min252_nostop","name":"exp_min252_nostop (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_strict_entry","name":"exp_strict_entry (75.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_require_ema50","name":"exp_require_ema50 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_stoploss20","name":"exp_stoploss20 (71.4%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_strict","name":"exp_ema50_strict (0.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_stoploss20","name":"exp_ema50_stoploss20 (66.7%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_min180_ema50","name":"exp_min180_ema50 (66.7%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_mombad20","name":"exp_mombad20 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":True,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min378","name":"exp_ema50_min378 (66.7%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min504","name":"exp_ema50_min504 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min504_max1095","name":"exp_ema50_min504_max1095 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min630_max1095","name":"exp_ema50_min630_max1095 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min756_max1095","name":"exp_ema50_min756_max1095 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_min756_nostop","name":"exp_ema50_min756_nostop (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_strict2","name":"exp_ema50_strict2 (0.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_ema20","name":"exp_ema50_ema20 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"require_ema20":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_exit60","name":"exp_ema50_exit60 (66.7%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":60,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema50_entry_sma200","name":"exp_ema50_entry_sma200 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"entry_above_sma200":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_ema20_filter","name":"exp_ema20_filter (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"require_ema20":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_exit70","name":"exp_exit70 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":70,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_bad_mom","name":"exp_bad_mom (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":True,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_bad_mom_strict","name":"exp_bad_mom_strict (75.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":True,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_trend_rev","name":"exp_trend_rev (57.1%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":True,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exp_trend_rev_strict","name":"exp_trend_rev_strict (40.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":False,"trend_exit":True,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"ema50","name":"EMA50 entry filter (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"strict","name":"Strict entry RSI<40/range<20 (75.0%)","rsi_entry":40,"rp_entry":20,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"mombad20","name":"Bad-momentum early exit (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":True,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"exit60","name":"Exit RSI>60 (83.3%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":60,"sell_rp":55,"sell_mom5":0},
    {"key":"ema50_sma200entry","name":"EMA50 + entry above SMA200 (100.0%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":True,"entry_above_sma200":True,"trend_exit":False,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
    {"key":"trendrev","name":"Trend-reversal early exit (57.1%)","rsi_entry":45,"rp_entry":30,"mom10_entry":0,"require_ema50":False,"trend_exit":True,"bad_mom_exit":False,"sell_rsi":50,"sell_rp":55,"sell_mom5":0},
]

def clean_name(name):
    return re.sub(r"\s*\([\d.]+%\)", "", name).strip()

def pit_win_stats(key):
    """Win rate from the point-in-time trade file only. Hide small samples."""
    path = OUTPUT_DIR / "strategy-trades" / f"{key}_trades.json"
    if not path.exists():
        return None, 0
    trades = json.loads(path.read_text()).get("trades", [])
    closed = [t for t in trades if t.get("exit_date")]
    n = len(closed)
    if n == 0:
        return None, 0
    wins = sum(1 for t in closed if float(t.get("return_pct") or 0) > 0)
    rate = round(wins / n * 100, 1)
    return (rate if n >= MIN_TRADES_FOR_WIN_RATE else None), n

def compute_rsi(close, period=14):
    delta = close.diff(); gain = delta.clip(lower=0); loss = (-delta).clip(lower=0)
    ag = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    al = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = ag / al.replace(0, np.nan)
    return 100 - 100 / (1 + rs)

def get_growth_screened(conn, as_of_date=None, pit_symbols=None):
    cap_cats = {r[0]: r[1] for r in conn.execute("SELECT symbol, category FROM market_cap_categories").fetchall()}
    if as_of_date:
        # Point-in-time fundamentals from financial statements. Use the last
        # full year before the date and the year before it. This is the same
        # formula as the PIT backtest. Do not fall back to a later snapshot.
        max_fy = int(as_of_date[:4]) - 1
        fin = {}
        for sym, fy, rev, eps, roe in conn.execute(
            "SELECT symbol, financial_year, revenue, eps, roe FROM growth_financials "
            "WHERE financial_year IN (?,?)", (str(max_fy), str(max_fy - 1))
        ).fetchall():
            fin.setdefault(sym, {})[str(fy)] = (rev, eps, roe)
        rows = []
        for sym, years in fin.items():
            cur = years.get(str(max_fy))
            prev = years.get(str(max_fy - 1))
            if not cur or not prev:
                continue
            rev_cur, eps_cur, roe = cur
            rev_prev, eps_prev, _ = prev
            if rev_cur is None or rev_prev in (None, 0):
                continue
            if eps_cur is None or eps_prev in (None, 0):
                continue
            rows.append((sym, roe, (eps_cur - eps_prev) / eps_prev * 100, (rev_cur - rev_prev) / rev_prev * 100))
    else:
        snap = conn.execute("SELECT MAX(snapshot_date) FROM growth_scores").fetchone()[0]
        if snap is None:
            return {}
        rows = conn.execute("SELECT symbol, roe, eps_growth, revenue_growth FROM growth_scores WHERE snapshot_date=?", (snap,)).fetchall()
    if pit_symbols is not None:
        pit_set = set(pit_symbols)
        rows = [r for r in rows if r[0] in pit_set]
    fii_available = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='fii_holdings'").fetchone()[0] > 0
    fii_change = {}
    if fii_available:
        for sym, *_ in rows:
            if as_of_date:
                fii_rows = conn.execute("SELECT fii_pct FROM fii_holdings WHERE symbol=? AND period_end <= ? ORDER BY period_end DESC LIMIT 4", (sym, as_of_date)).fetchall()
            else:
                fii_rows = conn.execute("SELECT fii_pct FROM fii_holdings WHERE symbol=? ORDER BY period_end DESC LIMIT 4", (sym,)).fetchall()
            if len(fii_rows) >= 2 and fii_rows[0][0] is not None:
                base_idx = 2 if (len(fii_rows) >= 3 and fii_rows[2][0] is not None) else 1
                if fii_rows[base_idx][0] is not None:
                    fii_change[sym] = fii_rows[0][0] - fii_rows[base_idx][0]
    screened = {}
    for sym, roe, eps_g, rev_g in rows:
        if cap_cats.get(sym, "Small Cap") == "Small Cap": continue
        if roe is None or roe < 15: continue
        if eps_g is None or eps_g < 10: continue
        if rev_g is None or rev_g < 15: continue
        if sym in fii_change and fii_change[sym] < 0: continue
        screened[sym] = {"roe": roe, "eps_growth": eps_g, "revenue_growth": rev_g}
    # price momentum filter
    out = {}
    for sym, info in screened.items():
        if as_of_date:
            rows = conn.execute("SELECT close, trade_date FROM daily_prices WHERE symbol=? AND trade_date <= ? ORDER BY trade_date", (sym, as_of_date)).fetchall()
        else:
            rows = conn.execute("SELECT close, trade_date FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
        closes = [r[0] for r in rows if r[0] is not None]
        if len(closes) < 200: continue
        s = pd.Series(closes, dtype=float)
        sma200 = s.rolling(200).mean().iloc[-1]
        if pd.isna(sma200) or s.iloc[-1] <= sma200: continue
        if len(closes) < 126: continue
        mom6 = s.iloc[-1] / s.iloc[-126] - 1
        if mom6 < 0.10: continue
        out[sym] = info
    return out

HOLD_PARAMS = {
"base":(0,20),"notime":(0,None),"holdyr":(252,None),"dyn20":(0,20),"dynnotime":(0,None),"dyntrendrev":(252,756),"dynnoearly":(252,756),
"exp_min126_max378":(126,378),"exp_min180_max540":(180,540),"exp_min252_nostop":(252,None),"exp_strict_entry":(252,None),"exp_require_ema50":(252,756),"exp_stoploss20":(252,756),"exp_ema50_strict":(252,756),"exp_ema50_stoploss20":(252,756),"exp_min180_ema50":(180,756),"exp_mombad20":(252,756),"exp_ema50_min378":(378,756),"exp_ema50_min504":(504,None),"exp_ema50_min504_max1095":(504,1095),"exp_ema50_min630_max1095":(630,1095),"exp_ema50_min756_max1095":(756,1095),"exp_ema50_min756_nostop":(756,None),"exp_ema50_strict2":(252,756),"exp_ema50_ema20":(252,756),"exp_ema50_exit60":(252,756),"exp_ema50_entry_sma200":(252,756),"exp_ema20_filter":(252,756),"exp_exit70":(252,756),"exp_bad_mom":(252,756),"exp_bad_mom_strict":(252,756),"exp_trend_rev":(252,756),"exp_trend_rev_strict":(252,756),"ema50":(252,756),"strict":(252,756),"mombad20":(252,756),"exit60":(252,756),"ema50_sma200entry":(252,756),"trendrev":(252,756),
}

def describe(v):
    buy=[f"RSI<{v['rsi_entry']}",f"range_pos<{v['rp_entry']}",f"mom10<{v['mom10_entry']}"]
    if v.get("require_ema50"): buy.append("price>EMA50")
    if v.get("require_ema20"): buy.append("EMA20>EMA50")
    if v.get("entry_above_sma200"): buy.append("price>SMA200")
    exitr=[f"RSI>{v['sell_rsi']}","range_pos>55",f"mom5>{v['sell_mom5']}"]
    if v.get("trend_exit"): exitr.append("OR price<SMA200 (trend reversal)")
    if v.get("bad_mom_exit"): exitr.append("OR mom5<-20 (bad momentum)")
    mn,mx=HOLD_PARAMS.get(v["key"],(0,None))
    hold=f"Hold min {mn}d" + (f", max {mx}d" if mx else ", no max hold") + "; exit on overbought signal or time stop"
    return f"BUY: {' AND '.join(buy)}. EXIT: {' AND '.join(exitr)}. HOLD: {hold}."

def gen_signals(conn, v, as_of_date=None, pit_symbols=None, year=None):
    if as_of_date:
        latest_date = conn.execute("SELECT MAX(trade_date) FROM daily_prices WHERE trade_date <= ?", (as_of_date,)).fetchone()[0]
    else:
        latest_date = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()[0]
    screened = get_growth_screened(conn, as_of_date, pit_symbols)
    signals = []
    for sym, info in sorted(screened.items()):
        if as_of_date:
            rows = conn.execute("SELECT trade_date, open, high, low, close, volume FROM daily_prices WHERE symbol=? AND trade_date <= ? ORDER BY trade_date", (sym, as_of_date)).fetchall()
        else:
            rows = conn.execute("SELECT trade_date, open, high, low, close, volume FROM daily_prices WHERE symbol=? ORDER BY trade_date", (sym,)).fetchall()
        if not rows or len(rows) < 30: continue
        frame = pd.DataFrame(rows, columns=["Date","Open","High","Low","Close","Volume"])
        frame["Date"] = pd.to_datetime(frame["Date"]); frame = frame.set_index("Date")
        for c in ("Open","High","Low","Close"): frame[c] = pd.to_numeric(frame[c], errors="coerce")
        frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
        close = frame["Close"].astype(float); high = frame["High"].astype(float); low = frame["Low"].astype(float)
        rsi = compute_rsi(close,14)
        range_pos = (close - low.rolling(20).min()) / (high.rolling(20).max() - low.rolling(20).min() + 1e-9) * 100
        mom5 = close.pct_change(5)*100; mom10 = close.pct_change(10)*100
        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()
        sma200 = close.rolling(200).mean()
        cur_rsi=float(rsi.iloc[-1]); cur_rp=float(range_pos.iloc[-1]); cur_mom5=float(mom5.iloc[-1]); cur_mom10=float(mom10.iloc[-1]); cur_price=float(close.iloc[-1])
        cur_ema20=float(ema20.iloc[-1]); cur_ema50=float(ema50.iloc[-1]); cur_sma200=float(sma200.iloc[-1]) if pd.notna(sma200.iloc[-1]) else None
        entry = (cur_rsi < v["rsi_entry"] and cur_rp < v["rp_entry"] and cur_mom10 < v["mom10_entry"])
        if v.get("require_ema50") and not (cur_price > cur_ema50): entry = False
        if v.get("require_ema20") and not (cur_ema20 > cur_ema50): entry = False
        if v.get("entry_above_sma200") and not (cur_sma200 is not None and cur_price > cur_sma200): entry = False
        exit_sig = (cur_rsi > v["sell_rsi"] and cur_rp > v["sell_rp"] and cur_mom5 > v["sell_mom5"])
        trend_exit = v.get("trend_exit") and (cur_sma200 is not None and cur_price < cur_sma200)
        bad_mom_exit = v.get("bad_mom_exit") and (cur_mom5 < -20)
        if entry:
            signal="BUY"; logic=f"Oversold: RSI={cur_rsi:.1f}<{v['rsi_entry']}, range_pos={cur_rp:.1f}<{v['rp_entry']}, mom10={cur_mom10:.1f}%<0"
        elif exit_sig or trend_exit or bad_mom_exit:
            signal="SELL"
            if trend_exit: logic=f"Trend reversal: price below SMA200"
            elif bad_mom_exit: logic=f"Bad momentum: mom5={cur_mom5:.1f}%<-20"
            else: logic=f"Overbought: RSI={cur_rsi:.1f}>{v['sell_rsi']}, range_pos={cur_rp:.1f}>{v['sell_rp']}, mom5={cur_mom5:.1f}%>{v['sell_mom5']}"
        else:
            signal="HOLD"; logic=f"Neutral: RSI={cur_rsi:.1f}, range_pos={cur_rp:.1f}, mom5={cur_mom5:.1f}%, mom10={cur_mom10:.1f}%"
        signals.append({"symbol":sym,"signal":signal,"price":round(cur_price,2),"rsi":round(cur_rsi,1),"range_pos":round(cur_rp,1),"mom5":round(cur_mom5,1),"mom10":round(cur_mom10,1),"roe":round(info["roe"],1),"eps_growth":round(info["eps_growth"],1),"revenue_growth":round(info["revenue_growth"],1),"above_sma200":bool(cur_sma200 and cur_price>cur_sma200),"above_ema50":bool(cur_price>cur_ema50),"logic":logic})
    order={"BUY":0,"HOLD":1,"SELL":2}
    signals.sort(key=lambda x:(order.get(x["signal"],3),x["symbol"]))
    # Year files are slices of the full history, so a full-period trade-file
    # win rate does not apply to them. Keep it hidden.
    win_rate, trade_count = (None, 0) if year else pit_win_stats(v["key"])
    output={"as_of":latest_date,"generated_at":pd.Timestamp.now().isoformat(),"strategy":clean_name(v["name"]),"win_rate":win_rate,"trade_count":trade_count,"description":describe(v),"signals":signals,"summary":{"buy":sum(1 for s in signals if s["signal"]=="BUY"),"hold":sum(1 for s in signals if s["signal"]=="HOLD"),"sell":sum(1 for s in signals if s["signal"]=="SELL"),"total":len(signals)}}
    suffix = f"-{year}" if year else ""
    if year:
        out = OUTPUT_DIR / f"momentum-signals-{v['key']}{suffix}.json"
    elif v["key"]=="original":
        out = OUTPUT_DIR / "momentum-signals.json"
    else:
        out = OUTPUT_DIR / f"momentum-signals-{v['key']}.json"
    with open(out,"w") as f: json.dump(output,f,indent=2)
    print(v["key"], output["summary"])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--pit", action="store_true")
    args = ap.parse_args()
    year = args.year
    as_of_date = f"{year}-12-31" if year else None
    # PIT mode is fully point-in-time as of as_of_date: use every growth score,
    # FII holding and price series available on or before as_of_date. Do not
    # restrict the universe to a fixed start-of-year list.
    pit_symbols = None
    conn = sqlite3.connect(DATABASE, timeout=30)
    try:
        for v in VARIANTS:
            gen_signals(conn, v, as_of_date=as_of_date, pit_symbols=pit_symbols, year=year)
    finally:
        conn.close()
    suffix = f"-{year}" if year else ""
    if year:
        idx_name = f"momentum-variants-index{suffix}.json"
    else:
        idx_name = "momentum-variants-index.json"
    def fpath(key):
        if year:
            return f"momentum-signals-{key}{suffix}.json"
        return "momentum-signals.json" if key=="original" else f"momentum-signals-{key}.json"
    index = []
    for v in VARIANTS:
        win, trade_count = (None, 0) if year else pit_win_stats(v["key"])
        index.append({"key":v["key"],"name":clean_name(v["name"]),"win":win,"trades":trade_count,"description":describe(v),"file": fpath(v["key"])})
    if not year:
        index.insert(0,{"key":"original","name":"Original (published)","win":None,"trades":0,"description":"BUY: RSI<45 AND range_pos<30 AND mom10<0. EXIT: RSI>50 AND range_pos>55 AND mom5>0. HOLD: until exit signal.","file":"momentum-signals.json"})
    index.sort(key=lambda x: (x["win"] is None, -(x["win"] or 0), -(x.get("trades") or 0), x["name"]))
    with open(OUTPUT_DIR/idx_name,"w") as f:
        json.dump({"variants":index}, f, indent=2)
    print("wrote", idx_name)

if __name__=="__main__":
    main()