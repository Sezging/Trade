from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
import yfinance as yf

IST_TZ = ZoneInfo("Europe/Istanbul")
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(exist_ok=True)
PORTFOLIO_FILE = REPORT_DIR / "portfoy_test.json"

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
    "LINK-USD": "Chainlink",
    "ADA-USD": "Cardano",
    "XLM-USD": "Stellar",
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

GROUP_PALETTE_DARK: dict[str, tuple[str, str]] = {
    "Kripto": ("rgba(245, 158, 11, 0.16)", "#fbbf24"),
    "ABD Hisseleri": ("rgba(59, 130, 246, 0.16)", "#60a5fa"),
    "BIST 30": ("rgba(244, 63, 94, 0.16)", "#fb7185"),
    "Emtia": ("rgba(16, 185, 129, 0.16)", "#34d399"),
    "Endeksler": ("rgba(168, 85, 247, 0.16)", "#c084fc"),
}

GROUP_PALETTE_LIGHT: dict[str, tuple[str, str]] = {
    "Kripto": ("#fef3c7", "#92400e"),
    "ABD Hisseleri": ("#dbeafe", "#1e40af"),
    "BIST 30": ("#ffe4e6", "#9f1239"),
    "Emtia": ("#d1fae5", "#065f46"),
    "Endeksler": ("#f3e8ff", "#6b21a8"),
}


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
    s = str(sym or "").strip()
    if s in INSTRUMENT_LABELS:
        return INSTRUMENT_LABELS[s]
    if s.endswith("-USD"):
        return s.replace("-USD", "")
    if s.endswith(".IS"):
        return s.replace(".IS", "")
    return s


def detect_currency(sym: str, grp: str = "") -> str:
    s = str(sym or "").upper()
    if s.endswith(".IS") or "BIST" in str(grp).upper():
        return "TRY"
    if str(grp) == "Endeksler" or s.startswith("^"):
        return "PUAN"
    return "USD"


def load_portfolio() -> list[dict]:
    if not PORTFOLIO_FILE.exists():
        return []
    try:
        data = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        for item in data:
            if not item.get("Para Birimi"):
                item["Para Birimi"] = detect_currency(
                    item.get("Sembol", ""),
                    item.get("Grup", ""),
                )
            if not item.get("Enstrüman"):
                item["Enstrüman"] = format_instrument_name(item.get("Sembol", ""))
        return data
    except Exception:
        return []


def save_portfolio(positions: list[dict]) -> None:
    PORTFOLIO_FILE.write_text(
        json.dumps(positions, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def run_fallback_screener_to_csv() -> tuple[bool, str]:
    try:
        from screener_birlesik import run_daily_screener

        df_res, _ = run_daily_screener(save_files=True)
        if df_res is not None and not df_res.empty:
            return True, f"{len(df_res)} enstrüman taranıp CSV kaydedildi."
        import_err = "run_daily_screener boş veri döndürdü."
    except Exception as exc:
        import_err = str(exc)

    try:
        fallback_groups = {
            "Kripto": ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD", "PAXG-USD"],
            "ABD Hisseleri": ["AAPL", "MSFT", "NVDA", "TSLA", "JPM", "COST", "AMD"],
            "BIST 30": ["THYAO.IS", "ASELS.IS", "GARAN.IS", "KCHOL.IS", "TUPRS.IS"],
            "Emtia": ["GC=F", "SI=F", "HG=F", "PL=F", "CL=F"],
            "Endeksler": ["^GSPC", "^GDAXI", "XU100.IS"],
        }
        rows: list[dict] = []
        date_str = datetime.now(IST_TZ).strftime("%Y-%m-%d")

        for grp, syms in fallback_groups.items():
            raw = yf.download(
                tickers=syms,
                period="65d",
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                threads=True,
                progress=False,
            )
            if raw is None or raw.empty:
                continue

            for sym in syms:
                try:
                    if len(syms) > 1:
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
                    if "Open" in df_s.columns:
                        open_px = float(df_s["Open"].iloc[-1])
                    else:
                        open_px = last_close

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

                    if sig in ("AL", "SAT"):
                        direction = sig
                    else:
                        direction = "SAT" if trend == "DÜŞÜŞ" else "AL"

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
                        "Tarih": df_s.index[-1].strftime("%Y-%m-%d"),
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
                    })
                except Exception:
                    continue

        if rows:
            out_path = REPORT_DIR / f"screener_{date_str}.csv"
            pd.DataFrame(rows).to_csv(out_path, index=False, encoding="utf-8-sig")
            msg = (
                f"Yedek tarayıcı {len(rows)} enstrüman için "
                f"{out_path.name} oluşturdu. (Önceki: {import_err})"
            )
            return True, msg
        return False, f"Veri çekilemedi ({import_err})."
    except Exception as exc2:
        return False, f"Tarama hatası: {exc2} (Önceki: {import_err})"


def get_available_screener_files() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


def calc_unrealized_pnl(pos: dict, current_price: float | None) -> float | None:
    if current_price is None:
        return None
    qty = float(pos.get("Miktar", 0.0))
    entry = float(pos.get("Giriş Fiyatı", 0.0))
    side = pos.get("Yön", "AL")
    if side == "AL":
        return (current_price - entry) * qty
    return (entry - current_price) * qty


@st.cache_data(ttl=180)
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
            threads=True,
            progress=False,
        )
    except Exception:
        return result

    if raw is None or raw.empty:
        return result

    if len(symbols) == 1:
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
        if pos.get("Durum") != "AÇIK":
            continue

        sym = str(pos.get("Sembol", ""))
        side = str(pos.get("Yön", "AL")).upper()
        tp = float(pos.get("TP", 0.0))
        sl = float(pos.get("SL", 0.0))
        ccy = pos.get("Para Birimi") or detect_currency(sym, pos.get("Grup", ""))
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
            last_px = float(live_price_map[sym])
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
            ev_txt = (
                f"{label} ({sym} - {side}) [{hit_reason}] "
                f"@ {exit_px:.4f} -> K/Z: {realized:+.4f} {ccy}"
            )
            closed_events.append(ev_txt)

    if changed:
        save_portfolio(positions)

    return positions, closed_events, live_price_map


def apply_theme_css(dark_mode: bool) -> None:
    if dark_mode:
        bg_app, bg_card, bg_sidebar = "#0b1120", "#111827", "#0f172a"
        text_main, text_muted = "#f1f5f9", "#94a3b8"
        border_col = "rgba(148, 163, 184, 0.18)"
    else:
        bg_app, bg_card, bg_sidebar = "#f8fafc", "#ffffff", "#f1f5f9"
        text_main, text_muted = "#0f172a", "#475569"
        border_col = "rgba(15, 23, 42, 0.12)"

    st.markdown(
        f"""
        <style>
            .stApp {{ background-color: {bg_app}; color: {text_main}; }}
            [data-testid="stSidebar"] {{ background-color: {bg_sidebar}; border-right: 1px solid {border_col}; }}
            [data-testid="stMetric"] {{
                background-color: {bg_card};
                border: 1px solid {border_col};
                border-radius: 12px;
                padding: 14px 16px;
            }}
            [data-testid="stMetricLabel"] {{ color: {text_muted}; }}
            .section-banner {{
                background: {bg_card};
                border: 1px solid {border_col};
                border-left: 5px solid #38bdf8;
                border-radius: 10px;
                padding: 10px 16px;
                margin: 14px 0 10px 0;
                font-weight: 600;
            }}
            .legend-pill {{
                display: inline-block;
                padding: 4px 10px;
                border-radius: 999px;
                font-size: 12px;
                font-weight: 600;
                margin-right: 6px;
                margin-bottom: 6px;
                border: 1px solid {border_col};
            }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def style_candidate_table(df_in: pd.DataFrame, dark_mode: bool):
    palette = GROUP_PALETTE_DARK if dark_mode else GROUP_PALETTE_LIGHT
    default_bg = "rgba(148, 163, 184, 0.10)" if dark_mode else "#f1f5f9"
    default_fg = "#e2e8f0" if dark_mode else "#1e293b"
    rr_fg = "#86efac" if dark_mode else "#166534"

    def _row_style(row: pd.Series) -> list[str]:
        grp = str(row.get("Grup", ""))
        bg, fg = palette.get(grp, (default_bg, default_fg))
        styles = []
        for col in row.index:
            if col == "Grup":
                styles.append(f"background-color: {bg}; color: {fg}; font-weight: 700;")
            elif col == "Enstrüman":
                styles.append(f"background-color: {bg}; font-weight: 600;")
            elif col == "R/R":
                styles.append(f"background-color: {bg}; color: {rr_fg}; font-weight: 700;")
            else:
                styles.append(f"background-color: {bg};")
        return styles

    fmt_map = {c: "{:.4f}" for c in ["Açılış", "Son", "Giriş", "TP", "SL"] if c in df_in.columns}
    if "R/R" in df_in.columns:
        fmt_map["R/R"] = "{:.2f}"
    return df_in.style.apply(_row_style, axis=1).format(fmt_map, na_rep="-")


def render_group_legend(groups: list[str], dark_mode: bool) -> None:
    palette = GROUP_PALETTE_DARK if dark_mode else GROUP_PALETTE_LIGHT
    default_bg = "rgba(148, 163, 184, 0.12)" if dark_mode else "#f1f5f9"
    default_fg = "#e2e8f0" if dark_mode else "#1e293b"
    pills = []
    for g in groups:
        bg, fg = palette.get(g, (default_bg, default_fg))
        pills.append(
            f'<span class="legend-pill" style="background:{bg}; color:{fg};">{g}</span>'
        )
    if pills:
        st.markdown("".join(pills), unsafe_allow_html=True)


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
    open_pos = [p for p in ccy_pos if p.get("Durum") == "AÇIK"]
    closed_pos = [p for p in ccy_pos if p.get("Durum") == "KAPALI"]

    realized_total = sum(float(p.get("Gerçekleşen K/Z", 0.0)) for p in closed_pos)
    unrealized_values = []
    for p in open_pos:
        val = calc_unrealized_pnl(p, price_map.get(p.get("Sembol")))
        if val is not None:
            unrealized_values.append(val)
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
            if df_s is not None and not df_s.empty:
                day_high = float(df_s["High"].iloc[-1])
                day_low = float(df_s["Low"].iloc[-1])
            else:
                day_high, day_low = None, None

            open_rows.append({
                "ID": p["ID"],
                "Enstrüman": p.get("Enstrüman") or format_instrument_name(sym),
                "Sembol": sym,
                "Grup": p.get("Grup", ""),
                "Yön": p["Yön"],
                "Miktar": p["Miktar"],
