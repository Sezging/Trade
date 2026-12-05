from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
import time
import pandas as pd

from screener_birlesik import (
    GROUPS,
    IST,
    REPORT_DIR,
    atomic_write_text,
    detect_currency,
    is_market_open_for_group,
    normalize_group,
    safe_float,
)
from sheets_sync import sheets_enabled, write_screener_archive_to_sheet

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("backfill_oct")


def _evaluate_for_target_date(
    group: str,
    sym: str,
    df_full: pd.DataFrame,
    target_date: date,
    now_ist_ref: datetime,
) -> dict | None:
    if df_full is None or df_full.empty:
        return None

    idx_dates = pd.to_datetime(df_full.index).date
    sub = df_full[idx_dates <= target_date].copy()
    if len(sub) < 5:
        return None

    last_5 = sub.iloc[-5:]
    h5 = float(last_5["High"].max())
    l5 = float(last_5["Low"].min())
    last_close = float(sub["Close"].iloc[-1])
    as_of_date = sub.index[-1].strftime("%Y-%m-%d")

    open_px = (
        float(sub["Open"].iloc[-1])
        if "Open" in sub.columns and pd.notna(sub["Open"].iloc[-1])
        else last_close
    )

    pivot = (h5 + l5 + open_px) / 3.0
    mid = (h5 + l5) / 2.0
    diff = mid - pivot

    dpr_5_high = (pivot - diff) if open_px > pivot else mid
    dpr_5_low = (pivot - diff) if open_px < pivot else mid

    last_dt = sub.index[-1]
    cur_month_df = sub[(sub.index.year == last_dt.year) & (sub.index.month == last_dt.month)]
    mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else sub.iloc[-1]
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

    ref_dt = datetime.combine(target_date, now_ist_ref.time(), tzinfo=IST)
    mkt_status = "AÇIK" if is_market_open_for_group(group, ref_dt) else "KAPALI"
    day_str = target_date.strftime("%Y-%m-%d")

    return {
        "Grup": group,
        "Sembol": sym,
        "Para Birimi": detect_currency(sym, group),
        "Tarih": as_of_date,
        "Piyasa": mkt_status,
        "Açılış": round(safe_float(open_px), 6),
        "Son": round(safe_float(last_close), 6),
        "Trend": trend,
        "Sinyal": signal,
        "Hareket": action,
        "Giriş": round(safe_float(entry), 6),
        "TP": round(safe_float(tp), 6),
        "SL": round(safe_float(sl), 6),
        "R/R": round(safe_float(rr), 2),
        "Kalite": quality,
        "Pivot": round(safe_float(pivot), 6),
        "MOR Üst": round(safe_float(mor_high), 6),
        "MOR Alt": round(safe_float(mor_low), 6),
        "5DPR Üst": round(safe_float(dpr_5_high), 6),
        "5DPR Alt": round(safe_float(dpr_5_low), 6),
        "Kilit Modu": "GERIYE_DONUK_SIMULASYON",
        "Rapor Günü": day_str,
    }


def main(start_str: str = "2026-10-01") -> None:
    import yfinance as yf

    now_ist = datetime.now(IST)
    start_d = date.fromisoformat(start_str)
    end_d = now_ist.date()

    # 5 günlük pencere + ay başı MOR hesabı için başlangıçtan 45 gün öncesinden veri çek
    fetch_start = (start_d - timedelta(days=45)).strftime("%Y-%m-%d")
    fetch_end = (end_d + timedelta(days=1)).strftime("%Y-%m-%d")

    all_syms: list[tuple[str, str]] = []
    for grp, syms in GROUPS.items():
        g_norm = normalize_group(grp)
        for s in syms:
            all_syms.append((g_norm, s))

    unique_tickers = list(dict.fromkeys([s for _, s in all_syms]))
    logger.info("Tarihsel veri indiriliyor (%s -> %s, %d sembol)...", fetch_start, fetch_end, len(unique_tickers))

    raw = yf.download(
        tickers=unique_tickers,
        start=fetch_start,
        end=fetch_end,
        interval="1d",
        group_by="ticker",
        auto_adjust=False,
        threads=False,
        progress=False,
    )

    hist_map: dict[str, pd.DataFrame] = {}
    if raw is not None and not raw.empty:
        if not isinstance(raw.columns, pd.MultiIndex):
            df_clean = raw.dropna(subset=["High", "Low", "Close"]).copy()
            if not df_clean.empty:
                df_clean.index = pd.to_datetime(df_clean.index)
                hist_map[unique_tickers[0]] = df_clean
        else:
            lvl0 = set(raw.columns.get_level_values(0))
            for sym in unique_tickers:
                if sym in lvl0:
                    df_clean = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
                    if not df_clean.empty:
                        df_clean.index = pd.to_datetime(df_clean.index)
                        hist_map[sym] = df_clean

    all_archive_rows: list[dict] = []
    cur_d = start_d
    csv_count = 0

    while cur_d <= end_d:
        day_str = cur_d.strftime("%Y-%m-%d")
        day_rows: list[dict] = []
        for grp, sym in all_syms:
            rec = _evaluate_for_target_date(grp, sym, hist_map.get(sym, pd.DataFrame()), cur_d, now_ist)
            if rec is not None:
                day_rows.append(rec)

        if day_rows:
            df_day = pd.DataFrame(day_rows)
            out_csv = REPORT_DIR / f"screener_{day_str}.csv"
            atomic_write_text(out_csv, df_day.to_csv(index=False), encoding="utf-8-sig")
            all_archive_rows.extend(day_rows)
            csv_count += 1

        cur_d += timedelta(days=1)

    logger.info("%d gün için CSV üretildi (toplam %d satır).", csv_count, len(all_archive_rows))

    if all_archive_rows and sheets_enabled():
        for attempt in range(3):
            try:
                write_screener_archive_to_sheet(all_archive_rows, worksheet_title="screener_arsiv")
                logger.info("Tüm geriye dönük satırlar Google Sheets 'screener_arsiv' sekmesine aktarıldı.")
                break
            except Exception as exc:
                logger.warning("Google Sheets yazım denemesi %d başarısız: %s", attempt + 1, exc)
                time.sleep(2 * (attempt + 1))
    else:
        logger.warning("Google Sheets aktif değil veya satır üretilmedi; yalnızca yerel CSV'ler kaydedildi.")


if __name__ == "__main__":
    main("2026-10-01")