from datetime import datetime
import json
from pathlib import Path
import traceback
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import pandas as pd
import streamlit as st
import yfinance as yf


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timezone, timedelta
        return timezone(timedelta(hours=3))


IST_TZ = get_ist_tz()
BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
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
    if st.button("Giriş Yap", use_container_width=True):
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
                item["Para Birimi"] = detect_currency(item.get("Sembol", ""), item.get("Grup", ""))
            if not item.get("Enstrüman"):
                item["Enstrüman"] = format_instrument_name(item.get("Sembol", ""))
        return data
    except Exception:
        return []


def save_portfolio(positions: list[dict]) -> None:
    PORTFOLIO_FILE.write_text(json.dumps(positions, ensure_ascii=False, indent=2), encoding="utf-8")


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

    fallback_groups = {
        "Kripto": ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD", "PAXG-USD"],
        "ABD Hisseleri": ["AAPL", "MSFT", "NVDA", "TSLA", "JPM", "COST", "AMD"],
        "BIST 30": ["THYAO.IS", "ASELS.IS", "GARAN.IS", "KCHOL.IS", "TUPRS.IS"],
        "Emtia": ["GC=F", "SI=F", "HG=F", "PL=F", "CL=F"],
        "Endeksler": ["^GSPC", "^GDAXI", "XU100.IS"],
    }
    rows: list[dict] = []
    date_str = datetime.now(IST_TZ).strftime("%Y-%m-%d")
    errors: list[str] = []

    for grp, syms in fallback_groups.items():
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
        except Exception as grp_exc:
            errors.append(f"{grp}: {grp_exc}")

    if rows:
        out_path = REPORT_DIR / f"screener_{date_str}.csv"
        pd.DataFrame(rows).to_csv(out_path, index=False, encoding="utf-8-sig")
        return True, f"{len(rows)} enstrüman için {out_path.name} oluşturuldu."

    err_detail = " | ".join(errors) if errors else "Bilinmeyen veri hatası"
    return False, f"Veri çekilemedi ({err_detail}; ana modül: {import_err})"


def get_available_screener_files() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


def calc_unrealized_pnl(pos: dict, current_price: float | None) -> float | None:
    if current_price is None:
        return None
    qty = float(pos.get("Miktar", 0.0))
    entry = float(pos.get("Giriş Fiyatı", 0.0))
    side = pos.get("Yön", "AL")
    return (current_price - entry) * qty if side == "AL" else (entry - current_price) * qty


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
            closed_events.append(
                f"{label} ({sym} - {side}) [{hit_reason}] @ {exit_px:.4f} -> K/Z: {realized:+.4f} {ccy}"
            )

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
        pills.append(f'<span class="legend-pill" style="background:{bg}; color:{fg};">{g}</span>')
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
                "Grup": p.get("Grup", ""),
                "Yön": p["Yön"],
                "Miktar": p["Miktar"],
                "Giriş": p["Giriş Fiyatı"],
                "Gün İçi Yüksek": round(day_high, 4) if day_high is not None else None,
                "Gün İçi Düşük": round(day_low, 4) if day_low is not None else None,
                "Son Fiyat": cur_p,
                "TP": p["TP"],
                "SL": p["SL"],
                f"Tahmini K/Z ({ccy})": round(u_pnl, 4) if u_pnl is not None else None,
                "Not": p.get("Not", ""),
            })
        st.dataframe(pd.DataFrame(open_rows), use_container_width=True, hide_index=True)

        close_id = st.selectbox(
            f"Manuel Kapatılacak {ccy} Açık Pozisyon",
            options=[p["ID"] for p in open_pos],
            key=f"close_sel_{ccy}",
        )
        target_pos = next(p for p in open_pos if p["ID"] == close_id)
        suggested_exit = float(price_map.get(target_pos["Sembol"], target_pos["Giriş Fiyatı"]))
        exit_price = st.number_input(
            f"{ccy} Manuel Çıkış Fiyatı",
            min_value=0.000001,
            value=suggested_exit,
            format="%.6f",
            key=f"exit_price_{ccy}",
        )
        if st.button(f"{close_id} Pozisyonunu Manuel Kapat ({ccy})", use_container_width=True, key=f"btn_close_{ccy}"):
            realized = calc_unrealized_pnl(target_pos, exit_price) or 0.0
            for p in positions:
                if p["ID"] == close_id:
                    p["Durum"] = "KAPALI"
                    p["Kapanış Tipi"] = "MANUEL"
                    p["Çıkış Zamanı"] = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M")
                    p["Çıkış Fiyatı"] = float(exit_price)
                    p["Gerçekleşen K/Z"] = round(realized, 6)
                    break
            save_portfolio(positions)
            st.success(f"{close_id} manuel kapatıldı. Gerçekleşen K/Z: {realized:+.4f} {ccy}")
            st.rerun()

    st.markdown(f"#### {ccy} Tüm Portföy Kayıtları")
    if ccy_pos:
        st.dataframe(pd.DataFrame(ccy_pos), use_container_width=True, hide_index=True)
    else:
        st.caption(f"{ccy} için henüz kayıt bulunmuyor.")


def prepare_screener_df(df_raw: pd.DataFrame) -> pd.DataFrame:
    df = df_raw.copy()
    if "Sembol" in df.columns and "Para Birimi" not in df.columns:
        grp_list = df["Grup"].tolist() if "Grup" in df.columns else [""] * len(df)
        df["Para Birimi"] = [detect_currency(s, g) for s, g in zip(df["Sembol"], grp_list)]
    if "Sembol" in df.columns and "Enstrüman" not in df.columns:
        df["Enstrüman"] = df["Sembol"].map(format_instrument_name)
    return df


def _run_app() -> None:
    st.set_page_config(page_title="Pozisyon Açılabilir & Portföy Paneli", layout="wide")

    if not check_password_if_configured():
        return

    dark_mode = st.sidebar.toggle("Koyu Mod (Dark Mode)", value=True)
    apply_theme_css(dark_mode)

    auto_close_enabled = st.sidebar.toggle("Otomatik TP/SL Fitil Kapatma", value=True)
    if st.sidebar.button("TP/SL Fitil Kontrolünü Şimdi Yenile", use_container_width=True):
        fetch_live_ohlc_for_symbols.clear()
        st.rerun()

    st.title("Pozisyon Açılabilir Sinyaller & Yerel Portföy Paneli")
    now_str = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M TSİ")
    st.caption(f"Kayıt dosyası: {PORTFOLIO_FILE} | Saat: {now_str}")

    files = get_available_screener_files()
    if not files:
        st.warning("raporlar/ klasöründe henüz screener_*.csv bulunamadı.")
        if st.button("Günlük Tarama Raporunu Şimdi Üret", use_container_width=True):
            with st.spinner("Piyasa verileri çekiliyor ve rapor oluşturuluyor..."):
                ok, info_msg = run_fallback_screener_to_csv()
            if ok:
                st.success(info_msg)
                st.rerun()
            else:
                st.error(info_msg)
        return

    selected_file = st.sidebar.selectbox("Kaynak Screener Raporu", options=[f.name for f in files])
    df_screen = prepare_screener_df(pd.read_csv(REPORT_DIR / selected_file))

    csv_price_map: dict[str, float] = {}
    if not df_screen.empty and "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        csv_price_map = dict(zip(df_screen["Sembol"], pd.to_numeric(df_screen["Son"], errors="coerce")))

    positions = load_portfolio()
    open_syms = tuple(sorted({p["Sembol"] for p in positions if p.get("Durum") == "AÇIK" and p.get("Sembol")}))
    ohlc_map = fetch_live_ohlc_for_symbols(open_syms) if open_syms else {}

    if auto_close_enabled and any(p.get("Durum") == "AÇIK" for p in positions):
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

    st.markdown('<div class="section-banner">1. Pozisyon Açılabilir</div>', unsafe_allow_html=True)

    available_groups = sorted(df_screen["Grup"].dropna().unique().tolist()) if "Grup" in df_screen.columns else []
    available_ccys = sorted(df_screen["Para Birimi"].dropna().unique().tolist()) if "Para Birimi" in df_screen.columns else []

    flt1, flt2 = st.columns(2)
    selected_cand_groups = flt1.multiselect("Grup Filtresi", options=available_groups, default=available_groups, key="cand_group_filter")
    selected_cand_ccys = flt2.multiselect("Para Birimi Filtresi", options=available_ccys, default=available_ccys, key="cand_ccy_filter")

    render_group_legend(selected_cand_groups or available_groups, dark_mode)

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
        st.dataframe(style_candidate_table(long_df[candidate_cols], dark_mode), use_container_width=True, hide_index=True)

    st.markdown(f"#### Short Adayları (`SAT`) — {len(short_df)} Enstrüman")
    if short_df.empty:
        st.info("Seçili filtre ve R/R kriterine uygun Short (`SAT`) adayı bulunmuyor.")
    else:
        st.dataframe(style_candidate_table(short_df[candidate_cols], dark_mode), use_container_width=True, hide_index=True)

    st.markdown('<div class="section-banner">2. Seçili Adaydan Pozisyon Aç</div>', unsafe_allow_html=True)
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

        default_side = row["Hareket"] if row.get("Hareket") in ("AL", "SAT") else "AL"
        default_entry = float(row.get("Giriş", row.get("Açılış", 0.0)))
        default_tp = float(row.get("TP", 0.0))
        default_sl = float(row.get("SL", 0.0))
        pos_ccy = row.get("Para Birimi") or detect_currency(chosen_sym, row.get("Grup", ""))
        pos_label = row.get("Enstrüman") or format_instrument_name(chosen_sym)

        with st.form("open_position_form"):
            f1, f2, f3, f4, f5 = st.columns(5)
            side = f1.selectbox("Yön", options=["AL", "SAT"], index=0 if default_side == "AL" else 1)
            qty = f2.number_input("Miktar (Adet / Lot)", min_value=0.0001, value=1.0, step=0.1, format="%.4f")
            entry_price = f3.number_input(f"Giriş Fiyatı ({pos_ccy})", min_value=0.000001, value=default_entry, format="%.6f")
            tp_price = f4.number_input(f"Hedef / TP ({pos_ccy})", min_value=0.0, value=default_tp, format="%.6f")
            sl_price = f5.number_input(f"Zarar Durdur / SL ({pos_ccy})", min_value=0.0, value=default_sl, format="%.6f")

            est_notional = qty * entry_price
            est_risk = abs(entry_price - sl_price) * qty if side == "AL" else abs(sl_price - entry_price) * qty
            est_reward = abs(tp_price - entry_price) * qty if side == "AL" else abs(entry_price - tp_price) * qty
            st.caption(
                f"Tahmini Pozisyon Büyüklüğü: **{est_notional:.2f} {pos_ccy}** | "
                f"Tahmini Risk: **{est_risk:.2f} {pos_ccy}** | "
                f"Tahmini Hedef Kâr: **+{est_reward:.2f} {pos_ccy}**"
            )

            not_txt = st.text_input("Not (opsiyonel)", placeholder="Örn: Sabah açılış kilitli aday")
            submitted = st.form_submit_button("Portföye Pozisyon Ekle", use_container_width=True)

            if submitted:
                positions = load_portfolio()
                new_pos = {
                    "ID": f"POS-{datetime.now(IST_TZ).strftime('%Y%m%d-%H%M%S')}-{chosen_sym}",
                    "Açılış Zamanı": datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M"),
                    "Kaynak Rapor": selected_file,
                    "Grup": row.get("Grup", ""),
                    "Enstrüman": pos_label,
                    "Para Birimi": pos_ccy,
                    "Sembol": chosen_sym,
                    "Yön": side,
                    "Miktar": float(qty),
                    "Giriş Fiyatı": float(entry_price),
                    "TP": float(tp_price),
                    "SL": float(sl_price),
                    "Durum": "AÇIK",
                    "Kapanış Tipi": None,
                    "Çıkış Fiyatı": None,
                    "Gerçekleşen K/Z": 0.0,
                    "Not": not_txt.strip(),
                }
                positions.append(new_pos)
                save_portfolio(positions)
                st.success(f"{pos_label} ({chosen_sym}, {side}, {pos_ccy}) portföye eklendi.")
                st.rerun()

    st.markdown('<div class="section-banner">3. Para Birimine Göre Portföyler</div>', unsafe_allow_html=True)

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
