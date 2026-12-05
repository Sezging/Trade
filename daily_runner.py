from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import pandas as pd
import yfinance as yf


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=3))


IST = get_ist_tz()
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(parents=True, exist_ok=True)

GROUPS: dict[str, list[str]] = {
    "Kripto": [
        "BTC-USD", "ETH-USD", "USDT-USD", "BNB-USD", "USDC-USD",
        "XRP-USD", "SOL-USD", "TRX-USD", "ZEC-USD", "DOGE-USD",
        "XMR-USD", "LEO-USD", "LINK-USD", "ADA-USD", "XLM-USD",
        "DAI-USD", "BCH-USD", "NEAR-USD", "LTC-USD", "AVAX-USD",
        "TON-USD", "PAXG-USD", "HBAR-USD", "SHIB-USD", "CRO-USD",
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


def normalize_group(grp: str) -> str:
    g = str(grp or "").strip()
    return "ABD" if g == "ABD Hisseleri" else g


def fetch_daily_batch(symbols: list[str], period: str = "65d") -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    if not symbols:
        return result

    raw = yf.download(
        tickers=symbols,
        period=period,
        interval="1d",
        group_by="ticker",
        auto_adjust=False,
        threads=True,
        progress=False,
    )
    if raw is None or raw.empty:
        return result

    if len(symbols) == 1:
        sym = symbols[0]
        df = raw.dropna(subset=["High", "Low", "Close"]).copy()
        if len(df) >= 5:
            df.index = pd.to_datetime(df.index)
            result[sym] = df
        return result

    for sym in symbols:
        try:
            if isinstance(raw.columns, pd.MultiIndex) and sym in raw.columns.get_level_values(0):
                df = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
                if len(df) >= 5:
                    df.index = pd.to_datetime(df.index)
                    result[sym] = df
        except Exception:
            continue
    return result


def evaluate_symbol(group: str, sym: str, df: pd.DataFrame) -> dict | None:
    if len(df) < 5:
        return None

    grp = normalize_group(group)
    last_5 = df.iloc[-5:]
    h5 = float(last_5["High"].max())
    l5 = float(last_5["Low"].min())
    c5 = float(df["Close"].iloc[-1])
    as_of_date = df.index[-1].strftime("%Y-%m-%d")

    pivot = (h5 + l5 + c5) / 3.0
    mid = (h5 + l5) / 2.0
    diff = mid - pivot

    dpr_5_high = (pivot - diff) if c5 > pivot else mid
    dpr_5_low = (pivot - diff) if c5 < pivot else mid

    last_dt = df.index[-1]
    cur_month_df = df[(df.index.year == last_dt.year) & (df.index.month == last_dt.month)]
    mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else df.iloc[-1]
    mor_high = float(mor_base["High"])
    mor_low = float(mor_base["Low"])

    if c5 > mor_high:
        trend, trend_score = "YÜKSELİŞ", 10
    elif c5 < mor_low:
        trend, trend_score = "DÜŞÜŞ", -1
    else:
        trend, trend_score = "NÖTR", 0

    if c5 > dpr_5_high:
        signal, sig_score = "AL", 10
    elif c5 < dpr_5_low:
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

    return {
        "Grup": grp,
        "Sembol": sym,
        "Tarih": as_of_date,
        "Son": round(c5, 6),
        "Trend": trend,
        "Sinyal": signal,
        "Hareket": action,
        "Giriş": round(entry, 6),
        "Kâr Al (TP)": round(tp, 6),
        "Zarar Durdur (SL)": round(sl, 6),
        "R/R": round(rr, 2),
        "Kalite": quality,
        "Pivot": round(pivot, 6),
        "MOR Üst": round(mor_high, 6),
        "MOR Alt": round(mor_low, 6),
        "5DPR Üst": round(dpr_5_high, 6),
        "5DPR Alt": round(dpr_5_low, 6),
    }


def run_daily_screener(selected_groups: list[str] | None = None) -> pd.DataFrame:
    groups_to_run = [normalize_group(g) for g in (selected_groups or list(GROUPS.keys()))]
    all_rows: list[dict] = []

    for grp in groups_to_run:
        syms = GROUPS.get(grp, [])
        ohlc_map = fetch_daily_batch(syms)
        for sym in syms:
            if sym in ohlc_map:
                rec = evaluate_symbol(group=grp, sym=sym, df=ohlc_map[sym])
                if rec is not None:
                    all_rows.append(rec)

    df_out = pd.DataFrame(all_rows)
    if not df_out.empty:
        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        csv_path = REPORT_DIR / f"screener_{today_str}.csv"
        xlsx_path = REPORT_DIR / f"screener_{today_str}.xlsx"
        df_out.to_csv(csv_path, index=False, encoding="utf-8-sig")
        try:
            df_out.to_excel(xlsx_path, index=False)
        except Exception:
            pass
    return df_out


if __name__ == "__main__":
    df_res = run_daily_screener()
    print(f"Toplam taranan enstrüman: {len(df_res)}")
    if not df_res.empty:
        print(df_res[["Grup", "Sembol", "Trend", "Sinyal", "Hareket", "R/R"]].to_string(index=False))