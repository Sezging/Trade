from __future__ import annotations

from datetime import datetime, time, timedelta
import json
import logging
import os
from pathlib import Path
import tempfile
import traceback
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

from sheets_sync import (
    read_portfolio_from_sheet,
    read_screener_archive_from_sheet,
    sheets_enabled,
    write_portfolio_to_sheet,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("portfoy_app")


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timezone
        return timezone(timedelta(hours=3))


IST_TZ = get_ist_tz()
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
PORTFOLIO_FILE = REPORT_DIR / "portfoy_test.json"
CRYPTO_ROLLOVER_TIME = time(3, 0)
SHEETS_ARCHIVE_PREFIX = "sheets_arsiv:"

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

# (tz_name, open_time, close_time, always_active)
SESSION_SCHEDULE: dict[str, tuple[str, time, time | None, bool]] = {
    "Kripto": ("Europe/Istanbul", CRYPTO_ROLLOVER_TIME, None, True),
    "ABD": ("America/New_York", time(9, 30), time(16, 0), False),
    "BIST 30": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
    "Emtia": ("America/New_York", time(9, 0), time(17, 0), False),
    "Endeksler": ("Europe/Istanbul", time(10, 0), time(18, 10), False),
}

INSTRUMENT_LABELS: dict[str, str] = {
    "GC=F": "Altın",
    "SI=F": "Gümüş",
    "CL=F": "Ham Petrol (WTI)",
    "BZ=F": "Brent Petrol",
    "NG=F": "Doğal Gaz",
    "HG=F": "Bakır",
    "PL=F": "Platin",
    "PA=F": "Paladyum",
    "ZC=F": "Mısır",
    "ZW=F": "Buğday",
    "^GSPC": "S&P 500",
    "^GDAXI": "DAX (Almanya)",
    "^FTSE": "FTSE 100 (İngiltere)",
    "^FCHI": "CAC 40 (Fransa)",
    "^N225": "Nikkei 225 (Japonya)",
    "^HSI": "Hang Seng (Hong Kong)",
    "^KS11": "KOSPI (Güney Kore)",
    "^BSESN": "Sensex (Hindistan)",
    "^GSPTSE": "S&P/TSX (Kanada)",
    "XU100.IS": "BIST 100",
    "BTC-USD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "USDT-USD": "Tether",
    "BNB-USD": "BNB",
    "USDC-USD": "USD Coin",
    "XRP-USD": "XRP",
    "SOL-USD": "Solana",
    "TRX-USD": "TRON",
    "ZEC-USD": "Zcash",
    "DOGE-USD": "Dogecoin",
    "XMR-USD": "Monero",
    "LEO-USD": "UNUS SED LEO",
    "LINK-USD": "Chainlink",
    "ADA-USD": "Cardano",
    "XLM-USD": "Stellar",
    "DAI-USD": "Dai",
    "BCH-USD": "Bitcoin Cash",
    "NEAR-USD": "NEAR Protocol",
    "LTC-USD": "Litecoin",
    "AVAX-USD": "Avalanche",
    "TON-USD": "Toncoin",
    "PAXG-USD": "PAX Gold",
    "HBAR-USD": "Hedera",
    "SHIB-USD": "Shiba Inu",
    "CRO-USD": "Cronos",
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
    if val is None:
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


def is_market_open_for_group(group: str, now_ist: datetime | None = None) -> bool:
    grp = normalize_group(group)
    tz_name, open_t, close_t, always_active = SESSION_SCHEDULE.get(
        grp, ("Europe/Istanbul", time(10, 0), time(18, 10), False)
    )
    if always_active:
        return True

    current_ist = (now_ist or datetime.now(IST_TZ)).astimezone(IST_TZ)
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


def check_password_if_configured() -> bool:
    try:
        expected_pw = st.secrets.get("APP_PASSWORD", "")
    except Exception:
        expected_pw = ""

    if not expected_pw:
        return True

    if st.session_state.get("auth_ok"):
        return True

    st.title("Giriş — Portföy & Sinyal Paneli")
    entered = st.text_input("Erişim Parolası", type="password")
    if st.button("Giriş Yap", width="stretch"):
        if entered == expected_pw:
            st.session_state["auth_ok"] = True
            st.rerun()
        else:
            st.error("Parola hatalı.")
    return False


def format_instrument_name(sym: str) -> str:
    s = str(sym or "").strip().upper()
    if s in INSTRUMENT_LABELS:
        return INSTRUMENT_LABELS[s]
    if s.endswith("-USD"):
        return s[:-4]
    if s.endswith(".IS"):
        return s[:-3]
    return s


def detect_currency(sym: str, grp: str = "") -> str:
    s = str(sym or "").upper()
    g = normalize_group(grp)
    if s.endswith(".IS") or "BIST" in g.upper():
        return "TRY"
    if g == "Endeksler" or s.startswith("^"):
        return "PUAN"
    return "USD"


def _normalize_portfolio_items(raw_items: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        sym = str(raw.get("Sembol", "")).strip().upper()
        qty = safe_float(raw.get("Miktar"), 0.0)
        entry = safe_float(raw.get("Giriş Fiyatı"), 0.0)
        if not sym or qty <= 0 or entry <= 0:
            continue

        item = dict(raw)
        grp = normalize_group(item.get("Grup", ""))
        item["Sembol"] = sym
        item["Grup"] = grp
        item["Para Birimi"] = str(item.get("Para Birimi") or detect_currency(sym, grp)).strip()
        item["Enstrüman"] = str(item.get("Enstrüman") or format_instrument_name(sym)).strip()
        item["Yön"] = str(item.get("Yön") or "AL").strip().upper()
        item["Durum"] = str(item.get("Durum") or "AÇIK").strip().upper()
        item["Miktar"] = qty
        item["Giriş Fiyatı"] = round(entry, 6)
        item["TP"] = round(safe_float(item.get("TP"), 0.0), 6)
        item["SL"] = round(safe_float(item.get("SL"), 0.0), 6)
        item["Gerçekleşen K/Z"] = round(safe_float(item.get("Gerçekleşen K/Z"), 0.0), 6)

        exit_px = item.get("Çıkış Fiyatı")
        item["Çıkış Fiyatı"] = None if exit_px in ("", None) else round(safe_float(exit_px, 0.0), 6)
        if item.get("Kapanış Tipi") == "":
            item["Kapanış Tipi"] = None
        if item.get("Çıkış Zamanı") == "":
            item["Çıkış Zamanı"] = None
        cleaned.append(item)
    return cleaned


def _load_local_portfolio() -> list[dict]:
    if not PORTFOLIO_FILE.exists():
        return []
    try:
        data = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return _normalize_portfolio_items(data)
    except Exception as exc:
        logger.warning("Yerel portföy JSON okunamadı: %s", exc)
        return []


def load_portfolio() -> list[dict]:
    if sheets_enabled():
        try:
            sheet_records = read_portfolio_from_sheet()
            return _normalize_portfolio_items(sheet_records)
        except Exception as exc:
            logger.warning("Google Sheets portföy okunamadı, yerel JSON kullanılıyor: %s", exc)
    return _load_local_portfolio()


def save_portfolio(positions: list[dict]) -> None:
    normalized = _normalize_portfolio_items(positions)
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


def run_fallback_screener_to_csv() -> tuple[bool, str]:
    import_err = "screener_birlesik modülü bulunamadı."
    try:
        from screener_birlesik import run_daily_screener

        df_res, _ = run_daily_screener(save_files=True)
        if df_res is not None and not df_res.empty:
            return True, f"{len(df_res)} enstrüman taranıp CSV kaydedildi."
        import_err = "run_daily_screener boş veri döndürdü."
    except Exception as exc:
        import_err = str(exc)

    rows: list[dict] = []
    date_str = datetime.now(IST_TZ).strftime("%Y-%m-%d")
    errors: list[str] = []

    for grp, syms in GROUPS.items():
        try:
            raw = yf.download(
                tickers=syms,
                period="65d",
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                threads=False,
                progress=False,
            )
            if raw is None or raw.empty:
                errors.append(f"{grp}: boş yanıt")
                continue

            for sym in syms:
                try:
                    if isinstance(raw.columns, pd.MultiIndex):
                        if sym not in raw.columns.get_level_values(0):
                            continue
                        df_s = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
                    else:
                        df_s = raw.dropna(subset=["High", "Low", "Close"]).copy()

                    if len(df_s) < 5:
                        continue
                    df_s.index = pd.to_datetime(df_s.index)
                    last_5 = df_s.iloc[-5:]
                    h5 = float(last_5["High"].max())
                    l5 = float(last_5["Low"].min())
                    last_close = float(df_s["Close"].iloc[-1])
                    open_px = float(df_s["Open"].iloc[-1]) if "Open" in df_s.columns else last_close

                    pivot = (h5 + l5 + open_px) / 3.0
                    mid = (h5 + l5) / 2.0
                    diff = mid - pivot
                    dpr_high = (pivot - diff) if open_px > pivot else mid
                    dpr_low = (pivot - diff) if open_px < pivot else mid

                    last_dt = df_s.index[-1]
                    cur_m = df_s[
                        (df_s.index.year == last_dt.year)
                        & (df_s.index.month == last_dt.month)
                    ]
                    mor_base = cur_m.iloc[0] if not cur_m.empty else df_s.iloc[-1]
                    mor_high = float(mor_base["High"])
                    mor_low = float(mor_base["Low"])

                    if open_px > mor_high:
                        trend, t_score = "YÜKSELİŞ", 10
                    elif open_px < mor_low:
                        trend, t_score = "DÜŞÜŞ", -1
                    else:
                        trend, t_score = "NÖTR", 0

                    if open_px > dpr_high:
                        sig, s_score = "AL", 10
                    elif open_px < dpr_low:
                        sig, s_score = "SAT", -1
                    else:
                        sig, s_score = "NÖTR", 0

                    r1 = (2.0 * pivot) - l5
                    s1 = (2.0 * pivot) - h5
                    ara_destek = (pivot + s1) / 2.0
                    ara_direnc = (pivot + r1) / 2.0

                    direction = sig if sig in ("AL", "SAT") else ("SAT" if trend == "DÜŞÜŞ" else "AL")
                    if direction == "AL":
                        entry, tp, sl = dpr_high, r1, ara_destek
                        risk, reward = entry - sl, tp - entry
                    else:
                        entry, tp, sl = dpr_low, s1, ara_direnc
                        risk, reward = sl - entry, entry - tp

                    rr = float(reward / risk) if risk > 0 else 0.0
                    if rr > 2.51:
                        quality = "MÜKEMMEL"
                    elif rr > 1.50:
                        quality = "İDEAL"
                    else:
                        quality = "İŞLEM YAPMA"

                    prod = t_score * s_score
                    if prod > 10:
                        action = "AL"
                    elif prod == 1:
                        action = "SAT"
                    else:
                        action = "BEKLE"

                    rows.append({
                        "Grup": grp,
                        "Sembol": sym,
                        "Para Birimi": detect_currency(sym, grp),
                        "Tarih": df_s.index[-1].strftime("%Y-%m-%d"),
                        "Piyasa": "AÇIK" if is_market_open_for_group(grp) else "KAPALI",
                        "Açılış": round(open_px, 6),
                        "Son": round(last_close, 6),
                        "Trend": trend,
                        "Sinyal": sig,
                        "Hareket": action,
                        "Giriş": round(entry, 6),
                        "TP": round(tp, 6),
                        "SL": round(sl, 6),
                        "R/R": round(rr, 2),
                        "Kalite": quality,
                        "Pivot": round(pivot, 6),
                        "MOR Üst": round(mor_high, 6),
                        "MOR Alt": round(mor_low, 6),
                        "5DPR Üst": round(dpr_high, 6),
                        "5DPR Alt": round(dpr_low, 6),
                        "Rapor Günü": date_str,
                    })
                except Exception:
                    continue
        except Exception as grp_exc:
            errors.append(f"{grp}: {grp_exc}")

    if rows:
        out_path = REPORT_DIR / f"screener_{date_str}.csv"
        atomic_write_text(out_path, pd.DataFrame(rows).to_csv(index=False), encoding="utf-8-sig")
        return True, f"{len(rows)} enstrüman için {out_path.name} oluşturuldu."

    err_detail = " | ".join(errors) if errors else "Bilinmeyen veri hatası"
    return False, f"Veri çekilemedi ({err_detail}; ana modül: {import_err})"


def get_available_screener_files() -> list[Path]:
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


def calc_unrealized_pnl(pos: dict, current_price: float | None) -> float | None:
    if current_price is None:
        return None
    qty = safe_float(pos.get("Miktar"), 0.0)
    entry = safe_float(pos.get("Giriş Fiyatı"), 0.0)
    side = str(pos.get("Yön", "AL")).upper()
    return (current_price - entry) * qty if side == "AL" else (entry - current_price) * qty


@st.cache_data(ttl=180, show_spinner=False)
def fetch_live_ohlc_for_symbols(symbols_tuple: tuple[str, ...]) -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    symbols = list(dict.fromkeys(symbols_tuple))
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
    except Exception:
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

    for sym in symbols:
        try:
            if sym in raw.columns.get_level_values(0):
                df_s = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
                if not df_s.empty:
                    df_s.index = pd.to_datetime(df_s.index).tz_localize(None)
                    result[sym] = df_s
        except Exception:
            continue

    return result


def evaluate_and_autoclose_positions(
    positions: list[dict],
    ohlc_map: dict[str, pd.DataFrame],
    csv_price_map: dict[str, float],
) -> tuple[list[dict], list[str], dict[str, float]]:
    live_price_map = dict(csv_price_map)
    for sym, df_s in ohlc_map.items():
        if not df_s.empty:
            live_price_map[sym] = float(df_s["Close"].iloc[-1])

    closed_events: list[str] = []
    changed = False
    now_str = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M")

    for pos in positions:
        if str(pos.get("Durum", "")).upper() != "AÇIK":
            continue

        sym = str(pos.get("Sembol", ""))
        side = str(pos.get("Yön", "AL")).upper()
        tp = safe_float(pos.get("TP"), 0.0)
        sl = safe_float(pos.get("SL"), 0.0)
        grp = normalize_group(pos.get("Grup", ""))
        pos["Grup"] = grp
        ccy = pos.get("Para Birimi") or detect_currency(sym, grp)
        label = pos.get("Enstrüman") or format_instrument_name(sym)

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
                b_high = float(bar["High"])
                b_low = float(bar["Low"])
                if side == "AL":
                    if sl > 0 and b_low <= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_high >= tp:
                        hit_reason, exit_px = "OTO-TP", tp
                        break
                else:
                    if sl > 0 and b_high >= sl:
                        hit_reason, exit_px = "OTO-SL", sl
                        break
                    if tp > 0 and b_low <= tp:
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
            realized = calc_unrealized_pnl(pos, exit_px) or 0.0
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
        save_portfolio(positions)

    return positions, closed_events, live_price_map


def format_candidate_table(df_in: pd.DataFrame):
    fmt_map = {c: "{:.4f}" for c in ["Açılış", "Son", "Giriş", "TP", "SL"] if c in df_in.columns}
    if "R/R" in df_in.columns:
        fmt_map["R/R"] = "{:.2f}"
    return df_in.style.format(fmt_map, na_rep="-")


def render_currency_portfolio_tab(
    ccy: str,
    positions: list[dict],
    price_map: dict[str, float],
    ohlc_map: dict[str, pd.DataFrame],
) -> None:
    ccy_pos = [
        p for p in positions
        if (p.get("Para Birimi") or detect_currency(p.get("Sembol", ""), p.get("Grup", ""))) == ccy
    ]
    open_pos = [p for p in ccy_pos if str(p.get("Durum", "")).upper() == "AÇIK"]
    closed_pos = [p for p in ccy_pos if str(p.get("Durum", "")).upper() == "KAPALI"]

    realized_total = sum(safe_float(p.get("Gerçekleşen K/Z"), 0.0) for p in closed_pos)
    unrealized_values = [
        v for p in open_pos
        if (v := calc_unrealized_pnl(p, price_map.get(p.get("Sembol")))) is not None
    ]
    unrealized_total = sum(unrealized_values) if unrealized_values else 0.0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"{ccy} Açık Pozisyon", len(open_pos))
    m2.metric(f"{ccy} Kapalı İşlem", len(closed_pos))
    m3.metric(f"{ccy} Tahmini Açık K/Z", f"{unrealized_total:+.4f} {ccy}")
    m4.metric(f"{ccy} Gerçekleşen K/Z", f"{realized_total:+.4f} {ccy}")

    st.markdown(f"#### {ccy} Açık Pozisyonlar")
    if not open_pos:
        st.info(f"{ccy} portföyünde açık pozisyon bulunmuyor.")
    else:
        open_rows = []
        for p in open_pos:
            sym = p["Sembol"]
            cur_p = price_map.get(sym)
            u_pnl = calc_unrealized_pnl(p, cur_p)
            df_s = ohlc_map.get(sym)
            day_high = float(df_s["High"].iloc[-1]) if (df_s is not None and not df_s.empty) else None
            day_low = float(df_s["Low"].iloc[-1]) if (df_s is not None and not df_s.empty) else None

            open_rows.append({
                "ID": p["ID"],
                "Enstrüman": p.get("Enstrüman") or format_instrument_name(sym),
                "Sembol": sym,
                "Grup": normalize_group(p.get("Grup", "")),
                "Yön": p["Yön"],
                "Miktar": safe_float(p.get("Miktar"), 0.0),
                "Giriş": safe_float(p.get("Giriş Fiyatı"), 0.0),
                "Gün İçi Yüksek": round(day_high, 4) if day_high is not None else None,
                "Gün İçi Düşük": round(day_low, 4) if day_low is not None else None,
                "Son Fiyat": round(cur_p, 4) if cur_p is not None else None,
                "TP": safe_float(p.get("TP"), 0.0),
                "SL": safe_float(p.get("SL"), 0.0),
                f"Tahmini K/Z ({ccy})": round(u_pnl, 4) if u_pnl is not None else None,
                "Not": p.get("Not", ""),
            })
        st.dataframe(pd.DataFrame(open_rows), width="stretch", hide_index=True)

        close_id = st.selectbox(
            f"Manuel Kapatılacak {ccy} Açık Pozisyon",
            options=[p["ID"] for p in open_pos],
            key=f"close_sel_{ccy}",
        )
        target_pos = next(p for p in open_pos if p["ID"] == close_id)
        suggested_exit = safe_float(price_map.get(target_pos["Sembol"]), safe_float(target_pos["Giriş Fiyatı"], 1.0))
        exit_price = st.number_input(
            f"{ccy} Manuel Çıkış Fiyatı",
            min_value=0.000001,
            value=max(suggested_exit, 0.000001),
            format="%.6f",
            key=f"exit_price_{ccy}",
        )
        if st.button(f"{close_id} Pozisyonunu Manuel Kapat ({ccy})", width="stretch", key=f"btn_close_{ccy}"):
            realized = calc_unrealized_pnl(target_pos, exit_price) or 0.0
            for p in positions:
                if p["ID"] == close_id:
                    p["Durum"] = "KAPALI"
                    p["Kapanış Tipi"] = "MANUEL"
                    p["Çıkış Zamanı"] = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M")
                    p["Çıkış Fiyatı"] = round(float(exit_price), 6)
                    p["Gerçekleşen K/Z"] = round(realized, 6)
                    break
            save_portfolio(positions)
            st.success(f"{close_id} manuel kapatıldı. Gerçekleşen K/Z: {realized:+.4f} {ccy}")
            st.rerun()

    st.markdown(f"#### {ccy} Tüm Portföy Kayıtları")
    if ccy_pos:
        st.dataframe(pd.DataFrame(ccy_pos), width="stretch", hide_index=True)
    else:
        st.caption(f"{ccy} için henüz kayıt bulunmuyor.")


def prepare_screener_df(df_raw: pd.DataFrame) -> pd.DataFrame:
    df = df_raw.copy()
    if "Piyasa Durumu" in df.columns and "Piyasa" not in df.columns:
        df = df.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Grup" in df.columns:
        df["Grup"] = df["Grup"].map(normalize_group)
    if "Sembol" in df.columns:
        df["Sembol"] = df["Sembol"].astype(str).str.strip().str.upper()
    if "Sembol" in df.columns and "Para Birimi" not in df.columns:
        grp_list = df["Grup"].tolist() if "Grup" in df.columns else [""] * len(df)
        df["Para Birimi"] = [detect_currency(s, g) for s, g in zip(df["Sembol"], grp_list)]
    if "Sembol" in df.columns and "Enstrüman" not in df.columns:
        df["Enstrüman"] = df["Sembol"].map(format_instrument_name)
    for num_col in ("Açılış", "Son", "Giriş", "TP", "SL", "R/R", "Pivot", "MOR Üst", "MOR Alt", "5DPR Üst", "5DPR Alt"):
        if num_col in df.columns:
            df[num_col] = df[num_col].map(lambda v: safe_float(v, default=np.nan))
    return df


def _run_app() -> None:
    st.set_page_config(page_title="Pozisyon Açılabilir & Portföy Paneli", layout="wide")

    if not check_password_if_configured():
        return

    now_ist = datetime.now(IST_TZ)
    sheets_ok = sheets_enabled()

    auto_close_enabled = st.sidebar.toggle("Otomatik TP/SL Fitil Kapatma", value=True)
    if st.sidebar.button("TP/SL Fitil Kontrolünü Şimdi Yenile", width="stretch"):
        fetch_live_ohlc_for_symbols.clear()
        cached_load_sheets_archive_df.clear()
        st.rerun()

    st.title("Pozisyon Açılabilir Sinyaller & Portföy Paneli")
    mkt_badges = " | ".join(
        f"{g}: {'AÇIK' if is_market_open_for_group(g, now_ist) else 'KAPALI'}"
        for g in GROUPS
    )
    st.caption(
        f"Saat: {now_ist.strftime('%Y-%m-%d %H:%M TSİ')} | {mkt_badges} | "
        f"Google Sheets: {'AKTİF' if sheets_ok else 'YEREL JSON'}"
    )

    sheets_archive_df = cached_load_sheets_archive_df()
    local_files = get_available_screener_files()
    archive_options = get_available_archive_options(local_files, sheets_archive_df)

    if not archive_options:
        st.warning("Yerel raporlar/ klasöründe veya Google Sheets arşivinde henüz screener kaydı bulunamadı.")
        if st.button("Günlük Tarama Raporunu Şimdi Üret", width="stretch"):
            with st.spinner("Piyasa verileri çekiliyor ve rapor oluşturuluyor..."):
                ok, info_msg = run_fallback_screener_to_csv()
            if ok:
                cached_load_sheets_archive_df.clear()
                st.success(info_msg)
                st.rerun()
            else:
                st.error(info_msg)
        return

    def _format_archive_option(opt: str) -> str:
        if opt.startswith(SHEETS_ARCHIVE_PREFIX):
            day_str = opt.removeprefix(SHEETS_ARCHIVE_PREFIX)
            return f"{day_str} (Google Sheets Arşiv)"
        return opt

    selected_file = st.sidebar.selectbox(
        "Kaynak Screener Raporu",
        options=archive_options,
        format_func=_format_archive_option,
    )

    if selected_file.startswith(SHEETS_ARCHIVE_PREFIX):
        selected_day = selected_file.removeprefix(SHEETS_ARCHIVE_PREFIX)
        day_col = "Rapor Günü" if "Rapor Günü" in sheets_archive_df.columns else "Tarih"
        raw_df = sheets_archive_df[
            sheets_archive_df[day_col].astype(str).str.strip() == selected_day
        ].copy()
        source_report_label = f"screener_{selected_day}.csv (Sheets)"
    else:
        raw_df = pd.read_csv(REPORT_DIR / selected_file)
        source_report_label = selected_file

    df_screen = prepare_screener_df(raw_df)

    csv_price_map: dict[str, float] = {}
    if not df_screen.empty and "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        for s_val, p_val in zip(df_screen["Sembol"], df_screen["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p) and num_p > 0:
                csv_price_map[str(s_val)] = num_p

    positions = load_portfolio()
    open_syms = tuple(sorted({p["Sembol"] for p in positions if str(p.get("Durum", "")).upper() == "AÇIK" and p.get("Sembol")}))
    ohlc_map = fetch_live_ohlc_for_symbols(open_syms) if open_syms else {}

    if auto_close_enabled and any(str(p.get("Durum", "")).upper() == "AÇIK" for p in positions):
        positions, closed_events, price_map = evaluate_and_autoclose_positions(
            positions=positions,
            ohlc_map=ohlc_map,
            csv_price_map=csv_price_map,
        )
        if closed_events:
            st.warning("Fitil (High/Low) teması nedeniyle otomatik kapatılan pozisyonlar:")
            for ev in closed_events:
                st.write(f"• {ev}")
    else:
        price_map = dict(csv_price_map)
        for sym, df_s in ohlc_map.items():
            if not df_s.empty:
                price_map[sym] = float(df_s["Close"].iloc[-1])

    min_rr = st.sidebar.slider("Minimum R/R (Aday Filtresi)", 0.0, 5.0, 1.70, 0.05)

    st.subheader("1. Pozisyon Açılabilir")

    available_groups = sorted(df_screen["Grup"].dropna().unique().tolist()) if "Grup" in df_screen.columns else []
    available_ccys = sorted(df_screen["Para Birimi"].dropna().unique().tolist()) if "Para Birimi" in df_screen.columns else []

    flt1, flt2 = st.columns(2)
    selected_cand_groups = flt1.multiselect("Grup Filtresi", options=available_groups, default=available_groups, key="cand_group_filter")
    selected_cand_ccys = flt2.multiselect("Para Birimi Filtresi", options=available_ccys, default=available_ccys, key="cand_ccy_filter")

    cand_base = df_screen.copy()
    if "R/R" in cand_base.columns:
        cand_base = cand_base[pd.to_numeric(cand_base["R/R"], errors="coerce") >= min_rr]
    if "Grup" in cand_base.columns:
        cand_base = cand_base[cand_base["Grup"].isin(selected_cand_groups)]
    if "Para Birimi" in cand_base.columns:
        cand_base = cand_base[cand_base["Para Birimi"].isin(selected_cand_ccys)]

    wanted_cols = [
        "Grup", "Enstrüman", "Sembol", "Para Birimi", "Tarih",
        "Açılış", "Son", "Giriş", "TP", "SL", "R/R", "Kalite",
    ]
    candidate_cols = [c for c in wanted_cols if c in cand_base.columns]

    if "Hareket" in cand_base.columns:
        long_df = cand_base[cand_base["Hareket"] == "AL"].sort_values(by=["Grup", "R/R"], ascending=[True, False])
        short_df = cand_base[cand_base["Hareket"] == "SAT"].sort_values(by=["Grup", "R/R"], ascending=[True, False])
    else:
        long_df, short_df = pd.DataFrame(), pd.DataFrame()

    k1, k2, k3 = st.columns(3)
    k1.metric("Pozisyon Açılabilir Long (AL)", len(long_df))
    k2.metric("Pozisyon Açılabilir Short (SAT)", len(short_df))
    k3.metric("Aktif R/R Eşiği", f"≥ {min_rr:.2f}")

    st.markdown(f"#### Long Adayları (`AL`) — {len(long_df)} Enstrüman")
    if long_df.empty:
        st.info("Seçili filtre ve R/R kriterine uygun Long (`AL`) adayı bulunmuyor.")
    else:
        st.dataframe(format_candidate_table(long_df[candidate_cols]), width="stretch", hide_index=True)

    st.markdown(f"#### Short Adayları (`SAT`) — {len(short_df)} Enstrüman")
    if short_df.empty:
        st.info("Seçili filtre ve R/R kriterine uygun Short (`SAT`) adayı bulunmuyor.")
    else:
        st.dataframe(format_candidate_table(short_df[candidate_cols]), width="stretch", hide_index=True)

    st.subheader("2. Seçili Adaydan Pozisyon Aç")
    active_candidates = pd.DataFrame() if (long_df.empty and short_df.empty) else pd.concat([long_df, short_df], ignore_index=True)

    if active_candidates.empty:
        st.info("Pozisyon açılabilecek aday sinyal bulunamadı.")
    else:
        sym_options = active_candidates["Sembol"].tolist()
        chosen_sym = st.selectbox(
            "Pozisyon Açılacak Enstrüman",
            options=sym_options,
            format_func=lambda s: f"{format_instrument_name(s)} ({s})",
        )
        row = active_candidates[active_candidates["Sembol"] == chosen_sym].iloc[0]

        signal_side = str(row.get("Hareket", "")).strip().upper()
        has_valid_signal = signal_side in ("AL", "SAT")
        side_label = "Long (AL)" if signal_side == "AL" else ("Short (SAT)" if signal_side == "SAT" else "Sinyal Yok")

        hint_grp = normalize_group(row.get("Grup", ""))
        mkt_open, resolved_grp = is_symbol_market_open(chosen_sym, hint_grp, now_ist)

        default_entry = max(safe_float(row.get("Giriş"), safe_float(row.get("Açılış"), 1.0)), 0.000001)
        default_tp = max(safe_float(row.get("TP"), 0.0), 0.0)
        default_sl = max(safe_float(row.get("SL"), 0.0), 0.0)
        pos_ccy = row.get("Para Birimi") or detect_currency(chosen_sym, resolved_grp)
        pos_label = row.get("Enstrüman") or format_instrument_name(chosen_sym)

        st.caption(
            f"Grup: **{resolved_grp}** | Piyasa: **{'AÇIK' if mkt_open else 'KAPALI'}** | "
            f"Tarama Yönü: **{side_label}** | Para Birimi: **{pos_ccy}**"
        )
        if not mkt_open:
            st.warning(f"{resolved_grp} piyasası şu an KAPALI olduğu için {chosen_sym} için pozisyon açılamaz.")
        elif not has_valid_signal:
            st.info(f"{chosen_sym} için aktif AL/SAT yönü bulunmuyor.")

        can_open = bool(mkt_open and has_valid_signal)

        with st.form("open_position_form"):
            f1, f2, f3, f4, f5 = st.columns(5)
            f1.text_input("Tarama Yönü (Kilitli)", value=side_label, disabled=True)
            qty = f2.number_input("Miktar (Adet / Lot)", min_value=0.0001, value=1.0, step=0.1, format="%.4f")
            entry_price = f3.number_input(f"Giriş Fiyatı ({pos_ccy})", min_value=0.000001, value=default_entry, format="%.6f")
            tp_price = f4.number_input(f"Hedef / TP ({pos_ccy})", min_value=0.0, value=default_tp, format="%.6f")
            sl_price = f5.number_input(f"Zarar Durdur / SL ({pos_ccy})", min_value=0.0, value=default_sl, format="%.6f")

            est_notional = qty * entry_price
            est_risk = abs(entry_price - sl_price) * qty if signal_side == "AL" else abs(sl_price - entry_price) * qty
            est_reward = abs(tp_price - entry_price) * qty if signal_side == "AL" else abs(entry_price - tp_price) * qty
            st.caption(
                f"Tahmini Pozisyon Büyüklüğü: **{est_notional:.2f} {pos_ccy}** | "
                f"Tahmini Risk: **{est_risk:.2f} {pos_ccy}** | "
                f"Tahmini Hedef Kâr: **+{est_reward:.2f} {pos_ccy}**"
            )

            not_txt = st.text_input("Not (opsiyonel)", placeholder="Örn: Sabah açılış kilitli aday")
            submitted = st.form_submit_button(
                f"{side_label} Pozisyon Ekle" if can_open else "Pozisyon Açılamaz",
                disabled=not can_open,
                width="stretch",
            )

            if submitted and can_open:
                current_now = datetime.now(IST_TZ)
                still_open, _ = is_symbol_market_open(chosen_sym, resolved_grp, current_now)
                if not still_open:
                    st.error(f"{resolved_grp} piyasası kapandığı için işlem açılamadı.")
                else:
                    positions = load_portfolio()
                    new_pos = {
                        "ID": f"POS-{current_now.strftime('%Y%m%d-%H%M%S')}-{chosen_sym}",
                        "Açılış Zamanı": current_now.strftime("%Y-%m-%d %H:%M"),
                        "Kaynak Rapor": source_report_label,
                        "Grup": resolved_grp,
                        "Enstrüman": pos_label,
                        "Para Birimi": pos_ccy,
                        "Sembol": chosen_sym,
                        "Yön": signal_side,
                        "Miktar": float(qty),
                        "Giriş Fiyatı": round(float(entry_price), 6),
                        "TP": round(float(tp_price), 6),
                        "SL": round(float(sl_price), 6),
                        "Durum": "AÇIK",
                        "Kapanış Tipi": None,
                        "Çıkış Fiyatı": None,
                        "Gerçekleşen K/Z": 0.0,
                        "Not": not_txt.strip() or "portfoy_app üzerinden açıldı",
                    }
                    positions.append(new_pos)
                    save_portfolio(positions)
                    st.success(f"{pos_label} ({chosen_sym}, {side_label}, {pos_ccy}) portföye eklendi.")
                    st.rerun()

    st.subheader("3. Para Birimine Göre Portföyler")

    tab_usd, tab_try, tab_puan = st.tabs(["USD Portföy", "TRY Portföy (BIST 30)", "Endeks Puanı (PUAN)"])
    with tab_usd:
        render_currency_portfolio_tab("USD", positions, price_map, ohlc_map)
    with tab_try:
        render_currency_portfolio_tab("TRY", positions, price_map, ohlc_map)
    with tab_puan:
        render_currency_portfolio_tab("PUAN", positions, price_map, ohlc_map)


def main() -> None:
    try:
        _run_app()
    except Exception as exc:
        st.error(f"Uygulama çalışırken hata oluştu: {exc}")
        st.code(traceback.format_exc())


if __name__ == "__main__":
    main()
