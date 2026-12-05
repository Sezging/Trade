<<<<<<< HEAD
from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta
import html
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

from sheets_sync import (
    read_daily_lock_from_sheet,
    read_portfolio_from_sheet,
    read_screener_archive_from_sheet,
    sheets_enabled,
    write_daily_lock_to_sheet,
    write_portfolio_to_sheet,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("screener_birlesik")


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timezone
        return timezone(timedelta(hours=3))


IST = get_ist_tz()
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
PORTFOLIO_FILE = REPORT_DIR / "portfoy_test.json"
CRYPTO_ROLLOVER_TIME = time(3, 0)
SHEETS_ARCHIVE_PREFIX = "sheets_arsiv:"

GROUPS: dict[str, list[str]] = {
    "Kripto": [
        "BTC-USD", "ETH-USD", "BNB-USD",
        "BCH-USD", "NEAR-USD", "LTC-USD", "AVAX-USD",
        "TON-USD", "ZRX-USD", "PAXG-USD", "HBAR-USD", "SHIB-USD", "CRO-USD",
    ],
    "ABD": [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA",
        "BRK-B", "AVGO", "LLY", "JPM", "V", "MA", "COST", "HD",
        "PG", "JNJ", "ABBV", "BAC", "XOM", "CRM", "NFLX", "AMD",
        "ORCL", "TMO", "MRK", "PEP", "WMT", "ADBE", "ACN",
    ],
    "BIST 30": [
        "AEFES.IS", "AKBNK.IS", "ASELS.IS", "ASTOR.IS", "BIMAS.IS",
        "EKGYO.IS", "ENKAI.IS", "EREGL.IS", "FROTO.IS", "GARAN.IS",
        "GUBRF.IS", "ISCTR.IS", "KCHOL.IS", "KRDMD.IS", "MGROS.IS",
        "PETKM.IS", "PGSUS.IS", "SAHOL.IS", "SASA.IS", "SISE.IS",
        "TAVHL.IS", "TCELL.IS", "THYAO.IS", "TOASO.IS", "TTKOM.IS",
        "TUPRS.IS", "VAKBN.IS", "YKBNK.IS",
    ],
    "Emtia": [
        "GC=F", "SI=F", "CL=F", "BZ=F", "NG=F",
        "HG=F", "PL=F", "PA=F", "ZC=F", "ZW=F",
    ],
    "Endeksler": [
        "^GSPC", "^GDAXI", "^FTSE", "^FCHI", "^N225",
        "^HSI", "^KS11", "^BSESN", "^GSPTSE", "XU100.IS",
    ],
}

# (tz_name, open_time, close_time, always_active)
SESSION_SCHEDULE: dict[str, tuple[str, time, time | None, bool]] = {
    "Kripto": ("Europe/Istanbul", CRYPTO_ROLLOVER_TIME, None, True),
    "ABD": ("America/New_York", time(9, 30), time(16, 0), False),
    "BIST 30": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
    "Emtia": ("America/New_York", time(9, 0), time(17, 0), False),
    "Endeksler": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
}


def atomic_write_text(target_path: Path, content: str, encoding: str = "utf-8") -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target_path.parent), prefix=".tmp_")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(content)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def safe_float(val, default: float = 0.0) -> float:
    if val is None or isinstance(val, (bool, np.bool_)):
        return default
    if isinstance(val, (int, float, np.number)):
        num = float(val)
        return default if (np.isnan(num) or np.isinf(num)) else num

    s = str(val).strip()
    if not s or s == "-":
        return default

    s = s.replace(" ", "").replace("\u00a0", "")
    for unit in ("TRY", "USD", "PUAN", "$", "₺"):
        s = s.replace(unit, "")
    s = s.strip()

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")

    try:
        num = float(s)
        return default if (np.isnan(num) or np.isinf(num)) else num
    except (TypeError, ValueError):
        return default


def normalize_group(grp: str) -> str:
    g = str(grp or "").strip()
    return "ABD" if g == "ABD Hisseleri" else g


def normalize_side(side: object) -> str:
    s = str(side or "").strip().upper()
    if s in ("AL", "LONG", "BUY"):
        return "AL"
    if s in ("SAT", "SHORT", "SELL"):
        return "SAT"
    return "AL"


def normalize_status(status: object) -> str:
    st_val = str(status or "").strip().upper()
    if st_val in ("AÇIK", "ACIK", "OPEN"):
        return "AÇIK"
    if st_val in ("KAPALI", "CLOSED", "CLOSE"):
        return "KAPALI"
    return "AÇIK"


def detect_currency(sym: str, grp: str = "") -> str:
    s = str(sym or "").upper()
    g = normalize_group(grp)
    if s.endswith(".IS") or "BIST" in g.upper():
        return "TRY"
    if g == "Endeksler" or s.startswith("^"):
        return "PUAN"
    return "USD"


def format_instrument_name(sym: str) -> str:
    s = str(sym or "").strip().upper()
    if s.endswith("-USD"):
        return s[:-4]
    if s.endswith(".IS"):
        return s[:-3]
    return s


def today_report_filename(now_ist: datetime | None = None) -> str:
    dt = (now_ist or datetime.now(IST)).astimezone(IST)
    return f"screener_{dt.strftime('%Y-%m-%d')}.csv"


def is_today_report_file(filename_or_path: str | Path, now_ist: datetime | None = None) -> bool:
    return Path(filename_or_path).name == today_report_filename(now_ist)


def is_crypto_0300_window_ready(now_ist: datetime | None = None) -> bool:
    dt = (now_ist or datetime.now(IST)).astimezone(IST)
    return dt.time() >= CRYPTO_ROLLOVER_TIME


def is_market_open_for_group(group: str, now_ist: datetime | None = None) -> bool:
    """
    Kripto 7/24 AÇIK kabul edilir.
    Diğer gruplar hafta sonu kapalıdır ve kendi seans saatlerine göre AÇIK/KAPALI döner.
    """
    grp = normalize_group(group)
    tz_name, open_t, close_t, always_active = SESSION_SCHEDULE.get(
        grp, ("Europe/Istanbul", time(10, 0), time(18, 10), False)
    )
    if always_active:
        return True

    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    now_local = current_ist.astimezone(ZoneInfo(tz_name))
    if now_local.weekday() >= 5:
        return False

    open_local = now_local.replace(
        hour=open_t.hour, minute=open_t.minute, second=0, microsecond=0
    )
    if close_t is not None:
        close_local = now_local.replace(
            hour=close_t.hour, minute=close_t.minute, second=0, microsecond=0
        )
        return open_local <= now_local <= close_local

    return now_local >= open_local


def is_symbol_market_open(sym: str, grp: str = "", now_ist: datetime | None = None) -> tuple[bool, str]:
    g_norm = normalize_group(grp)
    if not g_norm:
        s_up = str(sym or "").strip().upper()
        for g_name, syms in GROUPS.items():
            if s_up in [x.upper() for x in syms]:
                g_norm = normalize_group(g_name)
                break
    if not g_norm:
        s_up = str(sym or "").strip().upper()
        if s_up.endswith("-USD"):
            g_norm = "Kripto"
        elif s_up.endswith(".IS"):
            g_norm = "BIST 30"
        elif s_up.endswith("=F"):
            g_norm = "Emtia"
        elif s_up.startswith("^"):
            g_norm = "Endeksler"
        else:
            g_norm = "ABD"

    return is_market_open_for_group(g_norm, now_ist), g_norm


def lock_file_for_date(date_str: str) -> Path:
    cleaned = str(date_str or "").strip()
    if not cleaned:
        raise ValueError("Kilit dosyası için tarih boş olamaz.")
    safe_date = "".join(c for c in cleaned if c.isalnum() or c == "-")
    if not safe_date:
        raise ValueError(f"Geçersiz tarih değeri: {date_str!r}")
    return REPORT_DIR / f"karar_kilidi_{safe_date}.json"


def _load_local_daily_lock(date_str: str) -> dict[str, dict]:
    p = lock_file_for_date(date_str)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return dict(data["entries"])
        if isinstance(data, dict):
            return dict(data)
        return {}
    except Exception as exc:
        logger.warning("Yerel günlük kilit okunamadı (%s): %s", p.name, exc)
        return {}


def load_daily_lock(date_str: str) -> dict[str, object]:
    local_entries = _load_local_daily_lock(date_str)
    if sheets_enabled():
        try:
            sheet_entries = read_daily_lock_from_sheet(date_str)
            merged = dict(local_entries)
            # Sheets üzerindeki mevcut kilit her zaman önceliklidir
            merged.update(sheet_entries)
            return {"single_run_day": date_str, "entries": merged}
        except Exception as exc:
            logger.warning("Google Sheets günlük kilit okunamadı (%s), yerel kilit kullanılıyor: %s", date_str, exc)
    return {"single_run_day": date_str, "entries": local_entries}


def save_daily_lock(date_str: str, lock_bundle: dict[str, object]) -> None:
    raw_entries = lock_bundle.get("entries", {})
    entries: dict[str, dict] = dict(raw_entries) if isinstance(raw_entries, dict) else {}

    if sheets_enabled():
        try:
            remote_entries = read_daily_lock_from_sheet(date_str)
            # First-Write-Wins: Sheets'te daha önce kilitlenmiş anahtar varsa asla ezilmez
            entries.update(remote_entries)
            write_daily_lock_to_sheet(date_str, entries)
        except Exception as exc:
            logger.warning("Google Sheets günlük kilit senkronize edilemedi (%s): %s", date_str, exc)

    payload = {
        "single_run_day": date_str,
        "locked_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
        "entries": entries,
    }
    atomic_write_text(
        lock_file_for_date(date_str),
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def fetch_daily_batch(symbols: list[str], period: str = "65d") -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    unique_syms = list(dict.fromkeys([s for s in symbols if s]))
    if not unique_syms:
        return result

    try:
        raw = yf.download(
            tickers=unique_syms,
            period=period,
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.error("Toplu günlük veri indirilemedi: %s", exc)
        return result

    if raw is None or raw.empty:
        return result

    if not isinstance(raw.columns, pd.MultiIndex):
        sym = unique_syms[0]
        df = raw.dropna(subset=["High", "Low", "Close"]).copy()
        if len(df) >= 6:
            df.index = pd.to_datetime(df.index)
            result[sym] = df
        return result

    lvl0 = set(raw.columns.get_level_values(0))
    for sym in unique_syms:
        if sym not in lvl0:
            continue
        try:
            df = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
            if len(df) >= 6:
                df.index = pd.to_datetime(df.index)
                result[sym] = df
        except Exception as exc:
            logger.debug("Sembol ayrıştırılamadı (%s): %s", sym, exc)
    return result


@st.cache_data(ttl=180, show_spinner=False)
def fetch_live_ohlc_for_symbols(symbols_tuple: tuple[str, ...]) -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    symbols = list(dict.fromkeys([s for s in symbols_tuple if s]))
    if not symbols:
        return result

    try:
        raw = yf.download(
            tickers=symbols,
            period="15d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Açık pozisyonlar için günlük fitil verisi alınamadı: %s", exc)
        return result

    if raw is None or raw.empty:
        return result

    if not isinstance(raw.columns, pd.MultiIndex):
        sym = symbols[0]
        df_s = raw.dropna(subset=["High", "Low", "Close"]).copy()
        if not df_s.empty:
            df_s.index = pd.to_datetime(df_s.index).tz_localize(None)
            result[sym] = df_s
        return result

    lvl0 = set(raw.columns.get_level_values(0))
    for sym in symbols:
        if sym not in lvl0:
            continue
        try:
            df_s = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
            if not df_s.empty:
                df_s.index = pd.to_datetime(df_s.index).tz_localize(None)
                result[sym] = df_s
        except Exception:
            continue

    return result


def fetch_crypto_03_opens_batch(
    crypto_syms: list[str],
    now_ist: datetime,
) -> dict[str, float]:
    opens_map: dict[str, float] = {}
    unique_syms = list(dict.fromkeys([s for s in crypto_syms if s]))
    if not unique_syms:
        return opens_map

    current_ist = now_ist.astimezone(IST)
    target_day = current_ist.date()
    if current_ist.time() < CRYPTO_ROLLOVER_TIME:
        target_day = target_day - timedelta(days=1)

    try:
        intra = yf.download(
            tickers=unique_syms,
            period="5d",
            interval="1h",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Kripto 03:00 saatlik verisi toplu çekilemedi: %s", exc)
        return opens_map

    if intra is None or intra.empty:
        return opens_map

    def _extract_03(df_sub: pd.DataFrame) -> float | None:
        df_clean = df_sub.dropna(subset=["Open"])
        if df_clean.empty:
            return None
        idx = pd.to_datetime(df_clean.index)
        idx_ist = idx.tz_localize("UTC").tz_convert(IST) if idx.tz is None else idx.tz_convert(IST)
        mask_day_03 = (idx_ist.date == target_day) & (idx_ist.hour == CRYPTO_ROLLOVER_TIME.hour)
        matched = df_clean[mask_day_03]
        if matched.empty:
            matched = df_clean[idx_ist.hour == CRYPTO_ROLLOVER_TIME.hour]
        target = matched if not matched.empty else df_clean
        val = safe_float(target["Open"].iloc[0], default=0.0)
        return val if val > 0 else None

    if not isinstance(intra.columns, pd.MultiIndex):
        px = _extract_03(intra)
        if px is not None:
            opens_map[unique_syms[0]] = px
        return opens_map

    lvl0 = set(intra.columns.get_level_values(0))
    for sym in unique_syms:
        if sym not in lvl0:
            continue
        try:
            px = _extract_03(intra[sym])
            if px is not None:
                opens_map[sym] = px
        except Exception as exc:
            logger.debug("Kripto 03:00 bar ayrıştırma hatası (%s): %s", sym, exc)

    return opens_map


def evaluate_symbol_with_single_daily_lock(
    group: str,
    sym: str,
    df: pd.DataFrame,
    run_date_str: str,
    now_ist: datetime,
    entries: dict[str, dict],
    crypto_03_open: float | None = None,
    allow_new_lock: bool = True,
) -> dict | None:
    grp = normalize_group(group)
    market_status = "AÇIK" if is_market_open_for_group(grp, now_ist) else "KAPALI"

    if df is None or len(df) < 6:
        return None

    # Gün içi değişen son mumu (-1) dışarıda bırakıp kapanmış son 5 tam günü al
    completed_5 = df.iloc[-6:-1]
    h5 = float(completed_5["High"].max())
    l5 = float(completed_5["Low"].min())
    last_close = float(df["Close"].iloc[-1])
    as_of_date = df.index[-1].strftime("%Y-%m-%d")

    if grp == "Kripto" and crypto_03_open is not None and crypto_03_open > 0:
        open_px = crypto_03_open
    else:
        open_px = (
            float(df["Open"].iloc[-1])
            if "Open" in df.columns and pd.notna(df["Open"].iloc[-1])
            else last_close
        )

    single_day_key = f"SINGLE_DAY|{run_date_str}|{grp}|{sym}"
    legacy_key = f"{run_date_str}|{grp}|{sym}|{as_of_date}"

    locked: dict | None = entries.get(single_day_key) or entries.get(legacy_key)
    if locked is None:
        if not allow_new_lock:
            return None

        pivot = (h5 + l5 + open_px) / 3.0
        mid = (h5 + l5) / 2.0
        diff = mid - pivot

        dpr_5_high = (pivot - diff) if open_px > pivot else mid
        dpr_5_low = (pivot - diff) if open_px < pivot else mid

        last_dt = df.index[-1]
        cur_month_df = df[
            (df.index.year == last_dt.year) & (df.index.month == last_dt.month)
        ]
        mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else df.iloc[-1]
        mor_high = float(mor_base["High"])
        mor_low = float(mor_base["Low"])

        if open_px > mor_high:
            trend, trend_score = "YÜKSELİŞ", 10
        elif open_px < mor_low:
            trend, trend_score = "DÜŞÜŞ", -1
        else:
            trend, trend_score = "NÖTR", 0

        if open_px > dpr_5_high:
            signal, sig_score = "AL", 10
        elif open_px < dpr_5_low:
            signal, sig_score = "SAT", -1
        else:
            signal, sig_score = "NÖTR", 0

        r1 = (2.0 * pivot) - l5
        s1 = (2.0 * pivot) - h5
        ara_destek = (pivot + s1) / 2.0
        ara_direnc = (pivot + r1) / 2.0

        direction = signal if signal in ("AL", "SAT") else ("SAT" if trend == "DÜŞÜŞ" else "AL")
        if direction == "AL":
            entry = dpr_5_high
            tp = r1
            sl = ara_destek
            risk = entry - sl
            reward = tp - entry
        else:
            entry = dpr_5_low
            tp = s1
            sl = ara_direnc
            risk = sl - entry
            reward = entry - tp

        rr = float(reward / risk) if risk > 0 else 0.0
        if rr > 2.51:
            quality = "MÜKEMMEL"
        elif rr > 1.50:
            quality = "İDEAL"
        else:
            quality = "İŞLEM YAPMA"

        product = trend_score * sig_score
        if product > 10:
            action = "AL"
        elif product == 1:
            action = "SAT"
        else:
            action = "BEKLE"

        locked = {
            "Kilit Modu": "TEK_SEFERLIK_GUNLUK",
            "Kilit Zamanı TSİ": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "Tarih": as_of_date,
            "Açılış": round(open_px, 6),
            "Trend": trend,
            "Sinyal": signal,
            "Hareket": action,
            "Giriş": round(entry, 6),
            "TP": round(tp, 6),
            "SL": round(sl, 6),
            "R/R": round(rr, 2),
            "Kalite": quality,
            "Pivot": round(pivot, 6),
            "MOR Üst": round(mor_high, 6),
            "MOR Alt": round(mor_low, 6),
            "5DPR Üst": round(dpr_5_high, 6),
            "5DPR Alt": round(dpr_5_low, 6),
        }
        entries[single_day_key] = locked

    return {
        "Grup": grp,
        "Sembol": sym,
        "Para Birimi": detect_currency(sym, grp),
        "Tarih": locked["Tarih"],
        "Piyasa": market_status,
        "Açılış": locked["Açılış"],
        "Son": round(last_close, 6),
        "Trend": locked["Trend"],
        "Sinyal": locked["Sinyal"],
        "Hareket": locked["Hareket"],
        "Giriş": locked["Giriş"],
        "TP": locked["TP"],
        "SL": locked["SL"],
        "R/R": locked["R/R"],
        "Kalite": locked["Kalite"],
        "Pivot": locked["Pivot"],
        "MOR Üst": locked["MOR Üst"],
        "MOR Alt": locked["MOR Alt"],
        "5DPR Üst": locked["5DPR Üst"],
        "5DPR Alt": locked["5DPR Alt"],
        "Kilit Modu": locked.get("Kilit Modu", "TEK_SEFERLIK_GUNLUK"),
        "Rapor Günü": run_date_str,
    }


def run_daily_screener(
    selected_groups: list[str] | None = None,
    save_files: bool = True,
    target_date_str: str | None = None,
) -> tuple[pd.DataFrame, Path | None]:
    now_ist = datetime.now(IST)
    run_date_str = target_date_str or now_ist.strftime("%Y-%m-%d")
    groups_to_run = list(
        dict.fromkeys([normalize_group(g) for g in (selected_groups or list(GROUPS.keys()))])
    )

    lock_bundle = load_daily_lock(run_date_str)
    entries: dict[str, dict] = lock_bundle["entries"]  # type: ignore[assignment]
    prev_entry_count = len(entries)

    crypto_03_ready = is_crypto_0300_window_ready(now_ist)
    crypto_03_map: dict[str, float] = {}
    if "Kripto" in groups_to_run and crypto_03_ready:
        crypto_03_map = fetch_crypto_03_opens_batch(GROUPS.get("Kripto", []), now_ist)

    all_rows: list[dict] = []
    for grp in groups_to_run:
        if grp == "Kripto" and not crypto_03_ready:
            logger.warning(
                "Kripto 03:00 TSİ kapanış/açılış sınırı henüz oluşmadı (%s); yeni günlük kilit atlanıyor.",
                now_ist.strftime("%H:%M"),
            )
        allow_new = True if grp != "Kripto" else crypto_03_ready

        syms = GROUPS.get(grp, [])
        ohlc_map = fetch_daily_batch(syms)
        for sym in syms:
            rec = evaluate_symbol_with_single_daily_lock(
                group=grp,
                sym=sym,
                df=ohlc_map.get(sym, pd.DataFrame()),
                run_date_str=run_date_str,
                now_ist=now_ist,
                entries=entries,
                crypto_03_open=crypto_03_map.get(sym) if grp == "Kripto" else None,
                allow_new_lock=allow_new,
            )
            if rec is not None:
                all_rows.append(rec)

    if len(entries) != prev_entry_count:
        save_daily_lock(run_date_str, {"single_run_day": run_date_str, "entries": entries})
        # Remote'da daha önce oluşmuş farklı değerler varsa güncel kilidi tekrar oku
        refreshed = load_daily_lock(run_date_str)
        refreshed_entries: dict[str, dict] = refreshed["entries"]  # type: ignore[assignment]
        for row in all_rows:
            k = f"SINGLE_DAY|{run_date_str}|{row['Grup']}|{row['Sembol']}"
            if k in refreshed_entries:
                lk = refreshed_entries[k]
                for field in (
                    "Tarih", "Açılış", "Trend", "Sinyal", "Hareket",
                    "Giriş", "TP", "SL", "R/R", "Kalite", "Pivot",
                    "MOR Üst", "MOR Alt", "5DPR Üst", "5DPR Alt", "Kilit Modu",
                ):
                    if field in lk:
                        row[field] = lk[field]

    df_out = pd.DataFrame(all_rows)
    saved_csv: Path | None = None

    if save_files and not df_out.empty:
        csv_path = REPORT_DIR / f"screener_{run_date_str}.csv"
        if csv_path.exists():
            try:
                old_df = pd.read_csv(csv_path)
                if not old_df.empty and "Sembol" in old_df.columns:
                    new_syms = set(df_out["Sembol"].tolist())
                    kept_old = old_df[~old_df["Sembol"].isin(new_syms)]
                    if not kept_old.empty:
                        df_out = pd.concat([kept_old, df_out], ignore_index=True)
            except Exception as exc:
                logger.warning("Mevcut CSV birleştirilemedi (%s): %s", csv_path.name, exc)

        atomic_write_text(csv_path, df_out.to_csv(index=False), encoding="utf-8-sig")
        saved_csv = csv_path
        try:
            xlsx_path = REPORT_DIR / f"screener_{run_date_str}.xlsx"
            df_out.to_excel(xlsx_path, index=False)
        except Exception as exc:
            logger.debug("XLSX yazılamadı: %s", exc)

    return df_out, saved_csv


def update_live_wicks_in_csv(csv_path: Path, now_ist: datetime | None = None) -> pd.DataFrame:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    if not is_today_report_file(csv_path, current_ist):
        raise ValueError(
            f"Canlı fitil güncellemesi yalnızca bugünün dosyasında ({today_report_filename(current_ist)}) yapılabilir; "
            f"geçmiş tarihli dosya korunur: {csv_path.name}"
        )

    df = pd.read_csv(csv_path)
    if df.empty or "Sembol" not in df.columns:
        return df

    if "Piyasa Durumu" in df.columns and "Piyasa" not in df.columns:
        df = df.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Piyasa" not in df.columns:
        df["Piyasa"] = "AÇIK"

    for col, default_val in [
        ("Gün Yüksek", "-"),
        ("Gün Düşük", "-"),
        ("Fitil Durumu", "-"),
        ("Son Güncelleme TSİ", "-"),
    ]:
        if col not in df.columns:
            df[col] = default_val

    df["Grup"] = df["Grup"].astype(str).map(normalize_group)
    open_mask = df["Grup"].map(lambda g: is_market_open_for_group(g, current_ist))
    df["Piyasa"] = np.where(open_mask, "AÇIK", "KAPALI")
    df["Son Güncelleme TSİ"] = current_ist.strftime("%H:%M")

    for num_col in ("Gün Yüksek", "Gün Düşük"):
        if num_col in df.columns:
            df[num_col] = pd.to_numeric(
                df[num_col].replace("-", np.nan),
                errors="coerce",
            ).astype("float64")

    open_syms = sorted(set(df.loc[open_mask, "Sembol"].dropna().astype(str).tolist()))
    if not open_syms:
        atomic_write_text(csv_path, df.to_csv(index=False), encoding="utf-8-sig")
        return df

    ohlc_map = fetch_daily_batch(open_syms, period="10d")
    latest_bars: dict[str, tuple[float, float, float]] = {}
    for sym, hist in ohlc_map.items():
        if hist is not None and not hist.empty:
            latest_bars[sym] = (
                float(hist["High"].iloc[-1]),
                float(hist["Low"].iloc[-1]),
                float(hist["Close"].iloc[-1]),
            )

    for idx in df.index[open_mask]:
        sym = str(df.at[idx, "Sembol"])
        bar = latest_bars.get(sym)
        if bar is None:
            continue
        b_high, b_low, b_close = bar
        df.at[idx, "Son"] = round(b_close, 6)
        df.at[idx, "Gün Yüksek"] = round(b_high, 6)
        df.at[idx, "Gün Düşük"] = round(b_low, 6)

        side = str(df.at[idx, "Hareket"]).upper()
        tp = safe_float(df.at[idx, "TP"], 0.0)
        sl = safe_float(df.at[idx, "SL"], 0.0)
        entry = safe_float(df.at[idx, "Giriş"], 0.0)

        wick_status = "BEKLEMEDE"
        if side == "AL":
            if sl > 0 and b_low <= sl:
                wick_status = "SL GÖRÜLDÜ"
            elif tp > 0 and b_high >= tp:
                wick_status = "TP GÖRÜLDÜ"
            elif entry > 0 and b_high >= entry:
                wick_status = "GİRİŞ GÖRÜLDÜ"
        elif side == "SAT":
            if sl > 0 and b_high >= sl:
                wick_status = "SL GÖRÜLDÜ"
            elif tp > 0 and b_low <= tp:
                wick_status = "TP GÖRÜLDÜ"
            elif entry > 0 and b_low <= entry:
                wick_status = "GİRİŞ GÖRÜLDÜ"

        df.at[idx, "Fitil Durumu"] = wick_status

    atomic_write_text(csv_path, df.to_csv(index=False), encoding="utf-8-sig")
    return df


def _filter_valid_portfolio_items(raw_items: list[dict]) -> list[dict]:
    valid_records: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("Sembol", "")).strip().upper()
        qty = safe_float(item.get("Miktar"), 0.0)
        entry = safe_float(item.get("Giriş Fiyatı"), 0.0)
        if not sym or qty <= 0 or entry <= 0:
            continue
        cleaned = dict(item)
        cleaned["Sembol"] = sym
        cleaned["Grup"] = normalize_group(str(cleaned.get("Grup", "")))
        cleaned["Para Birimi"] = str(
            cleaned.get("Para Birimi") or detect_currency(cleaned["Sembol"], cleaned["Grup"])
        ).strip()
        cleaned["Enstrüman"] = str(
            cleaned.get("Enstrüman") or format_instrument_name(cleaned["Sembol"])
        ).strip()
        cleaned["Yön"] = normalize_side(cleaned.get("Yön"))
        cleaned["Durum"] = normalize_status(cleaned.get("Durum"))
        cleaned["Miktar"] = qty
        cleaned["Giriş Fiyatı"] = round(entry, 6)
        cleaned["TP"] = round(safe_float(cleaned.get("TP"), 0.0), 6)
        cleaned["SL"] = round(safe_float(cleaned.get("SL"), 0.0), 6)
        cleaned["Gerçekleşen K/Z"] = round(safe_float(cleaned.get("Gerçekleşen K/Z"), 0.0), 6)
        exit_px = cleaned.get("Çıkış Fiyatı")
        cleaned["Çıkış Fiyatı"] = None if exit_px in ("", None) else round(safe_float(exit_px, 0.0), 6)
        if cleaned.get("Kapanış Tipi") == "":
            cleaned["Kapanış Tipi"] = None
        if cleaned.get("Çıkış Zamanı") == "":
            cleaned["Çıkış Zamanı"] = None
        valid_records.append(cleaned)
    return valid_records


def _load_local_portfolio_records() -> list[dict]:
    if not PORTFOLIO_FILE.exists():
        return []
    try:
        data = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return _filter_valid_portfolio_items(data)
    except Exception as exc:
        logger.warning("Yerel portföy dosyası okunamadı: %s", exc)
        return []


def load_portfolio_records() -> list[dict]:
    if sheets_enabled():
        try:
            sheet_records = read_portfolio_from_sheet()
            return _filter_valid_portfolio_items(sheet_records)
        except Exception as exc:
            logger.warning("Google Sheets portföy okunamadı, yerel JSON kullanılıyor: %s", exc)
    return _load_local_portfolio_records()


def save_portfolio_records(positions: list[dict]) -> None:
    normalized = _filter_valid_portfolio_items(positions)
    atomic_write_text(
        PORTFOLIO_FILE,
        json.dumps(normalized, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if sheets_enabled():
        try:
            write_portfolio_to_sheet(normalized)
        except Exception as exc:
            logger.warning("Google Sheets portföy yazılamadı: %s", exc)


def calc_position_pnl(pos: dict, exit_or_current_price: float | None) -> float | None:
    if exit_or_current_price is None:
        return None
    qty = safe_float(pos.get("Miktar"), 0.0)
    entry = safe_float(pos.get("Giriş Fiyatı"), 0.0)
    side = normalize_side(pos.get("Yön"))
    return (
        (exit_or_current_price - entry) * qty
        if side == "AL"
        else (entry - exit_or_current_price) * qty
    )


def evaluate_and_autoclose_positions(
    positions: list[dict],
    ohlc_map: dict[str, pd.DataFrame],
    csv_price_map: dict[str, float],
    now_ist: datetime | None = None,
) -> tuple[list[dict], list[str], dict[str, float]]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    live_price_map = dict(csv_price_map)
    for sym, df_s in ohlc_map.items():
        if df_s is not None and not df_s.empty:
            live_price_map[sym] = float(df_s["Close"].iloc[-1])

    closed_events: list[str] = []
    changed = False
    now_str = current_ist.strftime("%Y-%m-%d %H:%M")

    for pos in positions:
        if normalize_status(pos.get("Durum")) != "AÇIK":
            continue

        sym = str(pos.get("Sembol", "")).strip().upper()
        side = normalize_side(pos.get("Yön"))
        tp = safe_float(pos.get("TP"), 0.0)
        sl = safe_float(pos.get("SL"), 0.0)
        grp = normalize_group(str(pos.get("Grup", "")))
        pos["Grup"] = grp
        ccy = str(pos.get("Para Birimi") or detect_currency(sym, grp))
        label = str(pos.get("Enstrüman") or format_instrument_name(sym))

        open_ts_raw = str(pos.get("Açılış Zamanı", ""))[:10]
        try:
            open_date = pd.to_datetime(open_ts_raw).normalize()
        except Exception:
            open_date = None

        df_s = ohlc_map.get(sym)
        bars_to_check = pd.DataFrame()
        if df_s is not None and not df_s.empty:
            if open_date is not None:
                bars_to_check = df_s[df_s.index.normalize() >= open_date]
            if bars_to_check.empty:
                bars_to_check = df_s.tail(1)

        hit_reason: str | None = None
        exit_px: float | None = None

        if not bars_to_check.empty:
            for _, bar in bars_to_check.iterrows():
                b_high = safe_float(bar.get("High"), 0.0)
                b_low = safe_float(bar.get("Low"), 0.0)
                if side == "AL":
                    if sl > 0 and b_low > 0 and b_low <= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_high > 0 and b_high >= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                        break
                else:
                    if sl > 0 and b_high > 0 and b_high >= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_low > 0 and b_low <= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                        break

        if hit_reason is None and sym in live_price_map:
            last_px = safe_float(live_price_map[sym], 0.0)
            if last_px > 0:
                if side == "AL":
                    if sl > 0 and last_px <= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                    elif tp > 0 and last_px >= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                else:
                    if sl > 0 and last_px >= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                    elif tp > 0 and last_px <= tp:
                        hit_reason, exit_px = "OTO-TP", tp

        if hit_reason is not None and exit_px is not None:
            realized = calc_position_pnl(pos, exit_px) or 0.0
            pos["Durum"] = "KAPALI"
            pos["Kapanış Tipi"] = hit_reason
            pos["Çıkış Zamanı"] = now_str
            pos["Çıkış Fiyatı"] = round(float(exit_px), 6)
            pos["Gerçekleşen K/Z"] = round(float(realized), 6)
            changed = True
            closed_events.append(
                f"{label} ({sym} - {side}) [{hit_reason}] @ {exit_px:.4f} -> K/Z: {realized:+.4f} {ccy}"
            )

    if changed:
        save_portfolio_records(positions)

    return positions, closed_events, live_price_map


def get_screener_signal_direction(df_screen: pd.DataFrame, sym: str) -> str | None:
    """Tarama tablosundaki Hareket değerine göre izin verilen yönü ('AL' veya 'SAT') döner."""
    if df_screen is None or df_screen.empty or "Sembol" not in df_screen.columns or "Hareket" not in df_screen.columns:
        return None
    sym_clean = str(sym or "").strip().upper()
    matched = df_screen[df_screen["Sembol"].astype(str).str.strip().str.upper() == sym_clean]
    if matched.empty:
        return None
    hareket = str(matched.iloc[0].get("Hareket", "")).strip().upper()
    return hareket if hareket in ("AL", "SAT") else None


def open_new_position(
    sym: str,
    qty: float,
    entry_px: float,
    tp_px: float = 0.0,
    sl_px: float = 0.0,
    grp: str = "",
    df_screen: pd.DataFrame | None = None,
    note: str = "Streamlit arayüzünden açıldı",
    now_ist: datetime | None = None,
) -> tuple[bool, str]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    sym_clean = str(sym or "").strip().upper()
    if not sym_clean:
        return False, "Geçerli bir sembol seçin."
    if qty <= 0 or entry_px <= 0:
        return False, "Miktar ve giriş fiyatı sıfırdan büyük olmalıdır."

    signal_side = get_screener_signal_direction(df_screen, sym_clean) if df_screen is not None else None
    if signal_side not in ("AL", "SAT"):
        return False, f"{sym_clean} için tarama sonucunda aktif AL (Long) veya SAT (Short) sinyali bulunmuyor."

    mkt_open, resolved_grp = is_symbol_market_open(sym_clean, grp, current_ist)
    if not mkt_open:
        return False, f"{resolved_grp} piyasası şu an KAPALI olduğu için {sym_clean} pozisyonu açılamaz."

    ccy = detect_currency(sym_clean, resolved_grp)
    positions = load_portfolio_records()
    pos_id = f"POS-{current_ist.strftime('%Y%m%d-%H%M%S')}-{sym_clean}"
    positions.append({
        "ID": pos_id,
        "Açılış Zamanı": current_ist.strftime("%Y-%m-%d %H:%M"),
        "Kaynak Rapor": "screener_birlesik",
        "Grup": resolved_grp,
        "Enstrüman": format_instrument_name(sym_clean),
        "Para Birimi": ccy,
        "Sembol": sym_clean,
        "Yön": signal_side,
        "Miktar": float(qty),
        "Giriş Fiyatı": round(float(entry_px), 6),
        "TP": round(float(tp_px), 6),
        "SL": round(float(sl_px), 6),
        "Durum": "AÇIK",
        "Kapanış Tipi": None,
        "Çıkış Zamanı": None,
        "Çıkış Fiyatı": None,
        "Gerçekleşen K/Z": 0.0,
        "Not": note,
    })
    save_portfolio_records(positions)
    side_label = "Long (AL)" if signal_side == "AL" else "Short (SAT)"
    return True, f"Pozisyon açıldı: {pos_id} ({sym_clean}, {side_label}, {qty:g} @ {entry_px:.4f} {ccy})"


def close_open_position_by_id(
    pos_id: str,
    exit_px: float,
    now_ist: datetime | None = None,
) -> tuple[bool, str]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    if exit_px <= 0:
        return False, "Çıkış fiyatı sıfırdan büyük olmalıdır."

    positions = load_portfolio_records()
    for pos in positions:
        if str(pos.get("ID", "")) == pos_id and normalize_status(pos.get("Durum")) == "AÇIK":
            qty = safe_float(pos.get("Miktar"), 0.0)
            entry = safe_float(pos.get("Giriş Fiyatı"), 0.0)
            side = normalize_side(pos.get("Yön"))
            ccy = str(pos.get("Para Birimi") or detect_currency(str(pos.get("Sembol", "")), str(pos.get("Grup", ""))))
            realized = (exit_px - entry) * qty if side == "AL" else (entry - exit_px) * qty
            pos["Durum"] = "KAPALI"
            pos["Kapanış Tipi"] = "MANUEL"
            pos["Çıkış Zamanı"] = current_ist.strftime("%Y-%m-%d %H:%M")
            pos["Çıkış Fiyatı"] = round(float(exit_px), 6)
            pos["Gerçekleşen K/Z"] = round(float(realized), 6)
            save_portfolio_records(positions)
            return True, f"Pozisyon kapatıldı: {pos_id} @ {exit_px:.4f} | K/Z: {realized:+.4f} {ccy}"

    return False, f"Açık pozisyon bulunamadı: {pos_id}"


def build_trade_results_df(
    positions: list[dict],
    price_map: dict[str, float],
) -> pd.DataFrame:
    rows: list[dict] = []
    for p in positions:
        sym = str(p.get("Sembol", "-"))
        grp = normalize_group(str(p.get("Grup", "")))
        side = normalize_side(p.get("Yön"))
        qty = safe_float(p.get("Miktar"), 0.0)
        entry = safe_float(p.get("Giriş Fiyatı"), 0.0)
        tp = safe_float(p.get("TP"), 0.0)
        sl = safe_float(p.get("SL"), 0.0)
        status = normalize_status(p.get("Durum"))
        ccy = str(p.get("Para Birimi") or detect_currency(sym, grp))

        risk_per_unit = (
            max(0.0, entry - sl) if side == "AL" else max(0.0, sl - entry)
        ) if sl > 0 else 0.0
        total_risk = risk_per_unit * qty

        if status == "KAPALI":
            exit_px = safe_float(p.get("Çıkış Fiyatı"), entry)
            net_pnl = safe_float(p.get("Gerçekleşen K/Z"), 0.0)
            if net_pnl > 0:
                outcome = "KÂR (TP/ÇIKIŞ)"
            elif net_pnl < 0:
                outcome = "ZARAR (SL/ÇIKIŞ)"
            else:
                outcome = "BAŞABAŞ"
        else:
            cur_px = price_map.get(sym)
            exit_px = float(cur_px) if cur_px is not None else entry
            if cur_px is not None:
                raw_u = (cur_px - entry) * qty if side == "AL" else (entry - cur_px) * qty
                net_pnl = float(raw_u)
                outcome = "AÇIK KÂRDA" if net_pnl > 0 else ("AÇIK ZARARDA" if net_pnl < 0 else "AÇIK")
            else:
                net_pnl = 0.0
                outcome = "AÇIK"

        net_r = round(net_pnl / total_risk, 2) if total_risk > 0 else 0.0
        rows.append({
            "ID": str(p.get("ID", "-")),
            "Açılış": str(p.get("Açılış Zamanı", "-")),
            "Grup": grp,
            "Sembol": sym,
            "Yön": side,
            "Miktar": qty,
            "Giriş": round(entry, 6),
            "TP": round(tp, 6),
            "SL": round(sl, 6),
            "Çıkış / Son": round(exit_px, 6),
            "Durum": status,
            "Kapanış Tipi": str(p.get("Kapanış Tipi") or "-"),
            "Netice": outcome,
            "Net K/Z": round(net_pnl, 4),
            "Para Birimi": ccy,
            "Net R": net_r,
        })
    return pd.DataFrame(rows)


def list_saved_reports() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


@st.cache_data(ttl=300, show_spinner=False)
def cached_load_sheets_archive_df() -> pd.DataFrame:
    if not sheets_enabled():
        return pd.DataFrame()
    try:
        rows = read_screener_archive_from_sheet("screener_arsiv")
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception as exc:
        logger.warning("Google Sheets screener_arsiv okunamadı: %s", exc)
        return pd.DataFrame()


def get_available_archive_options(local_files: list[Path], sheets_df: pd.DataFrame) -> list[str]:
    options: list[str] = [f.name for f in local_files]
    if sheets_df is not None and not sheets_df.empty:
        day_col = "Rapor Günü" if "Rapor Günü" in sheets_df.columns else ("Tarih" if "Tarih" in sheets_df.columns else None)
        if day_col:
            days = sorted(
                {str(d).strip() for d in sheets_df[day_col].dropna().tolist() if str(d).strip()},
                reverse=True,
            )
            local_names = set(options)
            for d in days:
                csv_like = f"screener_{d}.csv"
                if csv_like not in local_names:
                    options.append(f"{SHEETS_ARCHIVE_PREFIX}{d}")
    return options


@st.cache_data(ttl=300, show_spinner=False)
def cached_fetch_chart_ohlc(symbols_tuple: tuple[str, ...], period: str = "40d") -> dict[str, pd.DataFrame]:
    return fetch_daily_batch(list(symbols_tuple), period=period)


def compute_non_overlapping_y(
    levels: list[tuple[str, float, str]],
    y_min: float,
    y_max: float,
) -> list[tuple[str, float, float, str]]:
    if not levels:
        return []
    span = max(y_max - y_min, 1e-6)
    min_gap = span * 0.045
    sorted_lvls = sorted(levels, key=lambda x: x[1])
    placed: list[tuple[str, float, float, str]] = []
    last_y = -float("inf")
    for label_txt, raw_y, col in sorted_lvls:
        disp_y = max(raw_y, last_y + min_gap)
        placed.append((label_txt, raw_y, disp_y, col))
        last_y = disp_y
    return placed


def render_portfolio_summary_cards(
    trades_df: pd.DataFrame,
    initial_capital: float,
) -> None:
    st.markdown(
        """
        <style>
            .summary-ccy-title {
                font-size: 13px;
                font-weight: 600;
                opacity: 0.85;
                margin: 14px 0 6px 0;
            }
            .summary-grid {
                display: grid;
                grid-template-columns: repeat(5, minmax(0, 1fr));
                gap: 12px;
                margin-bottom: 10px;
            }
            @media (max-width: 1100px) {
                .summary-grid {
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                }
            }
            .summary-card {
                background: var(--secondary-background-color, rgba(148, 163, 184, 0.10));
                color: var(--text-color, inherit);
                border: 1px solid rgba(148, 163, 184, 0.25);
                border-radius: 10px;
                padding: 12px 14px;
            }
            .summary-label {
                font-size: 12px;
                font-weight: 500;
                opacity: 0.72;
                margin-bottom: 6px;
            }
            .summary-value {
                font-size: 18px;
                font-weight: 600;
                line-height: 1.25;
                font-variant-numeric: tabular-nums;
                word-break: break-word;
            }
            .summary-sub {
                font-size: 12px;
                font-weight: 500;
                margin-top: 4px;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )

    currencies = ["USD"]
    if not trades_df.empty and "Para Birimi" in trades_df.columns:
        present = [c for c in ["USD", "TRY", "PUAN"] if c in set(trades_df["Para Birimi"].tolist())]
        if present:
            currencies = present

    for ccy in currencies:
        if trades_df.empty:
            realized_pnl = 0.0
            unrealized_pnl = 0.0
        else:
            sub = trades_df[trades_df["Para Birimi"] == ccy]
            realized_pnl = float(
                pd.to_numeric(sub[sub["Durum"] == "KAPALI"]["Net K/Z"], errors="coerce").sum()
            )
            unrealized_pnl = float(
                pd.to_numeric(sub[sub["Durum"] == "AÇIK"]["Net K/Z"], errors="coerce").sum()
            )

        total_change = realized_pnl + unrealized_pnl
        current_portfolio_size = initial_capital + total_change
        change_pct = (total_change / initial_capital * 100.0) if initial_capital > 0 else 0.0

        realized_color = "#16a34a" if realized_pnl >= 0 else "#dc2626"
        unrealized_color = "#16a34a" if unrealized_pnl >= 0 else "#dc2626"
        total_color = "#16a34a" if total_change >= 0 else "#dc2626"
        safe_ccy = html.escape(ccy)

        st.markdown(
            f"""
            <div class="summary-ccy-title">Para Birimi: {safe_ccy}</div>
            <div class="summary-grid">
                <div class="summary-card">
                    <div class="summary-label">Başlangıç Büyüklüğü ({safe_ccy})</div>
                    <div class="summary-value">{initial_capital:,.2f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Gerçekleşen K/Z ({safe_ccy})</div>
                    <div class="summary-value" style="color:{realized_color};">{realized_pnl:+,.4f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Açık Tahmini K/Z ({safe_ccy})</div>
                    <div class="summary-value" style="color:{unrealized_color};">{unrealized_pnl:+,.4f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Güncel Portföy ({safe_ccy})</div>
                    <div class="summary-value">{current_portfolio_size:,.2f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Net Değişim ({safe_ccy})</div>
                    <div class="summary-value" style="color:{total_color};">{total_change:+,.2f}</div>
                    <div class="summary-sub" style="color:{total_color};">({change_pct:+.2f}%)</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_position_management_section(
    df_screen: pd.DataFrame,
    filtered_df: pd.DataFrame,
    price_map: dict[str, float],
    now_ist: datetime,
) -> None:
    st.divider()
    st.subheader("Pozisyon Aç & Kapat (Tarama Yönüne Göre Otomatik)")

    candidate_pool = filtered_df if not filtered_df.empty else df_screen
    sym_options = (
        sorted(candidate_pool["Sembol"].dropna().astype(str).str.strip().str.upper().unique().tolist())
        if (not candidate_pool.empty and "Sembol" in candidate_pool.columns)
        else []
    )

    if not sym_options:
        st.info("Pozisyon açmak için uygun enstrüman bulunamadı.")
        return

    default_sym = st.session_state.get("grafik_secili_sembol")
    if default_sym not in sym_options:
        default_sym = sym_options[0]

    chosen_sym = st.selectbox(
        "İşlem Açılacak Enstrüman",
        options=sym_options,
        index=sym_options.index(default_sym),
        key="pos_open_sym_select",
    )

    row_match = (
        df_screen[df_screen["Sembol"].astype(str).str.strip().str.upper() == chosen_sym]
        if (not df_screen.empty and "Sembol" in df_screen.columns)
        else pd.DataFrame()
    )
    row_data = row_match.iloc[0] if not row_match.empty else None

    hint_grp = normalize_group(str(row_data.get("Grup", ""))) if row_data is not None else ""
    mkt_open, resolved_grp = is_symbol_market_open(chosen_sym, hint_grp, now_ist)
    ccy = detect_currency(chosen_sym, resolved_grp)

    signal_side = get_screener_signal_direction(df_screen, chosen_sym)
    has_valid_signal = signal_side in ("AL", "SAT")
    side_text = "Long (AL)" if signal_side == "AL" else ("Short (SAT)" if signal_side == "SAT" else "Sinyal Yok")

    default_entry = safe_float(row_data.get("Giriş"), 0.0) if row_data is not None else 0.0
    if default_entry <= 0:
        default_entry = safe_float(row_data.get("Son"), 1.0) if row_data is not None else 1.0
    default_entry = max(default_entry, 0.0001)

    default_tp = max(safe_float(row_data.get("TP"), 0.0), 0.0) if row_data is not None else 0.0
    default_sl = max(safe_float(row_data.get("SL"), 0.0), 0.0) if row_data is not None else 0.0

    st.caption(
        f"Grup: **{resolved_grp}** | Piyasa: **{'AÇIK' if mkt_open else 'KAPALI'}** | "
        f"Tarama Yönü: **{side_text}** | Para Birimi: **{ccy}**"
    )
    if not mkt_open:
        st.warning(f"{resolved_grp} piyasası şu an KAPALI olduğu için {chosen_sym} pozisyonu açılamaz.")
    elif not has_valid_signal:
        st.info(f"{chosen_sym} için tarama sonucu işlem yönü (Long/Short) üretmediği için pozisyon açılamaz.")

    can_open = bool(mkt_open and has_valid_signal)

    with st.form(key="open_position_form", clear_on_submit=False):
        c1, c2, c3, c4 = st.columns(4)
        qty_val = c1.number_input(
            "Miktar",
            min_value=0.0001,
            value=1.0,
            step=0.1,
            format="%.4f",
        )
        entry_val = c2.number_input(
            f"Giriş Fiyatı ({ccy})",
            min_value=0.0001,
            value=float(default_entry),
            step=0.01,
            format="%.6f",
        )
        tp_val = c3.number_input(
            f"TP ({ccy})",
            min_value=0.0,
            value=float(default_tp),
            step=0.01,
            format="%.6f",
        )
        sl_val = c4.number_input(
            f"SL ({ccy})",
            min_value=0.0,
            value=float(default_sl),
            step=0.01,
            format="%.6f",
        )

        submit_label = f"{side_text} Pozisyon Aç" if has_valid_signal else "Pozisyon Açılamaz"
        submitted = st.form_submit_button(
            submit_label,
            type="primary",
            disabled=not can_open,
            width="stretch",
        )
        if submitted:
            ok, msg = open_new_position(
                sym=chosen_sym,
                qty=float(qty_val),
                entry_px=float(entry_val),
                tp_px=float(tp_val),
                sl_px=float(sl_val),
                grp=resolved_grp,
                df_screen=df_screen,
                now_ist=now_ist,
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    positions = load_portfolio_records()
    open_positions = [p for p in positions if normalize_status(p.get("Durum")) == "AÇIK"]
    if open_positions:
        st.markdown("#### Açık Pozisyonu Manuel Kapat")
        open_labels = {
            f"{p.get('ID')} | {p.get('Sembol')} ({p.get('Yön')}) x{p.get('Miktar')} @ {p.get('Giriş Fiyatı')}": str(p.get("ID"))
            for p in open_positions
        }
        k1, k2, k3 = st.columns([2.5, 1.2, 1.3])
        selected_open_lbl = k1.selectbox("Açık Pozisyon Seç", options=list(open_labels.keys()), key="close_pos_select")
        chosen_pos_id = open_labels[selected_open_lbl]
        chosen_pos_obj = next((p for p in open_positions if str(p.get("ID")) == chosen_pos_id), None)
        pos_sym = str(chosen_pos_obj.get("Sembol", "")) if chosen_pos_obj else ""
        default_exit = price_map.get(pos_sym) or safe_float(chosen_pos_obj.get("Giriş Fiyatı") if chosen_pos_obj else 1.0, 1.0)

        exit_val = k2.number_input(
            "Çıkış Fiyatı",
            min_value=0.0001,
            value=max(float(default_exit), 0.0001),
            step=0.01,
            format="%.6f",
            key="close_pos_exit_px",
        )
        if k3.button("Seçili Pozisyonu Kapat", width="stretch"):
            ok_c, msg_c = close_open_position_by_id(chosen_pos_id, float(exit_val), now_ist)
            if ok_c:
                st.success(msg_c)
                st.rerun()
            else:
                st.error(msg_c)


def run_dashboard() -> None:
    st.set_page_config(
        page_title="Birleşik Günlük Screener, Fitil & Portföy Neticeleri",
        layout="wide",
    )
    st.title("Birleşik Günlük Screener, Fitil & Portföy Neticeleri")

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    today_csv_name = today_report_filename(now_ist)
    crypto_03_ok = is_crypto_0300_window_ready(now_ist)
    sheets_ok = sheets_enabled()
    lock_info = load_daily_lock(today_str)
    locked_cnt = len(lock_info.get("entries", {})) if isinstance(lock_info.get("entries"), dict) else 0
    mkt_badges = " | ".join(
        f"{g}: {'AÇIK' if is_market_open_for_group(g, now_ist) else 'KAPALI'}"
        for g in GROUPS
    )
    st.caption(
        f"TSİ: {now_ist.strftime('%Y-%m-%d %H:%M:%S')} | {mkt_badges} | "
        f"03:00 TSİ Kripto Kapanış/Açılış: {'HAZIR' if crypto_03_ok else 'BEKLENİYOR'} | "
        f"Google Sheets: {'AKTİF' if sheets_ok else 'YEREL JSON'} | "
        f"Bugünkü Kilitli Kayıt: {locked_cnt}"
    )

    with st.sidebar:
        st.header("1. Piyasa Grupları")
        selected_groups = st.multiselect(
            "Grup Seç",
            options=list(GROUPS.keys()),
            default=list(GROUPS.keys()),
        )

        st.header("2. Piyasa, Sinyal & R/R Filtresi")
        market_filter = st.multiselect(
            "Piyasa Durumu Filtresi",
            options=["AÇIK", "KAPALI"],
            default=["AÇIK"],
        )
        action_filter = st.multiselect(
            "Hareket Filtresi",
            options=["AL", "SAT", "BEKLE", "-"],
            default=["AL", "SAT"],
        )
        min_rr = st.slider("Minimum R/R", 0.0, 5.0, 1.70, 0.05)

        st.header("3. Günlük Rapor & Canlı Fitil")
        auto_close_enabled = st.toggle("Otomatik TP/SL Fitil Kapatma", value=True)

        if st.button("Günlük Raporu Üret / Güncelle (CSV)", width="stretch"):
            with st.spinner("Günlük rapor hesaplanıyor (tek seferlik günlük kilit aktif)..."):
                df_new, out_csv = run_daily_screener(
                    selected_groups=selected_groups or list(GROUPS.keys()),
                    save_files=True,
                )
            cached_fetch_chart_ohlc.clear()
            cached_load_sheets_archive_df.clear()
            fetch_live_ohlc_for_symbols.clear()
            st.success(f"Günlük rapor kaydedildi: {out_csv.name if out_csv else '-'} ({len(df_new)} satır)")
            st.rerun()

        sheets_archive_df = cached_load_sheets_archive_df()
        saved_files = list_saved_reports()
        archive_options = get_available_archive_options(saved_files, sheets_archive_df)

        def _format_archive_option(opt: str) -> str:
            if opt.startswith(SHEETS_ARCHIVE_PREFIX):
                day_str = opt.removeprefix(SHEETS_ARCHIVE_PREFIX)
                return f"{day_str} (Google Sheets Arşiv)"
            return opt

        archive_choice = st.selectbox(
            "Kayıtlı Günlük CSV / Sheets Arşivi",
            options=archive_options,
            format_func=_format_archive_option,
        )

        is_sheets_archive = bool(archive_choice and archive_choice.startswith(SHEETS_ARCHIVE_PREFIX))
        is_today_selected = bool(archive_choice) and (not is_sheets_archive) and is_today_report_file(archive_choice, now_ist)

        if st.button(
            "Canlı Fiyat & Fitil Kontrolü Yap",
            width="stretch",
            disabled=not is_today_selected,
            help=f"Yalnızca bugünün dosyasında ({today_csv_name}) çalışır.",
        ):
            try:
                with st.spinner("Canlı fiyat ve TP/SL fitilleri kontrol ediliyor..."):
                    update_live_wicks_in_csv(REPORT_DIR / archive_choice, now_ist)
                cached_fetch_chart_ohlc.clear()
                cached_load_sheets_archive_df.clear()
                fetch_live_ohlc_for_symbols.clear()
                st.success(f"Fitil ve son fiyat sütunları güncellendi: {archive_choice}")
                st.rerun()
            except ValueError as err:
                st.warning(str(err))

        if archive_choice and not is_today_selected:
            st.caption(
                f"Geçmiş tarihli arşiv seçili ({_format_archive_option(archive_choice)}). "
                f"Fitil güncellemesi yalnızca `{today_csv_name}` dosyasında aktif olur."
            )

        st.header("4. Portföy Büyüklük Ayarı")
        initial_capital = st.number_input(
            "Başlangıç Portföy Büyüklüğü",
            min_value=100.0,
            value=10000.0,
            step=500.0,
            format="%.2f",
        )

    if not archive_choice:
        st.warning("Yerel raporlar/ klasöründe veya Google Sheets arşivinde henüz kayıt bulunamadı. Soldan 'Günlük Raporu Üret / Güncelle (CSV)' butonuna basın.")
        return

    if is_sheets_archive:
        selected_day = archive_choice.removeprefix(SHEETS_ARCHIVE_PREFIX)
        day_col = "Rapor Günü" if "Rapor Günü" in sheets_archive_df.columns else "Tarih"
        df_screen = sheets_archive_df[
            sheets_archive_df[day_col].astype(str).str.strip() == selected_day
        ].copy()
        active_label = f"{selected_day} (Google Sheets: screener_arsiv)"
    else:
        active_csv_path = REPORT_DIR / archive_choice
        df_screen = pd.read_csv(active_csv_path)
        active_label = active_csv_path.name

    if "Piyasa Durumu" in df_screen.columns and "Piyasa" not in df_screen.columns:
        df_screen = df_screen.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Grup" in df_screen.columns:
        df_screen["Grup"] = df_screen["Grup"].astype(str).map(normalize_group)
        df_screen["Piyasa"] = np.where(
            df_screen["Grup"].map(lambda g: is_market_open_for_group(g, now_ist)),
            "AÇIK",
            "KAPALI",
        )
        if selected_groups:
            norm_sel = [normalize_group(g) for g in selected_groups]
            df_screen = df_screen[df_screen["Grup"].isin(norm_sel)]

    if df_screen.empty:
        st.info("Seçili kriterlere uygun kayıt bulunamadı.")
        return

    for num_col in ("Açılış", "Son", "Giriş", "TP", "SL", "R/R", "Pivot", "MOR Üst", "MOR Alt", "5DPR Üst", "5DPR Alt"):
        if num_col in df_screen.columns:
            df_screen[num_col] = df_screen[num_col].map(lambda v: safe_float(v, default=np.nan))

    csv_price_map: dict[str, float] = {}
    if "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        for s_val, p_val in zip(df_screen["Sembol"], df_screen["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p) and num_p > 0:
                csv_price_map[str(s_val).strip().upper()] = num_p

    positions = load_portfolio_records()
    open_syms = tuple(
        sorted({
            str(p.get("Sembol", "")).strip().upper()
            for p in positions
            if normalize_status(p.get("Durum")) == "AÇIK" and p.get("Sembol")
        })
    )
    open_ohlc_map = fetch_live_ohlc_for_symbols(open_syms) if open_syms else {}

    if auto_close_enabled and any(normalize_status(p.get("Durum")) == "AÇIK" for p in positions):
        positions, closed_events, price_map = evaluate_and_autoclose_positions(
            positions=positions,
            ohlc_map=open_ohlc_map,
            csv_price_map=csv_price_map,
            now_ist=now_ist,
        )
        if closed_events:
            st.warning("Fitil (High/Low) teması nedeniyle otomatik kapatılan pozisyonlar:")
            for ev in closed_events:
                st.write(f"• {ev}")
    else:
        price_map = dict(csv_price_map)
        for sym, df_s in open_ohlc_map.items():
            if not df_s.empty:
                price_map[sym] = float(df_s["Close"].iloc[-1])

    rr_num = pd.to_numeric(df_screen["R/R"], errors="coerce") if "R/R" in df_screen.columns else pd.Series(dtype=float)
    open_cnt = int((df_screen["Piyasa"] == "AÇIK").sum()) if "Piyasa" in df_screen.columns else len(df_screen)
    closed_mkt_cnt = int((df_screen["Piyasa"] == "KAPALI").sum()) if "Piyasa" in df_screen.columns else 0

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Toplam Satır", len(df_screen))
    m2.metric("Açık Piyasa", open_cnt)
    m3.metric("Kapalı Piyasa", closed_mkt_cnt)
    m4.metric("Aktif AL / SAT", f"{int((df_screen['Hareket'] == 'AL').sum())} / {int((df_screen['Hareket'] == 'SAT').sum())}")
    m5.metric(f"R/R ≥ {min_rr:.2f}", int((rr_num >= min_rr).sum()) if not rr_num.empty else 0)

    # Görüntüleme filtresi (yalnızca ekranda gösterilecek satırları süzer; CSV ve hesaplara dokunmaz)
    filtered = df_screen.copy()
    if "Piyasa" in filtered.columns:
        filtered = filtered[filtered["Piyasa"].isin(market_filter)]
    if "Hareket" in filtered.columns:
        filtered = filtered[filtered["Hareket"].isin(action_filter)]
    if "R/R" in filtered.columns:
        rr_f = pd.to_numeric(filtered["R/R"], errors="coerce")
        filtered = filtered[rr_f >= min_rr]

    st.subheader(f"Günlük Screener Raporu ({active_label})")
    st.dataframe(filtered, width="stretch", hide_index=True)

    chart_syms = sorted(filtered["Sembol"].dropna().astype(str).unique().tolist()) if "Sembol" in filtered.columns else []
    ohlc_lookup = cached_fetch_chart_ohlc(tuple(chart_syms), period="40d") if chart_syms else {}

    if chart_syms:
        selected_sym = st.selectbox("Grafik İnceleme", chart_syms, key="grafik_secili_sembol")
        row = filtered[filtered["Sembol"] == selected_sym].iloc[0]
        hist = ohlc_lookup.get(selected_sym, pd.DataFrame()).tail(40)
        if not hist.empty:
            fig = go.Figure(
                data=[
                    go.Candlestick(
                        x=hist.index,
                        open=hist["Open"],
                        high=hist["High"],
                        low=hist["Low"],
                        close=hist["Close"],
                        name=selected_sym,
                    )
                ]
            )
            last_dt = hist.index[-1]
            prev_dt = hist.index[-2] if len(hist) > 1 else last_dt
            bar_step = last_dt - prev_dt
            right_pad = last_dt + (bar_step * 9)

            all_lines = [
                ("Açılış", row.get("Açılış"), "#0891b2"),
                ("Giriş", row.get("Giriş"), "#2563eb"),
                ("TP", row.get("TP"), "#16a34a"),
                ("SL", row.get("SL"), "#dc2626"),
                ("Pivot", row.get("Pivot"), "#ea580c"),
                ("MOR Üst", row.get("MOR Üst"), "#7c3aed"),
                ("MOR Alt", row.get("MOR Alt"), "#7c3aed"),
            ]
            for _, val, col in all_lines:
                y_val = safe_float(val, default=np.nan)
                if np.isnan(y_val):
                    continue
                fig.add_shape(
                    type="line",
                    x0=hist.index[0],
                    x1=last_dt,
                    y0=y_val,
                    y1=y_val,
                    line=dict(color=col, width=1.4, dash="dash"),
                )

            key_annots: list[tuple[str, float, str]] = []
            for label_txt, val, col in [
                ("Giriş", row.get("Giriş"), "#2563eb"),
                ("SL", row.get("SL"), "#dc2626"),
                ("TP", row.get("TP"), "#16a34a"),
            ]:
                y_val = safe_float(val, default=np.nan)
                if not np.isnan(y_val):
                    key_annots.append((label_txt, y_val, col))

            y_min = float(hist["Low"].min())
            y_max = float(hist["High"].max())
            for label_txt, raw_y, disp_y, col in compute_non_overlapping_y(key_annots, y_min, y_max):
                fig.add_annotation(
                    x=last_dt + (bar_step * 0.4),
                    y=disp_y,
                    text=f"{label_txt}: {raw_y:.4f}",
                    showarrow=False,
                    xanchor="left",
                    yanchor="middle",
                    font=dict(size=12, color=col),
                )

            fig.update_layout(
                height=500,
                xaxis_rangeslider_visible=False,
                xaxis=dict(range=[hist.index[0] - bar_step, right_pad]),
                title=f"{selected_sym} ({row.get('Grup', '')}) — {row.get('Hareket', '')} | R/R: {row.get('R/R', '-')}",
                margin=dict(r=140),
            )
            st.plotly_chart(fig, width="stretch")

    render_position_management_section(df_screen, filtered, price_map, now_ist)

    st.divider()
    st.subheader("AL / SAT İşlem Neticeleri ve Portföy Büyüklüğü / Değişimi")

    positions = load_portfolio_records()
    trades_df = build_trade_results_df(positions, price_map)

    if trades_df.empty:
        st.info("Henüz kaydedilmiş AL / SAT işlemi bulunmuyor.")
    else:
        st.markdown("#### İşlem Bazlı Neticeler (Satır Satır)")
        st.dataframe(trades_df, width="stretch", hide_index=True)

    render_portfolio_summary_cards(trades_df, initial_capital)


def cli_main() -> None:
    parser = argparse.ArgumentParser(description="Birleşik Günlük Screener ve Fitil Güncelleyici")
    parser.add_argument("--run-once", action="store_true", help="Tek seferlik günlük rapor üret ve kaydet")
    parser.add_argument("--live-wicks", action="store_true", help="Bugünün günlük CSV'sinde canlı fiyat ve TP/SL fitil sütunlarını güncelle")
    parser.add_argument("--date", type=str, default=None, help="Rapor tarihi (YYYY-MM-DD)")
    args = parser.parse_args()

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    date_str = args.date or today_str

    if args.live_wicks:
        if date_str != today_str:
            print(f"Uyarı: --live-wicks yalnızca bugünün tarihli dosyasında ({today_str}) çalıştırılabilir.")
            return
        csv_path = REPORT_DIR / f"screener_{today_str}.csv"
        if not csv_path.exists():
            _, csv_path = run_daily_screener(save_files=True, target_date_str=today_str)
        if csv_path and csv_path.exists():
            df_w = update_live_wicks_in_csv(csv_path, now_ist)
            print(f"Fitil güncellendi: {csv_path} ({len(df_w)} satır)")
        return

    df_res, out_csv = run_daily_screener(save_files=True, target_date_str=date_str)
    print(f"Rapor: {out_csv} | Toplam satır: {len(df_res)}")
    if not df_res.empty and "Piyasa" in df_res.columns:
        print("Piyasa durumu:", df_res["Piyasa"].value_counts().to_dict())
    if not df_res.empty and "Hareket" in df_res.columns:
        print("Hareket dağılımı:", df_res["Hareket"].value_counts().to_dict())


if __name__ == "__main__":
    if any(arg in sys.argv for arg in ("--run-once", "--live-wicks", "--date")):
        cli_main()
    else:
        run_dashboard()
=======
from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta
import html
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

from sheets_sync import (
    read_daily_lock_from_sheet,
    read_portfolio_from_sheet,
    read_screener_archive_from_sheet,
    sheets_enabled,
    write_daily_lock_to_sheet,
    write_portfolio_to_sheet,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("screener_birlesik")


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timezone
        return timezone(timedelta(hours=3))


IST = get_ist_tz()
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
PORTFOLIO_FILE = REPORT_DIR / "portfoy_test.json"
CRYPTO_ROLLOVER_TIME = time(3, 0)
SHEETS_ARCHIVE_PREFIX = "sheets_arsiv:"

GROUPS: dict[str, list[str]] = {
    "Kripto": [
        "BTC-USD", "ETH-USD", "BNB-USD",
        "BCH-USD", "NEAR-USD", "LTC-USD", "AVAX-USD",
        "TON-USD", "ZRX-USD", "PAXG-USD", "HBAR-USD", "SHIB-USD", "CRO-USD",
    ],
    "ABD": [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA",
        "BRK-B", "AVGO", "LLY", "JPM", "V", "MA", "COST", "HD",
        "PG", "JNJ", "ABBV", "BAC", "XOM", "CRM", "NFLX", "AMD",
        "ORCL", "TMO", "MRK", "PEP", "WMT", "ADBE", "ACN",
    ],
    "BIST 30": [
        "AEFES.IS", "AKBNK.IS", "ASELS.IS", "ASTOR.IS", "BIMAS.IS",
        "EKGYO.IS", "ENKAI.IS", "EREGL.IS", "FROTO.IS", "GARAN.IS",
        "GUBRF.IS", "ISCTR.IS", "KCHOL.IS", "KRDMD.IS", "MGROS.IS",
        "PETKM.IS", "PGSUS.IS", "SAHOL.IS", "SASA.IS", "SISE.IS",
        "TAVHL.IS", "TCELL.IS", "THYAO.IS", "TOASO.IS", "TTKOM.IS",
        "TUPRS.IS", "VAKBN.IS", "YKBNK.IS",
    ],
    "Emtia": [
        "GC=F", "SI=F", "CL=F", "BZ=F", "NG=F",
        "HG=F", "PL=F", "PA=F", "ZC=F", "ZW=F",
    ],
    "Endeksler": [
        "^GSPC", "^GDAXI", "^FTSE", "^FCHI", "^N225",
        "^HSI", "^KS11", "^BSESN", "^GSPTSE", "XU100.IS",
    ],
}

# (tz_name, open_time, close_time, always_active)
SESSION_SCHEDULE: dict[str, tuple[str, time, time | None, bool]] = {
    "Kripto": ("Europe/Istanbul", CRYPTO_ROLLOVER_TIME, None, True),
    "ABD": ("America/New_York", time(9, 30), time(16, 0), False),
    "BIST 30": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
    "Emtia": ("America/New_York", time(9, 0), time(17, 0), False),
    "Endeksler": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
}


def atomic_write_text(target_path: Path, content: str, encoding: str = "utf-8") -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target_path.parent), prefix=".tmp_")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(content)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def safe_float(val, default: float = 0.0) -> float:
    if val is None or isinstance(val, (bool, np.bool_)):
        return default
    if isinstance(val, (int, float, np.number)):
        num = float(val)
        return default if (np.isnan(num) or np.isinf(num)) else num

    s = str(val).strip()
    if not s or s == "-":
        return default

    s = s.replace(" ", "").replace("\u00a0", "")
    for unit in ("TRY", "USD", "PUAN", "$", "₺"):
        s = s.replace(unit, "")
    s = s.strip()

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")

    try:
        num = float(s)
        return default if (np.isnan(num) or np.isinf(num)) else num
    except (TypeError, ValueError):
        return default


def normalize_group(grp: str) -> str:
    g = str(grp or "").strip()
    return "ABD" if g == "ABD Hisseleri" else g


def normalize_side(side: object) -> str:
    s = str(side or "").strip().upper()
    if s in ("AL", "LONG", "BUY"):
        return "AL"
    if s in ("SAT", "SHORT", "SELL"):
        return "SAT"
    return "AL"


def normalize_status(status: object) -> str:
    st_val = str(status or "").strip().upper()
    if st_val in ("AÇIK", "ACIK", "OPEN"):
        return "AÇIK"
    if st_val in ("KAPALI", "CLOSED", "CLOSE"):
        return "KAPALI"
    return "AÇIK"


def detect_currency(sym: str, grp: str = "") -> str:
    s = str(sym or "").upper()
    g = normalize_group(grp)
    if s.endswith(".IS") or "BIST" in g.upper():
        return "TRY"
    if g == "Endeksler" or s.startswith("^"):
        return "PUAN"
    return "USD"


def format_instrument_name(sym: str) -> str:
    s = str(sym or "").strip().upper()
    if s.endswith("-USD"):
        return s[:-4]
    if s.endswith(".IS"):
        return s[:-3]
    return s


def today_report_filename(now_ist: datetime | None = None) -> str:
    dt = (now_ist or datetime.now(IST)).astimezone(IST)
    return f"screener_{dt.strftime('%Y-%m-%d')}.csv"


def is_today_report_file(filename_or_path: str | Path, now_ist: datetime | None = None) -> bool:
    return Path(filename_or_path).name == today_report_filename(now_ist)


def is_crypto_0300_window_ready(now_ist: datetime | None = None) -> bool:
    dt = (now_ist or datetime.now(IST)).astimezone(IST)
    return dt.time() >= CRYPTO_ROLLOVER_TIME


def is_market_open_for_group(group: str, now_ist: datetime | None = None) -> bool:
    """
    Kripto 7/24 AÇIK kabul edilir.
    Diğer gruplar hafta sonu kapalıdır ve kendi seans saatlerine göre AÇIK/KAPALI döner.
    """
    grp = normalize_group(group)
    tz_name, open_t, close_t, always_active = SESSION_SCHEDULE.get(
        grp, ("Europe/Istanbul", time(10, 0), time(18, 10), False)
    )
    if always_active:
        return True

    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    now_local = current_ist.astimezone(ZoneInfo(tz_name))
    if now_local.weekday() >= 5:
        return False

    open_local = now_local.replace(
        hour=open_t.hour, minute=open_t.minute, second=0, microsecond=0
    )
    if close_t is not None:
        close_local = now_local.replace(
            hour=close_t.hour, minute=close_t.minute, second=0, microsecond=0
        )
        return open_local <= now_local <= close_local

    return now_local >= open_local


def is_symbol_market_open(sym: str, grp: str = "", now_ist: datetime | None = None) -> tuple[bool, str]:
    g_norm = normalize_group(grp)
    if not g_norm:
        s_up = str(sym or "").strip().upper()
        for g_name, syms in GROUPS.items():
            if s_up in [x.upper() for x in syms]:
                g_norm = normalize_group(g_name)
                break
    if not g_norm:
        s_up = str(sym or "").strip().upper()
        if s_up.endswith("-USD"):
            g_norm = "Kripto"
        elif s_up.endswith(".IS"):
            g_norm = "BIST 30"
        elif s_up.endswith("=F"):
            g_norm = "Emtia"
        elif s_up.startswith("^"):
            g_norm = "Endeksler"
        else:
            g_norm = "ABD"

    return is_market_open_for_group(g_norm, now_ist), g_norm


def lock_file_for_date(date_str: str) -> Path:
    cleaned = str(date_str or "").strip()
    if not cleaned:
        raise ValueError("Kilit dosyası için tarih boş olamaz.")
    safe_date = "".join(c for c in cleaned if c.isalnum() or c == "-")
    if not safe_date:
        raise ValueError(f"Geçersiz tarih değeri: {date_str!r}")
    return REPORT_DIR / f"karar_kilidi_{safe_date}.json"


def _load_local_daily_lock(date_str: str) -> dict[str, dict]:
    p = lock_file_for_date(date_str)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return dict(data["entries"])
        if isinstance(data, dict):
            return dict(data)
        return {}
    except Exception as exc:
        logger.warning("Yerel günlük kilit okunamadı (%s): %s", p.name, exc)
        return {}


def load_daily_lock(date_str: str) -> dict[str, object]:
    local_entries = _load_local_daily_lock(date_str)
    if sheets_enabled():
        try:
            sheet_entries = read_daily_lock_from_sheet(date_str)
            merged = dict(local_entries)
            merged.update(sheet_entries)
            return {"single_run_day": date_str, "entries": merged}
        except Exception as exc:
            logger.warning("Google Sheets günlük kilit okunamadı (%s), yerel kilit kullanılıyor: %s", date_str, exc)
    return {"single_run_day": date_str, "entries": local_entries}


def save_daily_lock(date_str: str, lock_bundle: dict[str, object]) -> None:
    entries = lock_bundle.get("entries", {})
    payload = {
        "single_run_day": date_str,
        "locked_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
        "entries": entries,
    }
    atomic_write_text(
        lock_file_for_date(date_str),
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if sheets_enabled() and isinstance(entries, dict):
        try:
            write_daily_lock_to_sheet(date_str, entries)
        except Exception as exc:
            logger.warning("Google Sheets günlük kilit yazılamadı (%s): %s", date_str, exc)


def fetch_daily_batch(symbols: list[str], period: str = "65d") -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    unique_syms = list(dict.fromkeys([s for s in symbols if s]))
    if not unique_syms:
        return result

    try:
        raw = yf.download(
            tickers=unique_syms,
            period=period,
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.error("Toplu günlük veri indirilemedi: %s", exc)
        return result

    if raw is None or raw.empty:
        return result

    if not isinstance(raw.columns, pd.MultiIndex):
        sym = unique_syms[0]
        df = raw.dropna(subset=["High", "Low", "Close"]).copy()
        if len(df) >= 5:
            df.index = pd.to_datetime(df.index)
            result[sym] = df
        return result

    lvl0 = set(raw.columns.get_level_values(0))
    for sym in unique_syms:
        if sym not in lvl0:
            continue
        try:
            df = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
            if len(df) >= 5:
                df.index = pd.to_datetime(df.index)
                result[sym] = df
        except Exception as exc:
            logger.debug("Sembol ayrıştırılamadı (%s): %s", sym, exc)
    return result


@st.cache_data(ttl=180, show_spinner=False)
def fetch_live_ohlc_for_symbols(symbols_tuple: tuple[str, ...]) -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    symbols = list(dict.fromkeys([s for s in symbols_tuple if s]))
    if not symbols:
        return result

    try:
        raw = yf.download(
            tickers=symbols,
            period="15d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Açık pozisyonlar için günlük fitil verisi alınamadı: %s", exc)
        return result

    if raw is None or raw.empty:
        return result

    if not isinstance(raw.columns, pd.MultiIndex):
        sym = symbols[0]
        df_s = raw.dropna(subset=["High", "Low", "Close"]).copy()
        if not df_s.empty:
            df_s.index = pd.to_datetime(df_s.index).tz_localize(None)
            result[sym] = df_s
        return result

    lvl0 = set(raw.columns.get_level_values(0))
    for sym in symbols:
        if sym not in lvl0:
            continue
        try:
            df_s = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
            if not df_s.empty:
                df_s.index = pd.to_datetime(df_s.index).tz_localize(None)
                result[sym] = df_s
        except Exception:
            continue

    return result


def fetch_crypto_03_opens_batch(
    crypto_syms: list[str],
    now_ist: datetime,
) -> dict[str, float]:
    opens_map: dict[str, float] = {}
    unique_syms = list(dict.fromkeys([s for s in crypto_syms if s]))
    if not unique_syms:
        return opens_map

    current_ist = now_ist.astimezone(IST)
    target_day = current_ist.date()
    if current_ist.time() < CRYPTO_ROLLOVER_TIME:
        target_day = target_day - timedelta(days=1)

    try:
        intra = yf.download(
            tickers=unique_syms,
            period="5d",
            interval="1h",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Kripto 03:00 saatlik verisi toplu çekilemedi: %s", exc)
        return opens_map

    if intra is None or intra.empty:
        return opens_map

    def _extract_03(df_sub: pd.DataFrame) -> float | None:
        df_clean = df_sub.dropna(subset=["Open"])
        if df_clean.empty:
            return None
        idx = pd.to_datetime(df_clean.index)
        idx_ist = idx.tz_localize("UTC").tz_convert(IST) if idx.tz is None else idx.tz_convert(IST)
        mask_day_03 = (idx_ist.date == target_day) & (idx_ist.hour == CRYPTO_ROLLOVER_TIME.hour)
        matched = df_clean[mask_day_03]
        if matched.empty:
            matched = df_clean[idx_ist.hour == CRYPTO_ROLLOVER_TIME.hour]
        target = matched if not matched.empty else df_clean
        val = safe_float(target["Open"].iloc[0], default=0.0)
        return val if val > 0 else None

    if not isinstance(intra.columns, pd.MultiIndex):
        px = _extract_03(intra)
        if px is not None:
            opens_map[unique_syms[0]] = px
        return opens_map

    lvl0 = set(intra.columns.get_level_values(0))
    for sym in unique_syms:
        if sym not in lvl0:
            continue
        try:
            px = _extract_03(intra[sym])
            if px is not None:
                opens_map[sym] = px
        except Exception as exc:
            logger.debug("Kripto 03:00 bar ayrıştırma hatası (%s): %s", sym, exc)

    return opens_map


def evaluate_symbol_with_single_daily_lock(
    group: str,
    sym: str,
    df: pd.DataFrame,
    run_date_str: str,
    now_ist: datetime,
    entries: dict[str, dict],
    crypto_03_open: float | None = None,
    allow_new_lock: bool = True,
) -> dict | None:
    grp = normalize_group(group)
    market_status = "AÇIK" if is_market_open_for_group(grp, now_ist) else "KAPALI"

    if df is None or len(df) < 5:
        return None

    last_5 = df.iloc[-5:]
    h5 = float(last_5["High"].max())
    l5 = float(last_5["Low"].min())
    last_close = float(df["Close"].iloc[-1])
    as_of_date = df.index[-1].strftime("%Y-%m-%d")

    if grp == "Kripto" and crypto_03_open is not None and crypto_03_open > 0:
        open_px = crypto_03_open
    else:
        open_px = (
            float(df["Open"].iloc[-1])
            if "Open" in df.columns and pd.notna(df["Open"].iloc[-1])
            else last_close
        )

    single_day_key = f"SINGLE_DAY|{run_date_str}|{grp}|{sym}"
    legacy_key = f"{run_date_str}|{grp}|{sym}|{as_of_date}"

    locked: dict | None = entries.get(single_day_key) or entries.get(legacy_key)
    if locked is None:
        if not allow_new_lock:
            return None

        pivot = (h5 + l5 + open_px) / 3.0
        mid = (h5 + l5) / 2.0
        diff = mid - pivot

        dpr_5_high = (pivot - diff) if open_px > pivot else mid
        dpr_5_low = (pivot - diff) if open_px < pivot else mid

        last_dt = df.index[-1]
        cur_month_df = df[
            (df.index.year == last_dt.year) & (df.index.month == last_dt.month)
        ]
        mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else df.iloc[-1]
        mor_high = float(mor_base["High"])
        mor_low = float(mor_base["Low"])

        if open_px > mor_high:
            trend, trend_score = "YÜKSELİŞ", 10
        elif open_px < mor_low:
            trend, trend_score = "DÜŞÜŞ", -1
        else:
            trend, trend_score = "NÖTR", 0

        if open_px > dpr_5_high:
            signal, sig_score = "AL", 10
        elif open_px < dpr_5_low:
            signal, sig_score = "SAT", -1
        else:
            signal, sig_score = "NÖTR", 0

        r1 = (2.0 * pivot) - l5
        s1 = (2.0 * pivot) - h5
        ara_destek = (pivot + s1) / 2.0
        ara_direnc = (pivot + r1) / 2.0

        direction = signal if signal in ("AL", "SAT") else ("SAT" if trend == "DÜŞÜŞ" else "AL")
        if direction == "AL":
            entry = dpr_5_high
            tp = r1
            sl = ara_destek
            risk = entry - sl
            reward = tp - entry
        else:
            entry = dpr_5_low
            tp = s1
            sl = ara_direnc
            risk = sl - entry
            reward = entry - tp

        rr = float(reward / risk) if risk > 0 else 0.0
        if rr > 2.51:
            quality = "MÜKEMMEL"
        elif rr > 1.50:
            quality = "İDEAL"
        else:
            quality = "İŞLEM YAPMA"

        product = trend_score * sig_score
        if product > 10:
            action = "AL"
        elif product == 1:
            action = "SAT"
        else:
            action = "BEKLE"

        locked = {
            "Kilit Modu": "TEK_SEFERLIK_GUNLUK",
            "Kilit Zamanı TSİ": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "Tarih": as_of_date,
            "Açılış": round(open_px, 6),
            "Trend": trend,
            "Sinyal": signal,
            "Hareket": action,
            "Giriş": round(entry, 6),
            "TP": round(tp, 6),
            "SL": round(sl, 6),
            "R/R": round(rr, 2),
            "Kalite": quality,
            "Pivot": round(pivot, 6),
            "MOR Üst": round(mor_high, 6),
            "MOR Alt": round(mor_low, 6),
            "5DPR Üst": round(dpr_5_high, 6),
            "5DPR Alt": round(dpr_5_low, 6),
        }
        entries[single_day_key] = locked

    return {
        "Grup": grp,
        "Sembol": sym,
        "Para Birimi": detect_currency(sym, grp),
        "Tarih": locked["Tarih"],
        "Piyasa": market_status,
        "Açılış": locked["Açılış"],
        "Son": round(last_close, 6),
        "Trend": locked["Trend"],
        "Sinyal": locked["Sinyal"],
        "Hareket": locked["Hareket"],
        "Giriş": locked["Giriş"],
        "TP": locked["TP"],
        "SL": locked["SL"],
        "R/R": locked["R/R"],
        "Kalite": locked["Kalite"],
        "Pivot": locked["Pivot"],
        "MOR Üst": locked["MOR Üst"],
        "MOR Alt": locked["MOR Alt"],
        "5DPR Üst": locked["5DPR Üst"],
        "5DPR Alt": locked["5DPR Alt"],
        "Kilit Modu": locked.get("Kilit Modu", "TEK_SEFERLIK_GUNLUK"),
        "Rapor Günü": run_date_str,
    }


def run_daily_screener(
    selected_groups: list[str] | None = None,
    save_files: bool = True,
    target_date_str: str | None = None,
) -> tuple[pd.DataFrame, Path | None]:
    now_ist = datetime.now(IST)
    run_date_str = target_date_str or now_ist.strftime("%Y-%m-%d")
    groups_to_run = list(
        dict.fromkeys([normalize_group(g) for g in (selected_groups or list(GROUPS.keys()))])
    )

    lock_bundle = load_daily_lock(run_date_str)
    entries: dict[str, dict] = lock_bundle["entries"]  # type: ignore[assignment]
    prev_entry_count = len(entries)

    crypto_03_ready = is_crypto_0300_window_ready(now_ist)
    crypto_03_map: dict[str, float] = {}
    if "Kripto" in groups_to_run and crypto_03_ready:
        crypto_03_map = fetch_crypto_03_opens_batch(GROUPS.get("Kripto", []), now_ist)

    all_rows: list[dict] = []
    for grp in groups_to_run:
        if grp == "Kripto" and not crypto_03_ready:
            logger.warning(
                "Kripto 03:00 TSİ kapanış/açılış sınırı henüz oluşmadı (%s); yeni günlük kilit atlanıyor.",
                now_ist.strftime("%H:%M"),
            )
        allow_new = True if grp != "Kripto" else crypto_03_ready

        syms = GROUPS.get(grp, [])
        ohlc_map = fetch_daily_batch(syms)
        for sym in syms:
            rec = evaluate_symbol_with_single_daily_lock(
                group=grp,
                sym=sym,
                df=ohlc_map.get(sym, pd.DataFrame()),
                run_date_str=run_date_str,
                now_ist=now_ist,
                entries=entries,
                crypto_03_open=crypto_03_map.get(sym) if grp == "Kripto" else None,
                allow_new_lock=allow_new,
            )
            if rec is not None:
                all_rows.append(rec)

    if len(entries) != prev_entry_count:
        save_daily_lock(run_date_str, {"single_run_day": run_date_str, "entries": entries})

    df_out = pd.DataFrame(all_rows)
    saved_csv: Path | None = None

    if save_files and not df_out.empty:
        csv_path = REPORT_DIR / f"screener_{run_date_str}.csv"
        if csv_path.exists():
            try:
                old_df = pd.read_csv(csv_path)
                if not old_df.empty and "Sembol" in old_df.columns:
                    new_syms = set(df_out["Sembol"].tolist())
                    kept_old = old_df[~old_df["Sembol"].isin(new_syms)]
                    if not kept_old.empty:
                        df_out = pd.concat([kept_old, df_out], ignore_index=True)
            except Exception as exc:
                logger.warning("Mevcut CSV birleştirilemedi (%s): %s", csv_path.name, exc)

        atomic_write_text(csv_path, df_out.to_csv(index=False), encoding="utf-8-sig")
        saved_csv = csv_path
        try:
            xlsx_path = REPORT_DIR / f"screener_{run_date_str}.xlsx"
            df_out.to_excel(xlsx_path, index=False)
        except Exception as exc:
            logger.debug("XLSX yazılamadı: %s", exc)

    return df_out, saved_csv


def update_live_wicks_in_csv(csv_path: Path, now_ist: datetime | None = None) -> pd.DataFrame:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    if not is_today_report_file(csv_path, current_ist):
        raise ValueError(
            f"Canlı fitil güncellemesi yalnızca bugünün dosyasında ({today_report_filename(current_ist)}) yapılabilir; "
            f"geçmiş tarihli dosya korunur: {csv_path.name}"
        )

    df = pd.read_csv(csv_path)
    if df.empty or "Sembol" not in df.columns:
        return df

    if "Piyasa Durumu" in df.columns and "Piyasa" not in df.columns:
        df = df.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Piyasa" not in df.columns:
        df["Piyasa"] = "AÇIK"

    for col, default_val in [
        ("Gün Yüksek", "-"),
        ("Gün Düşük", "-"),
        ("Fitil Durumu", "-"),
        ("Son Güncelleme TSİ", "-"),
    ]:
        if col not in df.columns:
            df[col] = default_val

    df["Grup"] = df["Grup"].astype(str).map(normalize_group)
    open_mask = df["Grup"].map(lambda g: is_market_open_for_group(g, current_ist))
    df["Piyasa"] = np.where(open_mask, "AÇIK", "KAPALI")
    df["Son Güncelleme TSİ"] = current_ist.strftime("%H:%M")

    for num_col in ("Gün Yüksek", "Gün Düşük"):
        if num_col in df.columns:
            df[num_col] = pd.to_numeric(
                df[num_col].replace("-", np.nan),
                errors="coerce",
            ).astype("float64")

    open_syms = sorted(set(df.loc[open_mask, "Sembol"].dropna().astype(str).tolist()))
    if not open_syms:
        atomic_write_text(csv_path, df.to_csv(index=False), encoding="utf-8-sig")
        return df

    ohlc_map = fetch_daily_batch(open_syms, period="10d")
    latest_bars: dict[str, tuple[float, float, float]] = {}
    for sym, hist in ohlc_map.items():
        if hist is not None and not hist.empty:
            latest_bars[sym] = (
                float(hist["High"].iloc[-1]),
                float(hist["Low"].iloc[-1]),
                float(hist["Close"].iloc[-1]),
            )

    for idx in df.index[open_mask]:
        sym = str(df.at[idx, "Sembol"])
        bar = latest_bars.get(sym)
        if bar is None:
            continue
        b_high, b_low, b_close = bar
        df.at[idx, "Son"] = round(b_close, 6)
        df.at[idx, "Gün Yüksek"] = round(b_high, 6)
        df.at[idx, "Gün Düşük"] = round(b_low, 6)

        side = str(df.at[idx, "Hareket"]).upper()
        tp = safe_float(df.at[idx, "TP"], 0.0)
        sl = safe_float(df.at[idx, "SL"], 0.0)
        entry = safe_float(df.at[idx, "Giriş"], 0.0)

        wick_status = "BEKLEMEDE"
        if side == "AL":
            if sl > 0 and b_low <= sl:
                wick_status = "SL GÖRÜLDÜ"
            elif tp > 0 and b_high >= tp:
                wick_status = "TP GÖRÜLDÜ"
            elif entry > 0 and b_high >= entry:
                wick_status = "GİRİŞ GÖRÜLDÜ"
        elif side == "SAT":
            if sl > 0 and b_high >= sl:
                wick_status = "SL GÖRÜLDÜ"
            elif tp > 0 and b_low <= tp:
                wick_status = "TP GÖRÜLDÜ"
            elif entry > 0 and b_low <= entry:
                wick_status = "GİRİŞ GÖRÜLDÜ"

        df.at[idx, "Fitil Durumu"] = wick_status

    atomic_write_text(csv_path, df.to_csv(index=False), encoding="utf-8-sig")
    return df


def _filter_valid_portfolio_items(raw_items: list[dict]) -> list[dict]:
    valid_records: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("Sembol", "")).strip().upper()
        qty = safe_float(item.get("Miktar"), 0.0)
        entry = safe_float(item.get("Giriş Fiyatı"), 0.0)
        if not sym or qty <= 0 or entry <= 0:
            continue
        cleaned = dict(item)
        cleaned["Sembol"] = sym
        cleaned["Grup"] = normalize_group(str(cleaned.get("Grup", "")))
        cleaned["Para Birimi"] = str(
            cleaned.get("Para Birimi") or detect_currency(cleaned["Sembol"], cleaned["Grup"])
        ).strip()
        cleaned["Enstrüman"] = str(
            cleaned.get("Enstrüman") or format_instrument_name(cleaned["Sembol"])
        ).strip()
        cleaned["Yön"] = normalize_side(cleaned.get("Yön"))
        cleaned["Durum"] = normalize_status(cleaned.get("Durum"))
        cleaned["Miktar"] = qty
        cleaned["Giriş Fiyatı"] = round(entry, 6)
        cleaned["TP"] = round(safe_float(cleaned.get("TP"), 0.0), 6)
        cleaned["SL"] = round(safe_float(cleaned.get("SL"), 0.0), 6)
        cleaned["Gerçekleşen K/Z"] = round(safe_float(cleaned.get("Gerçekleşen K/Z"), 0.0), 6)
        exit_px = cleaned.get("Çıkış Fiyatı")
        cleaned["Çıkış Fiyatı"] = None if exit_px in ("", None) else round(safe_float(exit_px, 0.0), 6)
        if cleaned.get("Kapanış Tipi") == "":
            cleaned["Kapanış Tipi"] = None
        if cleaned.get("Çıkış Zamanı") == "":
            cleaned["Çıkış Zamanı"] = None
        valid_records.append(cleaned)
    return valid_records


def _load_local_portfolio_records() -> list[dict]:
    if not PORTFOLIO_FILE.exists():
        return []
    try:
        data = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return _filter_valid_portfolio_items(data)
    except Exception as exc:
        logger.warning("Yerel portföy dosyası okunamadı: %s", exc)
        return []


def load_portfolio_records() -> list[dict]:
    if sheets_enabled():
        try:
            sheet_records = read_portfolio_from_sheet()
            return _filter_valid_portfolio_items(sheet_records)
        except Exception as exc:
            logger.warning("Google Sheets portföy okunamadı, yerel JSON kullanılıyor: %s", exc)
    return _load_local_portfolio_records()


def save_portfolio_records(positions: list[dict]) -> None:
    normalized = _filter_valid_portfolio_items(positions)
    atomic_write_text(
        PORTFOLIO_FILE,
        json.dumps(normalized, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if sheets_enabled():
        try:
            write_portfolio_to_sheet(normalized)
        except Exception as exc:
            logger.warning("Google Sheets portföy yazılamadı: %s", exc)


def calc_position_pnl(pos: dict, exit_or_current_price: float | None) -> float | None:
    if exit_or_current_price is None:
        return None
    qty = safe_float(pos.get("Miktar"), 0.0)
    entry = safe_float(pos.get("Giriş Fiyatı"), 0.0)
    side = normalize_side(pos.get("Yön"))
    return (
        (exit_or_current_price - entry) * qty
        if side == "AL"
        else (entry - exit_or_current_price) * qty
    )


def evaluate_and_autoclose_positions(
    positions: list[dict],
    ohlc_map: dict[str, pd.DataFrame],
    csv_price_map: dict[str, float],
    now_ist: datetime | None = None,
) -> tuple[list[dict], list[str], dict[str, float]]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    live_price_map = dict(csv_price_map)
    for sym, df_s in ohlc_map.items():
        if df_s is not None and not df_s.empty:
            live_price_map[sym] = float(df_s["Close"].iloc[-1])

    closed_events: list[str] = []
    changed = False
    now_str = current_ist.strftime("%Y-%m-%d %H:%M")

    for pos in positions:
        if normalize_status(pos.get("Durum")) != "AÇIK":
            continue

        sym = str(pos.get("Sembol", "")).strip().upper()
        side = normalize_side(pos.get("Yön"))
        tp = safe_float(pos.get("TP"), 0.0)
        sl = safe_float(pos.get("SL"), 0.0)
        grp = normalize_group(str(pos.get("Grup", "")))
        pos["Grup"] = grp
        ccy = str(pos.get("Para Birimi") or detect_currency(sym, grp))
        label = str(pos.get("Enstrüman") or format_instrument_name(sym))

        open_ts_raw = str(pos.get("Açılış Zamanı", ""))[:10]
        try:
            open_date = pd.to_datetime(open_ts_raw).normalize()
        except Exception:
            open_date = None

        df_s = ohlc_map.get(sym)
        bars_to_check = pd.DataFrame()
        if df_s is not None and not df_s.empty:
            if open_date is not None:
                bars_to_check = df_s[df_s.index.normalize() >= open_date]
            if bars_to_check.empty:
                bars_to_check = df_s.tail(1)

        hit_reason: str | None = None
        exit_px: float | None = None

        if not bars_to_check.empty:
            for _, bar in bars_to_check.iterrows():
                b_high = safe_float(bar.get("High"), 0.0)
                b_low = safe_float(bar.get("Low"), 0.0)
                if side == "AL":
                    if sl > 0 and b_low > 0 and b_low <= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_high > 0 and b_high >= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                        break
                else:
                    if sl > 0 and b_high > 0 and b_high >= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_low > 0 and b_low <= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                        break

        if hit_reason is None and sym in live_price_map:
            last_px = safe_float(live_price_map[sym], 0.0)
            if last_px > 0:
                if side == "AL":
                    if sl > 0 and last_px <= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                    elif tp > 0 and last_px >= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                else:
                    if sl > 0 and last_px >= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                    elif tp > 0 and last_px <= tp:
                        hit_reason, exit_px = "OTO-TP", tp

        if hit_reason is not None and exit_px is not None:
            realized = calc_position_pnl(pos, exit_px) or 0.0
            pos["Durum"] = "KAPALI"
            pos["Kapanış Tipi"] = hit_reason
            pos["Çıkış Zamanı"] = now_str
            pos["Çıkış Fiyatı"] = round(float(exit_px), 6)
            pos["Gerçekleşen K/Z"] = round(float(realized), 6)
            changed = True
            closed_events.append(
                f"{label} ({sym} - {side}) [{hit_reason}] @ {exit_px:.4f} -> K/Z: {realized:+.4f} {ccy}"
            )

    if changed:
        save_portfolio_records(positions)

    return positions, closed_events, live_price_map


def get_screener_signal_direction(df_screen: pd.DataFrame, sym: str) -> str | None:
    """Tarama tablosundaki Hareket değerine göre izin verilen yönü ('AL' veya 'SAT') döner."""
    if df_screen is None or df_screen.empty or "Sembol" not in df_screen.columns or "Hareket" not in df_screen.columns:
        return None
    sym_clean = str(sym or "").strip().upper()
    matched = df_screen[df_screen["Sembol"].astype(str).str.strip().str.upper() == sym_clean]
    if matched.empty:
        return None
    hareket = str(matched.iloc[0].get("Hareket", "")).strip().upper()
    return hareket if hareket in ("AL", "SAT") else None


def open_new_position(
    sym: str,
    qty: float,
    entry_px: float,
    tp_px: float = 0.0,
    sl_px: float = 0.0,
    grp: str = "",
    df_screen: pd.DataFrame | None = None,
    note: str = "Streamlit arayüzünden açıldı",
    now_ist: datetime | None = None,
) -> tuple[bool, str]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    sym_clean = str(sym or "").strip().upper()
    if not sym_clean:
        return False, "Geçerli bir sembol seçin."
    if qty <= 0 or entry_px <= 0:
        return False, "Miktar ve giriş fiyatı sıfırdan büyük olmalıdır."

    signal_side = get_screener_signal_direction(df_screen, sym_clean) if df_screen is not None else None
    if signal_side not in ("AL", "SAT"):
        return False, f"{sym_clean} için tarama sonucunda aktif AL (Long) veya SAT (Short) sinyali bulunmuyor."

    mkt_open, resolved_grp = is_symbol_market_open(sym_clean, grp, current_ist)
    if not mkt_open:
        return False, f"{resolved_grp} piyasası şu an KAPALI olduğu için {sym_clean} pozisyonu açılamaz."

    ccy = detect_currency(sym_clean, resolved_grp)
    positions = load_portfolio_records()
    pos_id = f"POS-{current_ist.strftime('%Y%m%d-%H%M%S')}-{sym_clean}"
    positions.append({
        "ID": pos_id,
        "Açılış Zamanı": current_ist.strftime("%Y-%m-%d %H:%M"),
        "Kaynak Rapor": "screener_birlesik",
        "Grup": resolved_grp,
        "Enstrüman": format_instrument_name(sym_clean),
        "Para Birimi": ccy,
        "Sembol": sym_clean,
        "Yön": signal_side,
        "Miktar": float(qty),
        "Giriş Fiyatı": round(float(entry_px), 6),
        "TP": round(float(tp_px), 6),
        "SL": round(float(sl_px), 6),
        "Durum": "AÇIK",
        "Kapanış Tipi": None,
        "Çıkış Zamanı": None,
        "Çıkış Fiyatı": None,
        "Gerçekleşen K/Z": 0.0,
        "Not": note,
    })
    save_portfolio_records(positions)
    side_label = "Long (AL)" if signal_side == "AL" else "Short (SAT)"
    return True, f"Pozisyon açıldı: {pos_id} ({sym_clean}, {side_label}, {qty:g} @ {entry_px:.4f} {ccy})"


def close_open_position_by_id(
    pos_id: str,
    exit_px: float,
    now_ist: datetime | None = None,
) -> tuple[bool, str]:
    current_ist = (now_ist or datetime.now(IST)).astimezone(IST)
    if exit_px <= 0:
        return False, "Çıkış fiyatı sıfırdan büyük olmalıdır."

    positions = load_portfolio_records()
    for pos in positions:
        if str(pos.get("ID", "")) == pos_id and normalize_status(pos.get("Durum")) == "AÇIK":
            qty = safe_float(pos.get("Miktar"), 0.0)
            entry = safe_float(pos.get("Giriş Fiyatı"), 0.0)
            side = normalize_side(pos.get("Yön"))
            ccy = str(pos.get("Para Birimi") or detect_currency(str(pos.get("Sembol", "")), str(pos.get("Grup", ""))))
            realized = (exit_px - entry) * qty if side == "AL" else (entry - exit_px) * qty
            pos["Durum"] = "KAPALI"
            pos["Kapanış Tipi"] = "MANUEL"
            pos["Çıkış Zamanı"] = current_ist.strftime("%Y-%m-%d %H:%M")
            pos["Çıkış Fiyatı"] = round(float(exit_px), 6)
            pos["Gerçekleşen K/Z"] = round(float(realized), 6)
            save_portfolio_records(positions)
            return True, f"Pozisyon kapatıldı: {pos_id} @ {exit_px:.4f} | K/Z: {realized:+.4f} {ccy}"

    return False, f"Açık pozisyon bulunamadı: {pos_id}"


def build_trade_results_df(
    positions: list[dict],
    price_map: dict[str, float],
) -> pd.DataFrame:
    rows: list[dict] = []
    for p in positions:
        sym = str(p.get("Sembol", "-"))
        grp = normalize_group(str(p.get("Grup", "")))
        side = normalize_side(p.get("Yön"))
        qty = safe_float(p.get("Miktar"), 0.0)
        entry = safe_float(p.get("Giriş Fiyatı"), 0.0)
        tp = safe_float(p.get("TP"), 0.0)
        sl = safe_float(p.get("SL"), 0.0)
        status = normalize_status(p.get("Durum"))
        ccy = str(p.get("Para Birimi") or detect_currency(sym, grp))

        risk_per_unit = (
            max(0.0, entry - sl) if side == "AL" else max(0.0, sl - entry)
        ) if sl > 0 else 0.0
        total_risk = risk_per_unit * qty

        if status == "KAPALI":
            exit_px = safe_float(p.get("Çıkış Fiyatı"), entry)
            net_pnl = safe_float(p.get("Gerçekleşen K/Z"), 0.0)
            if net_pnl > 0:
                outcome = "KÂR (TP/ÇIKIŞ)"
            elif net_pnl < 0:
                outcome = "ZARAR (SL/ÇIKIŞ)"
            else:
                outcome = "BAŞABAŞ"
        else:
            cur_px = price_map.get(sym)
            exit_px = float(cur_px) if cur_px is not None else entry
            if cur_px is not None:
                raw_u = (cur_px - entry) * qty if side == "AL" else (entry - cur_px) * qty
                net_pnl = float(raw_u)
                outcome = "AÇIK KÂRDA" if net_pnl > 0 else ("AÇIK ZARARDA" if net_pnl < 0 else "AÇIK")
            else:
                net_pnl = 0.0
                outcome = "AÇIK"

        net_r = round(net_pnl / total_risk, 2) if total_risk > 0 else 0.0
        rows.append({
            "ID": str(p.get("ID", "-")),
            "Açılış": str(p.get("Açılış Zamanı", "-")),
            "Grup": grp,
            "Sembol": sym,
            "Yön": side,
            "Miktar": qty,
            "Giriş": round(entry, 6),
            "TP": round(tp, 6),
            "SL": round(sl, 6),
            "Çıkış / Son": round(exit_px, 6),
            "Durum": status,
            "Kapanış Tipi": str(p.get("Kapanış Tipi") or "-"),
            "Netice": outcome,
            "Net K/Z": round(net_pnl, 4),
            "Para Birimi": ccy,
            "Net R": net_r,
        })
    return pd.DataFrame(rows)


def list_saved_reports() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


@st.cache_data(ttl=300, show_spinner=False)
def cached_load_sheets_archive_df() -> pd.DataFrame:
    if not sheets_enabled():
        return pd.DataFrame()
    try:
        rows = read_screener_archive_from_sheet("screener_arsiv")
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception as exc:
        logger.warning("Google Sheets screener_arsiv okunamadı: %s", exc)
        return pd.DataFrame()


def get_available_archive_options(local_files: list[Path], sheets_df: pd.DataFrame) -> list[str]:
    options: list[str] = [f.name for f in local_files]
    if sheets_df is not None and not sheets_df.empty:
        day_col = "Rapor Günü" if "Rapor Günü" in sheets_df.columns else ("Tarih" if "Tarih" in sheets_df.columns else None)
        if day_col:
            days = sorted(
                {str(d).strip() for d in sheets_df[day_col].dropna().tolist() if str(d).strip()},
                reverse=True,
            )
            local_names = set(options)
            for d in days:
                csv_like = f"screener_{d}.csv"
                if csv_like not in local_names:
                    options.append(f"{SHEETS_ARCHIVE_PREFIX}{d}")
    return options


@st.cache_data(ttl=300, show_spinner=False)
def cached_fetch_chart_ohlc(symbols_tuple: tuple[str, ...], period: str = "40d") -> dict[str, pd.DataFrame]:
    return fetch_daily_batch(list(symbols_tuple), period=period)


def compute_non_overlapping_y(
    levels: list[tuple[str, float, str]],
    y_min: float,
    y_max: float,
) -> list[tuple[str, float, float, str]]:
    if not levels:
        return []
    span = max(y_max - y_min, 1e-6)
    min_gap = span * 0.045
    sorted_lvls = sorted(levels, key=lambda x: x[1])
    placed: list[tuple[str, float, float, str]] = []
    last_y = -float("inf")
    for label_txt, raw_y, col in sorted_lvls:
        disp_y = max(raw_y, last_y + min_gap)
        placed.append((label_txt, raw_y, disp_y, col))
        last_y = disp_y
    return placed


def render_portfolio_summary_cards(
    trades_df: pd.DataFrame,
    initial_capital: float,
) -> None:
    st.markdown(
        """
        <style>
            .summary-ccy-title {
                font-size: 13px;
                font-weight: 600;
                opacity: 0.85;
                margin: 14px 0 6px 0;
            }
            .summary-grid {
                display: grid;
                grid-template-columns: repeat(5, minmax(0, 1fr));
                gap: 12px;
                margin-bottom: 10px;
            }
            @media (max-width: 1100px) {
                .summary-grid {
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                }
            }
            .summary-card {
                background: var(--secondary-background-color, rgba(148, 163, 184, 0.10));
                color: var(--text-color, inherit);
                border: 1px solid rgba(148, 163, 184, 0.25);
                border-radius: 10px;
                padding: 12px 14px;
            }
            .summary-label {
                font-size: 12px;
                font-weight: 500;
                opacity: 0.72;
                margin-bottom: 6px;
            }
            .summary-value {
                font-size: 18px;
                font-weight: 600;
                line-height: 1.25;
                font-variant-numeric: tabular-nums;
                word-break: break-word;
            }
            .summary-sub {
                font-size: 12px;
                font-weight: 500;
                margin-top: 4px;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )

    currencies = ["USD"]
    if not trades_df.empty and "Para Birimi" in trades_df.columns:
        present = [c for c in ["USD", "TRY", "PUAN"] if c in set(trades_df["Para Birimi"].tolist())]
        if present:
            currencies = present

    for ccy in currencies:
        if trades_df.empty:
            realized_pnl = 0.0
            unrealized_pnl = 0.0
        else:
            sub = trades_df[trades_df["Para Birimi"] == ccy]
            realized_pnl = float(
                pd.to_numeric(sub[sub["Durum"] == "KAPALI"]["Net K/Z"], errors="coerce").sum()
            )
            unrealized_pnl = float(
                pd.to_numeric(sub[sub["Durum"] == "AÇIK"]["Net K/Z"], errors="coerce").sum()
            )

        total_change = realized_pnl + unrealized_pnl
        current_portfolio_size = initial_capital + total_change
        change_pct = (total_change / initial_capital * 100.0) if initial_capital > 0 else 0.0

        realized_color = "#16a34a" if realized_pnl >= 0 else "#dc2626"
        unrealized_color = "#16a34a" if unrealized_pnl >= 0 else "#dc2626"
        total_color = "#16a34a" if total_change >= 0 else "#dc2626"
        safe_ccy = html.escape(ccy)

        st.markdown(
            f"""
            <div class="summary-ccy-title">Para Birimi: {safe_ccy}</div>
            <div class="summary-grid">
                <div class="summary-card">
                    <div class="summary-label">Başlangıç Büyüklüğü ({safe_ccy})</div>
                    <div class="summary-value">{initial_capital:,.2f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Gerçekleşen K/Z ({safe_ccy})</div>
                    <div class="summary-value" style="color:{realized_color};">{realized_pnl:+,.4f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Açık Tahmini K/Z ({safe_ccy})</div>
                    <div class="summary-value" style="color:{unrealized_color};">{unrealized_pnl:+,.4f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Güncel Portföy ({safe_ccy})</div>
                    <div class="summary-value">{current_portfolio_size:,.2f}</div>
                </div>
                <div class="summary-card">
                    <div class="summary-label">Net Değişim ({safe_ccy})</div>
                    <div class="summary-value" style="color:{total_color};">{total_change:+,.2f}</div>
                    <div class="summary-sub" style="color:{total_color};">({change_pct:+.2f}%)</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_position_management_section(
    df_screen: pd.DataFrame,
    filtered_df: pd.DataFrame,
    price_map: dict[str, float],
    now_ist: datetime,
) -> None:
    st.divider()
    st.subheader("Pozisyon Aç & Kapat (Tarama Yönüne Göre Otomatik)")

    candidate_pool = filtered_df if not filtered_df.empty else df_screen
    sym_options = (
        sorted(candidate_pool["Sembol"].dropna().astype(str).str.strip().str.upper().unique().tolist())
        if (not candidate_pool.empty and "Sembol" in candidate_pool.columns)
        else []
    )

    if not sym_options:
        st.info("Pozisyon açmak için uygun enstrüman bulunamadı.")
        return

    default_sym = st.session_state.get("grafik_secili_sembol")
    if default_sym not in sym_options:
        default_sym = sym_options[0]

    chosen_sym = st.selectbox(
        "İşlem Açılacak Enstrüman",
        options=sym_options,
        index=sym_options.index(default_sym),
        key="pos_open_sym_select",
    )

    row_match = (
        df_screen[df_screen["Sembol"].astype(str).str.strip().str.upper() == chosen_sym]
        if (not df_screen.empty and "Sembol" in df_screen.columns)
        else pd.DataFrame()
    )
    row_data = row_match.iloc[0] if not row_match.empty else None

    hint_grp = normalize_group(str(row_data.get("Grup", ""))) if row_data is not None else ""
    mkt_open, resolved_grp = is_symbol_market_open(chosen_sym, hint_grp, now_ist)
    ccy = detect_currency(chosen_sym, resolved_grp)

    signal_side = get_screener_signal_direction(df_screen, chosen_sym)
    has_valid_signal = signal_side in ("AL", "SAT")
    side_text = "Long (AL)" if signal_side == "AL" else ("Short (SAT)" if signal_side == "SAT" else "Sinyal Yok")

    default_entry = safe_float(row_data.get("Giriş"), 0.0) if row_data is not None else 0.0
    if default_entry <= 0:
        default_entry = safe_float(row_data.get("Son"), 1.0) if row_data is not None else 1.0
    default_entry = max(default_entry, 0.0001)

    default_tp = max(safe_float(row_data.get("TP"), 0.0), 0.0) if row_data is not None else 0.0
    default_sl = max(safe_float(row_data.get("SL"), 0.0), 0.0) if row_data is not None else 0.0

    st.caption(
        f"Grup: **{resolved_grp}** | Piyasa: **{'AÇIK' if mkt_open else 'KAPALI'}** | "
        f"Tarama Yönü: **{side_text}** | Para Birimi: **{ccy}**"
    )
    if not mkt_open:
        st.warning(f"{resolved_grp} piyasası şu an KAPALI olduğu için {chosen_sym} için pozisyon açılamaz.")
    elif not has_valid_signal:
        st.info(f"{chosen_sym} için tarama sonucu işlem yönü (Long/Short) üretmediği için pozisyon açılamaz.")

    can_open = bool(mkt_open and has_valid_signal)

    with st.form(key="open_position_form", clear_on_submit=False):
        c1, c2, c3, c4 = st.columns(4)
        qty_val = c1.number_input(
            "Miktar",
            min_value=0.0001,
            value=1.0,
            step=0.1,
            format="%.4f",
        )
        entry_val = c2.number_input(
            f"Giriş Fiyatı ({ccy})",
            min_value=0.0001,
            value=float(default_entry),
            step=0.01,
            format="%.6f",
        )
        tp_val = c3.number_input(
            f"TP ({ccy})",
            min_value=0.0,
            value=float(default_tp),
            step=0.01,
            format="%.6f",
        )
        sl_val = c4.number_input(
            f"SL ({ccy})",
            min_value=0.0,
            value=float(default_sl),
            step=0.01,
            format="%.6f",
        )

        submit_label = f"{side_text} Pozisyon Aç" if has_valid_signal else "Pozisyon Açılamaz"
        submitted = st.form_submit_button(
            submit_label,
            type="primary",
            disabled=not can_open,
            width="stretch",
        )
        if submitted:
            ok, msg = open_new_position(
                sym=chosen_sym,
                qty=float(qty_val),
                entry_px=float(entry_val),
                tp_px=float(tp_val),
                sl_px=float(sl_val),
                grp=resolved_grp,
                df_screen=df_screen,
                now_ist=now_ist,
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    positions = load_portfolio_records()
    open_positions = [p for p in positions if normalize_status(p.get("Durum")) == "AÇIK"]
    if open_positions:
        st.markdown("#### Açık Pozisyonu Manuel Kapat")
        open_labels = {
            f"{p.get('ID')} | {p.get('Sembol')} ({p.get('Yön')}) x{p.get('Miktar')} @ {p.get('Giriş Fiyatı')}": str(p.get("ID"))
            for p in open_positions
        }
        k1, k2, k3 = st.columns([2.5, 1.2, 1.3])
        selected_open_lbl = k1.selectbox("Açık Pozisyon Seç", options=list(open_labels.keys()), key="close_pos_select")
        chosen_pos_id = open_labels[selected_open_lbl]
        chosen_pos_obj = next((p for p in open_positions if str(p.get("ID")) == chosen_pos_id), None)
        pos_sym = str(chosen_pos_obj.get("Sembol", "")) if chosen_pos_obj else ""
        default_exit = price_map.get(pos_sym) or safe_float(chosen_pos_obj.get("Giriş Fiyatı") if chosen_pos_obj else 1.0, 1.0)

        exit_val = k2.number_input(
            "Çıkış Fiyatı",
            min_value=0.0001,
            value=max(float(default_exit), 0.0001),
            step=0.01,
            format="%.6f",
            key="close_pos_exit_px",
        )
        if k3.button("Seçili Pozisyonu Kapat", width="stretch"):
            ok_c, msg_c = close_open_position_by_id(chosen_pos_id, float(exit_val), now_ist)
            if ok_c:
                st.success(msg_c)
                st.rerun()
            else:
                st.error(msg_c)


def run_dashboard() -> None:
    st.set_page_config(
        page_title="Birleşik Günlük Screener, Fitil & Portföy Neticeleri",
        layout="wide",
    )
    st.title("Birleşik Günlük Screener, Fitil & Portföy Neticeleri")

    now_ist = datetime.now(IST)
    today_csv_name = today_report_filename(now_ist)
    crypto_03_ok = is_crypto_0300_window_ready(now_ist)
    sheets_ok = sheets_enabled()
    mkt_badges = " | ".join(
        f"{g}: {'AÇIK' if is_market_open_for_group(g, now_ist) else 'KAPALI'}"
        for g in GROUPS
    )
    st.caption(
        f"TSİ: {now_ist.strftime('%Y-%m-%d %H:%M:%S')} | {mkt_badges} | "
        f"03:00 TSİ Kripto Kapanış/Açılış: {'HAZIR' if crypto_03_ok else 'BEKLENİYOR'} | "
        f"Google Sheets: {'AKTİF' if sheets_ok else 'YEREL JSON'}"
    )

    with st.sidebar:
        st.header("1. Piyasa Grupları")
        selected_groups = st.multiselect(
            "Grup Seç",
            options=list(GROUPS.keys()),
            default=list(GROUPS.keys()),
        )

        st.header("2. Piyasa, Sinyal & R/R Filtresi")
        market_filter = st.multiselect(
            "Piyasa Durumu Filtresi",
            options=["AÇIK", "KAPALI"],
            default=["AÇIK"],
        )
        action_filter = st.multiselect(
            "Hareket Filtresi",
            options=["AL", "SAT", "BEKLE", "-"],
            default=["AL", "SAT"],
        )
        min_rr = st.slider("Minimum R/R", 0.0, 5.0, 1.70, 0.05)

        st.header("3. Günlük Rapor & Canlı Fitil")
        auto_close_enabled = st.toggle("Otomatik TP/SL Fitil Kapatma", value=True)

        if st.button("Günlük Raporu Üret / Güncelle (CSV)", width="stretch"):
            with st.spinner("Günlük rapor hesaplanıyor (tek seferlik günlük kilit aktif)..."):
                df_new, out_csv = run_daily_screener(
                    selected_groups=selected_groups or list(GROUPS.keys()),
                    save_files=True,
                )
            cached_fetch_chart_ohlc.clear()
            cached_load_sheets_archive_df.clear()
            fetch_live_ohlc_for_symbols.clear()
            st.success(f"Günlük rapor kaydedildi: {out_csv.name if out_csv else '-'} ({len(df_new)} satır)")
            st.rerun()

        sheets_archive_df = cached_load_sheets_archive_df()
        saved_files = list_saved_reports()
        archive_options = get_available_archive_options(saved_files, sheets_archive_df)

        def _format_archive_option(opt: str) -> str:
            if opt.startswith(SHEETS_ARCHIVE_PREFIX):
                day_str = opt.removeprefix(SHEETS_ARCHIVE_PREFIX)
                return f"{day_str} (Google Sheets Arşiv)"
            return opt

        archive_choice = st.selectbox(
            "Kayıtlı Günlük CSV / Sheets Arşivi",
            options=archive_options,
            format_func=_format_archive_option,
        )

        is_sheets_archive = bool(archive_choice and archive_choice.startswith(SHEETS_ARCHIVE_PREFIX))
        is_today_selected = bool(archive_choice) and (not is_sheets_archive) and is_today_report_file(archive_choice, now_ist)

        if st.button(
            "Canlı Fiyat & Fitil Kontrolü Yap",
            width="stretch",
            disabled=not is_today_selected,
            help=f"Yalnızca bugünün dosyasında ({today_csv_name}) çalışır.",
        ):
            try:
                with st.spinner("Canlı fiyat ve TP/SL fitilleri kontrol ediliyor..."):
                    update_live_wicks_in_csv(REPORT_DIR / archive_choice, now_ist)
                cached_fetch_chart_ohlc.clear()
                cached_load_sheets_archive_df.clear()
                fetch_live_ohlc_for_symbols.clear()
                st.success(f"Fitil ve son fiyat sütunları güncellendi: {archive_choice}")
                st.rerun()
            except ValueError as err:
                st.warning(str(err))

        if archive_choice and not is_today_selected:
            st.caption(
                f"Geçmiş tarihli arşiv seçili ({_format_archive_option(archive_choice)}). "
                f"Fitil güncellemesi yalnızca `{today_csv_name}` dosyasında aktif olur."
            )

        st.header("4. Portföy Büyüklük Ayarı")
        initial_capital = st.number_input(
            "Başlangıç Portföy Büyüklüğü",
            min_value=100.0,
            value=10000.0,
            step=500.0,
            format="%.2f",
        )

    if not archive_choice:
        st.warning("Yerel raporlar/ klasöründe veya Google Sheets arşivinde henüz kayıt bulunamadı. Soldan 'Günlük Raporu Üret / Güncelle (CSV)' butonuna basın.")
        return

    if is_sheets_archive:
        selected_day = archive_choice.removeprefix(SHEETS_ARCHIVE_PREFIX)
        day_col = "Rapor Günü" if "Rapor Günü" in sheets_archive_df.columns else "Tarih"
        df_screen = sheets_archive_df[
            sheets_archive_df[day_col].astype(str).str.strip() == selected_day
        ].copy()
        active_label = f"{selected_day} (Google Sheets: screener_arsiv)"
    else:
        active_csv_path = REPORT_DIR / archive_choice
        df_screen = pd.read_csv(active_csv_path)
        active_label = active_csv_path.name

    if "Piyasa Durumu" in df_screen.columns and "Piyasa" not in df_screen.columns:
        df_screen = df_screen.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Grup" in df_screen.columns:
        df_screen["Grup"] = df_screen["Grup"].astype(str).map(normalize_group)
        df_screen["Piyasa"] = np.where(
            df_screen["Grup"].map(lambda g: is_market_open_for_group(g, now_ist)),
            "AÇIK",
            "KAPALI",
        )
        if selected_groups:
            norm_sel = [normalize_group(g) for g in selected_groups]
            df_screen = df_screen[df_screen["Grup"].isin(norm_sel)]

    if df_screen.empty:
        st.info("Seçili kriterlere uygun kayıt bulunamadı.")
        return

    for num_col in ("Açılış", "Son", "Giriş", "TP", "SL", "R/R", "Pivot", "MOR Üst", "MOR Alt", "5DPR Üst", "5DPR Alt"):
        if num_col in df_screen.columns:
            df_screen[num_col] = df_screen[num_col].map(lambda v: safe_float(v, default=np.nan))

    csv_price_map: dict[str, float] = {}
    if "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        for s_val, p_val in zip(df_screen["Sembol"], df_screen["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p) and num_p > 0:
                csv_price_map[str(s_val).strip().upper()] = num_p

    positions = load_portfolio_records()
    open_syms = tuple(
        sorted({
            str(p.get("Sembol", "")).strip().upper()
            for p in positions
            if normalize_status(p.get("Durum")) == "AÇIK" and p.get("Sembol")
        })
    )
    open_ohlc_map = fetch_live_ohlc_for_symbols(open_syms) if open_syms else {}

    if auto_close_enabled and any(normalize_status(p.get("Durum")) == "AÇIK" for p in positions):
        positions, closed_events, price_map = evaluate_and_autoclose_positions(
            positions=positions,
            ohlc_map=open_ohlc_map,
            csv_price_map=csv_price_map,
            now_ist=now_ist,
        )
        if closed_events:
            st.warning("Fitil (High/Low) teması nedeniyle otomatik kapatılan pozisyonlar:")
            for ev in closed_events:
                st.write(f"• {ev}")
    else:
        price_map = dict(csv_price_map)
        for sym, df_s in open_ohlc_map.items():
            if not df_s.empty:
                price_map[sym] = float(df_s["Close"].iloc[-1])

    rr_num = pd.to_numeric(df_screen["R/R"], errors="coerce") if "R/R" in df_screen.columns else pd.Series(dtype=float)
    open_cnt = int((df_screen["Piyasa"] == "AÇIK").sum()) if "Piyasa" in df_screen.columns else len(df_screen)
    closed_mkt_cnt = int((df_screen["Piyasa"] == "KAPALI").sum()) if "Piyasa" in df_screen.columns else 0

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Toplam Satır", len(df_screen))
    m2.metric("Açık Piyasa", open_cnt)
    m3.metric("Kapalı Piyasa", closed_mkt_cnt)
    m4.metric("Aktif AL / SAT", f"{int((df_screen['Hareket'] == 'AL').sum())} / {int((df_screen['Hareket'] == 'SAT').sum())}")
    m5.metric(f"R/R ≥ {min_rr:.2f}", int((rr_num >= min_rr).sum()) if not rr_num.empty else 0)

    # Görüntüleme filtresi (yalnızca ekranda gösterilecek satırları süzer; CSV ve hesaplara dokunmaz)
    filtered = df_screen.copy()
    if "Piyasa" in filtered.columns:
        filtered = filtered[filtered["Piyasa"].isin(market_filter)]
    if "Hareket" in filtered.columns:
        filtered = filtered[filtered["Hareket"].isin(action_filter)]
    if "R/R" in filtered.columns:
        rr_f = pd.to_numeric(filtered["R/R"], errors="coerce")
        filtered = filtered[rr_f >= min_rr]

    st.subheader(f"Günlük Screener Raporu ({active_label})")
    st.dataframe(filtered, width="stretch", hide_index=True)

    chart_syms = sorted(filtered["Sembol"].dropna().astype(str).unique().tolist()) if "Sembol" in filtered.columns else []
    ohlc_lookup = cached_fetch_chart_ohlc(tuple(chart_syms), period="40d") if chart_syms else {}

    if chart_syms:
        selected_sym = st.selectbox("Grafik İnceleme", chart_syms, key="grafik_secili_sembol")
        row = filtered[filtered["Sembol"] == selected_sym].iloc[0]
        hist = ohlc_lookup.get(selected_sym, pd.DataFrame()).tail(40)
        if not hist.empty:
            fig = go.Figure(
                data=[
                    go.Candlestick(
                        x=hist.index,
                        open=hist["Open"],
                        high=hist["High"],
                        low=hist["Low"],
                        close=hist["Close"],
                        name=selected_sym,
                    )
                ]
            )
            last_dt = hist.index[-1]
            prev_dt = hist.index[-2] if len(hist) > 1 else last_dt
            bar_step = last_dt - prev_dt
            right_pad = last_dt + (bar_step * 9)

            all_lines = [
                ("Açılış", row.get("Açılış"), "#0891b2"),
                ("Giriş", row.get("Giriş"), "#2563eb"),
                ("TP", row.get("TP"), "#16a34a"),
                ("SL", row.get("SL"), "#dc2626"),
                ("Pivot", row.get("Pivot"), "#ea580c"),
                ("MOR Üst", row.get("MOR Üst"), "#7c3aed"),
                ("MOR Alt", row.get("MOR Alt"), "#7c3aed"),
            ]
            for _, val, col in all_lines:
                y_val = safe_float(val, default=np.nan)
                if np.isnan(y_val):
                    continue
                fig.add_shape(
                    type="line",
                    x0=hist.index[0],
                    x1=last_dt,
                    y0=y_val,
                    y1=y_val,
                    line=dict(color=col, width=1.4, dash="dash"),
                )

            key_annots: list[tuple[str, float, str]] = []
            for label_txt, val, col in [
                ("Giriş", row.get("Giriş"), "#2563eb"),
                ("SL", row.get("SL"), "#dc2626"),
                ("TP", row.get("TP"), "#16a34a"),
            ]:
                y_val = safe_float(val, default=np.nan)
                if not np.isnan(y_val):
                    key_annots.append((label_txt, y_val, col))

            y_min = float(hist["Low"].min())
            y_max = float(hist["High"].max())
            for label_txt, raw_y, disp_y, col in compute_non_overlapping_y(key_annots, y_min, y_max):
                fig.add_annotation(
                    x=last_dt + (bar_step * 0.4),
                    y=disp_y,
                    text=f"{label_txt}: {raw_y:.4f}",
                    showarrow=False,
                    xanchor="left",
                    yanchor="middle",
                    font=dict(size=12, color=col),
                )

            fig.update_layout(
                height=500,
                xaxis_rangeslider_visible=False,
                xaxis=dict(range=[hist.index[0] - bar_step, right_pad]),
                title=f"{selected_sym} ({row.get('Grup', '')}) — {row.get('Hareket', '')} | R/R: {row.get('R/R', '-')}",
                margin=dict(r=140),
            )
            st.plotly_chart(fig, width="stretch")

    render_position_management_section(df_screen, filtered, price_map, now_ist)

    st.divider()
    st.subheader("AL / SAT İşlem Neticeleri ve Portföy Büyüklüğü / Değişimi")

    positions = load_portfolio_records()
    trades_df = build_trade_results_df(positions, price_map)

    if trades_df.empty:
        st.info("Henüz kaydedilmiş AL / SAT işlemi bulunmuyor.")
    else:
        st.markdown("#### İşlem Bazlı Neticeler (Satır Satır)")
        st.dataframe(trades_df, width="stretch", hide_index=True)

    render_portfolio_summary_cards(trades_df, initial_capital)


def cli_main() -> None:
    parser = argparse.ArgumentParser(description="Birleşik Günlük Screener ve Fitil Güncelleyici")
    parser.add_argument("--run-once", action="store_true", help="Tek seferlik günlük rapor üret ve kaydet")
    parser.add_argument("--live-wicks", action="store_true", help="Bugünün günlük CSV'sinde canlı fiyat ve TP/SL fitil sütunlarını güncelle")
    parser.add_argument("--date", type=str, default=None, help="Rapor tarihi (YYYY-MM-DD)")
    args = parser.parse_args()

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    date_str = args.date or today_str

    if args.live_wicks:
        if date_str != today_str:
            print(f"Uyarı: --live-wicks yalnızca bugünün tarihli dosyasında ({today_str}) çalıştırılabilir.")
            return
        csv_path = REPORT_DIR / f"screener_{today_str}.csv"
        if not csv_path.exists():
            _, csv_path = run_daily_screener(save_files=True, target_date_str=today_str)
        if csv_path and csv_path.exists():
            df_w = update_live_wicks_in_csv(csv_path, now_ist)
            print(f"Fitil güncellendi: {csv_path} ({len(df_w)} satır)")
        return

    df_res, out_csv = run_daily_screener(save_files=True, target_date_str=date_str)
    print(f"Rapor: {out_csv} | Toplam satır: {len(df_res)}")
    if not df_res.empty and "Piyasa" in df_res.columns:
        print("Piyasa durumu:", df_res["Piyasa"].value_counts().to_dict())
    if not df_res.empty and "Hareket" in df_res.columns:
        print("Hareket dağılımı:", df_res["Hareket"].value_counts().to_dict())


if __name__ == "__main__":
    if any(arg in sys.argv for arg in ("--run-once", "--live-wicks", "--date")):
        cli_main()
    else:
        run_dashboard()
>>>>>>> 08c3a214a09807865c9fa0c89648e62dd3ee9d72
