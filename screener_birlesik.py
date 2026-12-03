import argparse
from datetime import datetime, time
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo
import pandas as pd
import plotly.graph_objects as go
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
REPORT_DIR.mkdir(exist_ok=True)

IST_TZ = ZoneInfo("Europe/Istanbul")

GROUPS: dict[str, list[str]] = {
    "Kripto": [
        "BTC-USD", "ETH-USD", "USDT-USD", "BNB-USD", "USDC-USD", "XRP-USD",
        "SOL-USD", "TRX-USD", "ZEC-USD", "DOGE-USD", "XMR-USD",
        "LEO-USD", "LINK-USD", "ADA-USD", "XLM-USD", "DAI-USD",
        "BCH-USD", "NEAR-USD", "LTC-USD", "AVAX-USD", "TON-USD",
        "PAXG-USD", "HBAR-USD", "SHIB-USD", "CRO-USD",
    ],
    "ABD Hisseleri": [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "BRK-B",
        "AVGO", "LLY", "JPM", "V", "MA", "COST", "HD", "PG", "JNJ", "ABBV",
        "BAC", "XOM", "CRM", "NFLX", "AMD", "ORCL", "TMO", "MRK", "PEP", "WMT",
        "ADBE", "ACN",
    ],
    "BIST 30": [
        "AEFES.IS", "AKBNK.IS", "ASELS.IS", "ASTOR.IS", "BIMAS.IS", "EKGYO.IS",
        "ENKAI.IS", "EREGL.IS", "FROTO.IS", "GARAN.IS", "GUBRF.IS", "ISCTR.IS",
        "KCHOL.IS", "KRDMD.IS", "MGROS.IS", "PETKM.IS", "PGSUS.IS", "SAHOL.IS",
        "SASA.IS", "SISE.IS", "TAVHL.IS", "TCELL.IS", "THYAO.IS", "TOASO.IS",
        "TTKOM.IS", "TUPRS.IS", "VAKBN.IS", "YKBNK.IS",
    ],
    "Emtia": [
        "GC=F", "SI=F", "CL=F", "BZ=F", "NG=F", "HG=F", "PL=F", "PA=F",
        "ZC=F", "ZW=F",
    ],
    "Endeksler": [
        "^GSPC", "^GDAXI", "^FTSE", "^FCHI", "^N225", "^HSI", "^KS11",
        "^BSESN", "^GSPTSE", "XU100.IS",
    ],
}


def _lock_file_for_date(date_str: str) -> Path:
    return REPORT_DIR / f"karar_kilidi_{date_str}.json"


def load_daily_locks(date_str: str) -> dict[str, dict]:
    path = _lock_file_for_date(date_str)
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_daily_locks(date_str: str, locks: dict[str, dict]) -> None:
    path = _lock_file_for_date(date_str)
    with path.open("w", encoding="utf-8") as f:
        json.dump(locks, f, ensure_ascii=False, indent=2)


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
            if sym in raw.columns.get_level_values(0):
                df = raw[sym].dropna(subset=["High", "Low", "Close"]).copy()
                if len(df) >= 5:
                    df.index = pd.to_datetime(df.index)
                    result[sym] = df
        except Exception:
            continue
    return result


def fetch_crypto_0300_ist_opens(symbols: list[str]) -> dict[str, float]:
    """Kripto sembolleri için Türkiye saatine göre 03:00 TSİ bazlı açılış (Open) değerlerini getirir."""
    opens: dict[str, float] = {}
    if not symbols:
        return opens

    try:
        raw_1h = yf.download(
            tickers=symbols,
            period="5d",
            interval="1h",
            group_by="ticker",
            auto_adjust=False,
            threads=True,
            progress=False,
        )
    except Exception:
        return opens

    if raw_1h is None or raw_1h.empty:
        return opens

    now_ist = datetime.now(IST_TZ)
    target_date = now_ist.date() if now_ist.time() >= time(3, 0) else (now_ist - pd.Timedelta(days=1)).date()

    def extract_open_for_sym(df_s: pd.DataFrame) -> float | None:
        if df_s is None or df_s.empty or "Open" not in df_s.columns:
            return None
        s_df = df_s.dropna(subset=["Open"]).copy()
        if s_df.empty:
            return None
        idx = pd.to_datetime(s_df.index)
        if idx.tz is None:
            idx_ist = idx.tz_localize("UTC").tz_convert(IST_TZ)
        else:
            idx_ist = idx.tz_convert(IST_TZ)
        s_df.index = idx_ist

        exact_03 = s_df[(s_df.index.date == target_date) & (s_df.index.hour == 3)]
        if not exact_03.empty:
            return float(exact_03["Open"].iloc[0])

        any_03 = s_df[s_df.index.hour == 3]
        if not any_03.empty:
            return float(any_03["Open"].iloc[-1])

        return float(s_df["Open"].iloc[-1])

    if len(symbols) == 1:
        val = extract_open_for_sym(raw_1h)
        if val is not None:
            opens[symbols[0]] = val
        return opens

    for sym in symbols:
        try:
            if sym in raw_1h.columns.get_level_values(0):
                val = extract_open_for_sym(raw_1h[sym])
                if val is not None:
                    opens[sym] = val
        except Exception:
            continue

    return opens


def compute_opening_decision(
    group: str,
    sym: str,
    df: pd.DataFrame,
    crypto_0300_open: float | None = None,
) -> dict | None:
    """Açılış itibarıyla (gün içi son fiyat yerine açılış fiyatı referansıyla) sabit kararı üretir."""
    if len(df) < 5:
        return None

    last_5 = df.iloc[-5:]
    h5 = float(last_5["High"].max())
    l5 = float(last_5["Low"].min())
    last_close = float(df["Close"].iloc[-1])
    as_of_date = df.index[-1].strftime("%Y-%m-%d")

    if group == "Kripto" and crypto_0300_open is not None:
        open_price = float(crypto_0300_open)
    else:
        open_price = float(df["Open"].iloc[-1]) if "Open" in df.columns else last_close

    # Açılışta verilen trade kararı açılış fiyatına (open_price) göre sabitlenir
    ref_price = open_price

    pivot = (h5 + l5 + ref_price) / 3.0
    mid = (h5 + l5) / 2.0
    diff = mid - pivot

    dpr_5_high = (pivot - diff) if ref_price > pivot else mid
    dpr_5_low = (pivot - diff) if ref_price < pivot else mid

    last_dt = df.index[-1]
    cur_month_df = df[(df.index.year == last_dt.year) & (df.index.month == last_dt.month)]
    mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else df.iloc[-1]
    mor_high = float(mor_base["High"])
    mor_low = float(mor_base["Low"])

    if ref_price > mor_high:
        trend, trend_score = "YÜKSELİŞ", 10
    elif ref_price < mor_low:
        trend, trend_score = "DÜŞÜŞ", -1
    else:
        trend, trend_score = "NÖTR", 0

    if ref_price > dpr_5_high:
        signal, sig_score = "AL", 10
    elif ref_price < dpr_5_low:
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
        "Grup": group,
        "Sembol": sym,
        "Tarih": as_of_date,
        "Açılış": round(open_price, 6),
        "Son": round(last_close, 6),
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


def evaluate_symbol(
    group: str,
    sym: str,
    df: pd.DataFrame,
    crypto_0300_open: float | None = None,
    locks: dict[str, dict] | None = None,
) -> dict | None:
    """Açılışta kilitlenmiş karar varsa onu korur; yoksa açılış itibarıyla yeni kilitli kararı üretir."""
    fresh = compute_opening_decision(group, sym, df, crypto_0300_open=crypto_0300_open)
    if fresh is None:
        return None

    lock_key = f"{group}::{sym}::{fresh['Tarih']}"
    if locks is not None and lock_key in locks:
        locked_rec = dict(locks[lock_key])
        # Gün içi bilgi amaçlı Son fiyat güncellenebilir; karar/seviyeler açılışta kilitlendiği gibi kalır
        locked_rec["Son"] = fresh["Son"]
        return locked_rec

    if locks is not None:
        locks[lock_key] = dict(fresh)
    return fresh


def run_daily_screener(
    selected_groups: list[str] | None = None,
    save_files: bool = True,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    groups_to_run = selected_groups if selected_groups else list(GROUPS.keys())
    all_rows: list[dict] = []
    ohlc_lookup: dict[str, pd.DataFrame] = {}

    today_str = datetime.now(IST_TZ).strftime("%Y-%m-%d")
    locks = load_daily_locks(today_str)
    locks_updated = False

    for grp in groups_to_run:
        syms = GROUPS.get(grp, [])
        ohlc_map = fetch_daily_batch(syms)
        crypto_opens = fetch_crypto_0300_ist_opens(syms) if grp == "Kripto" else {}

        for sym in syms:
            if sym in ohlc_map:
                ohlc_lookup[sym] = ohlc_map[sym]
                lock_key = f"{grp}::{sym}::{ohlc_map[sym].index[-1].strftime('%Y-%m-%d')}"
                had_lock = lock_key in locks
                rec = evaluate_symbol(
                    group=grp,
                    sym=sym,
                    df=ohlc_map[sym],
                    crypto_0300_open=crypto_opens.get(sym),
                    locks=locks,
                )
                if rec is not None:
                    if not had_lock:
                        locks_updated = True
                    all_rows.append(rec)

    if locks_updated:
        save_daily_locks(today_str, locks)

    df_out = pd.DataFrame(all_rows)
    if save_files and not df_out.empty:
        csv_path = REPORT_DIR / f"screener_{today_str}.csv"
        xlsx_path = REPORT_DIR / f"screener_{today_str}.xlsx"
        df_out.to_csv(csv_path, index=False, encoding="utf-8-sig")
        try:
            df_out.to_excel(xlsx_path, index=False)
        except Exception:
            pass
    return df_out, ohlc_lookup


def list_saved_reports() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


def run_dashboard() -> None:
    import streamlit as st

    @st.cache_data(ttl=900)
    def cached_scan(groups_tuple: tuple[str, ...]) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
        return run_daily_screener(
            selected_groups=list(groups_tuple),
            save_files=False,
        )

    st.set_page_config(page_title="Birleşik Çoklu Piyasa Screener", layout="wide")
    st.title("Birleşik Çoklu Piyasa Günlük Runner & Dashboard")

    now_ist = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M TSİ")
    st.caption(
        f"Son senkronizasyon: {now_ist} | Kripto baz saat: 03:00 TSİ | "
        "Kararlar açılışta kilitlenir (gün içi değişmez)"
    )

    with st.sidebar:
        st.header("1. Enstrüman Grupları")
        selected_groups = st.multiselect(
            "Grubu Seç / Filtrele",
            options=list(GROUPS.keys()),
            default=["Kripto", "ABD Hisseleri", "BIST 30", "Emtia", "Endeksler"],
        )

        st.header("2. Sinyal & R/R Filtresi")
        action_filter = st.multiselect(
            "Hareket Filtresi",
            options=["AL", "SAT", "BEKLE"],
            default=["AL", "SAT", "BEKLE"],
        )
        min_rr = st.slider("Minimum Risk/Getiri (R/R)", 0.0, 5.0, 1.5, 0.1)

        st.header("3. Günlük Rapor & Arşiv")
        if st.button("Günlük Raporu Şimdi Kaydet (CSV/XLSX)", width="stretch"):
            saved_df, _ = run_daily_screener(
                selected_groups=selected_groups or list(GROUPS.keys()),
                save_files=True,
            )
            st.success(f"Kaydedildi ({len(saved_df)} satır).")

        saved_files = list_saved_reports()
        archive_choice = st.selectbox(
            "Kayıtlı Günlük Raporlar",
            options=["Canlı Tarama"] + [f.name for f in saved_files],
        )

    if not selected_groups and archive_choice == "Canlı Tarama":
        st.warning("Lütfen en az bir enstrüman grubu seçin.")
        return

    if archive_choice != "Canlı Tarama":
        df_screen = pd.read_csv(REPORT_DIR / archive_choice)
        if selected_groups and "Grup" in df_screen.columns:
            df_screen = df_screen[df_screen["Grup"].isin(selected_groups)]
        ohlc_lookup: dict[str, pd.DataFrame] = {}
    else:
        df_screen, ohlc_lookup = cached_scan(tuple(selected_groups))

    if df_screen.empty:
        st.info("Seçili kriterlere uygun veri bulunamadı.")
        return

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Taranan Enstrüman", len(df_screen))
    m2.metric("Aktif AL", int((df_screen["Hareket"] == "AL").sum()))
    m3.metric("Aktif SAT", int((df_screen["Hareket"] == "SAT").sum()))
    m4.metric("İdeal+ R/R (≥1.5)", int((df_screen["R/R"] >= 1.5).sum()))

    if "Grup" in df_screen.columns:
        grp_summary = (
            df_screen.groupby("Grup", as_index=False)
            .agg(
                Toplam=("Sembol", "count"),
                AL=("Hareket", lambda x: int((x == "AL").sum())),
                SAT=("Hareket", lambda x: int((x == "SAT").sum())),
                BEKLE=("Hareket", lambda x: int((x == "BEKLE").sum())),
                Ort_RR=("R/R", "mean"),
            )
        )
        grp_summary["Ort_RR"] = grp_summary["Ort_RR"].round(2)
        st.subheader("Grup Bazlı Özet")
        st.dataframe(grp_summary, width="stretch", hide_index=True)

    filtered = df_screen[
        df_screen["Hareket"].isin(action_filter) & (df_screen["R/R"] >= min_rr)
    ].sort_values(by=["Grup", "Hareket", "R/R"], ascending=[True, True, False])

    st.subheader("Filtrelenmiş Screener Raporu (Açılışta Kilitlenen Kararlar)")
    st.dataframe(filtered, width="stretch", hide_index=True)

    st.download_button(
        label="Filtrelenmiş Raporu CSV İndir",
        data=filtered.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"screener_filtreli_{datetime.now(IST_TZ).strftime('%Y-%m-%d')}.csv",
        mime="text/csv",
    )

    if not filtered.empty and ohlc_lookup:
        available_syms = [s for s in filtered["Sembol"].tolist() if s in ohlc_lookup]
        if available_syms:
            selected_sym = st.selectbox("Grafik İnceleme İçin Enstrüman Seçin", available_syms)
            row = filtered[filtered["Sembol"] == selected_sym].iloc[0]
            hist = ohlc_lookup[selected_sym].tail(40)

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

            # Tüm yatay çizgiler (Açılış, Giriş, TP, SL, Pivot, MOR Üst, MOR Alt) görünür kalır
            all_lines = [
                ("Açılış", row["Açılış"], "#0891b2"),
                ("Giriş", row["Giriş"], "#2563eb"),
                ("TP", row["TP"], "#16a34a"),
                ("SL", row["SL"], "#dc2626"),
                ("Pivot", row["Pivot"], "#ea580c"),
                ("MOR Üst", row["MOR Üst"], "#7c3aed"),
                ("MOR Alt", row["MOR Alt"], "#7c3aed"),
            ]

            for _, val, col in all_lines:
                fig.add_shape(
                    type="line",
                    x0=hist.index[0],
                    x1=last_dt,
                    y0=val,
                    y1=val,
                    line=dict(color=col, width=1.4, dash="dash"),
                )

            # Yalnızca Giriş, SL ve TP için kutusuz salt yazı (son mumun sağında)
            text_labels = [
                ("Giriş", row["Giriş"], "#2563eb"),
                ("SL", row["SL"], "#dc2626"),
                ("TP", row["TP"], "#16a34a"),
            ]

            for label_txt, val, col in text_labels:
                fig.add_annotation(
                    x=last_dt + (bar_step * 0.4),
                    y=val,
                    text=f"{label_txt}: {val}",
                    showarrow=False,
                    xanchor="left",
                    yanchor="middle",
                    font=dict(size=12, color=col),
                )

            fig.update_layout(
                height=520,
                xaxis_rangeslider_visible=False,
                xaxis=dict(range=[hist.index[0] - bar_step, right_pad]),
                title=f"{selected_sym} ({row['Grup']}) — {row['Hareket']} | Açılış: {row['Açılış']} | R/R: {row['R/R']}",
                margin=dict(r=140),
            )
            st.plotly_chart(fig, width="stretch")


def is_running_under_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx() is not None
    except Exception:
        return False


def main_cli_or_streamlit() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--run-once", action="store_true", help="Raporu kaydedip terminalde yazdırır")
    args, _ = parser.parse_known_args()

    if args.run_once:
        df_res, _ = run_daily_screener(save_files=True)
        print(f"Toplam taranan enstrüman: {len(df_res)}")
        if not df_res.empty:
            print(df_res[["Grup", "Sembol", "Açılış", "Son", "Trend", "Sinyal", "Hareket", "R/R"]].to_string(index=False))
        return

    if is_running_under_streamlit():
        run_dashboard()
        return

    cmd = [sys.executable, "-m", "streamlit", "run", str(Path(__file__).resolve())]
    raise SystemExit(__import__("subprocess").call(cmd))


if __name__ == "__main__":
    main_cli_or_streamlit()