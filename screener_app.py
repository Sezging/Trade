from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from daily_runner import (
    GROUPS,
    REPORT_DIR,
    evaluate_symbol,
    fetch_daily_batch,
    normalize_group,
    run_daily_screener,
)


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timedelta, timezone
        return timezone(timedelta(hours=3))


IST = get_ist_tz()


@st.cache_data(ttl=900)
def cached_batch(symbols: tuple[str, ...]) -> dict[str, pd.DataFrame]:
    return fetch_daily_batch(list(symbols))


def list_saved_reports() -> list[Path]:
    return sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)


def main():
    st.set_page_config(page_title="Çoklu Piyasa Pivot & MOR Screener", layout="wide")
    st.title("Çoklu Piyasa Günlük Screener & Dashboard")

    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M TSİ")
    st.caption(f"Son senkronizasyon zamanı: {now_ist}")

    with st.sidebar:
        st.header("1. Enstrüman Grupları")
        selected_groups = st.multiselect(
            "Grubu Seç / Filtrele",
            options=list(GROUPS.keys()),
            default=list(GROUPS.keys()),
        )

        st.header("2. Sinyal & R/R Filtresi")
        action_filter = st.multiselect(
            "Hareket Filtresi",
            options=["AL", "SAT", "BEKLE"],
            default=["AL", "SAT", "BEKLE"],
        )
        min_rr = st.slider("Minimum Risk/Getiri (R/R)", 0.0, 5.0, 1.70, 0.05)

        st.header("3. Günlük Rapor & Arşiv")
        if st.button("Günlük Raporu Şimdi Kaydet (CSV/XLSX)", width="stretch"):
            saved_df = run_daily_screener(
                selected_groups=selected_groups or list(GROUPS.keys()),
            )
            st.success(f"Kaydedildi ({len(saved_df)} satır).")

        saved_files = list_saved_reports()
        archive_choice = st.selectbox(
            "Kayıtlı Günlük Raporlar",
            options=["Canlı Tarama"] + [f.name for f in saved_files],
        )

    norm_groups = [normalize_group(g) for g in selected_groups]

    if not norm_groups and archive_choice == "Canlı Tarama":
        st.warning("Lütfen en az bir enstrüman grubu seçin.")
        return

    if archive_choice != "Canlı Tarama":
        df_screen = pd.read_csv(REPORT_DIR / archive_choice)
        if "Grup" in df_screen.columns:
            df_screen["Grup"] = df_screen["Grup"].map(normalize_group)
            if norm_groups:
                df_screen = df_screen[df_screen["Grup"].isin(norm_groups)]
        ohlc_lookup: dict[str, pd.DataFrame] = {}
    else:
        rows: list[dict] = []
        ohlc_lookup = {}
        for grp in norm_groups:
            syms = tuple(GROUPS.get(grp, []))
            batch = cached_batch(syms)
            for s in syms:
                if s in batch:
                    ohlc_lookup[s] = batch[s]
                    rec = evaluate_symbol(group=grp, sym=s, df=batch[s])
                    if rec is not None:
                        rows.append(rec)
        df_screen = pd.DataFrame(rows)

    if df_screen.empty:
        st.info("Seçili kriterlere uygun veri bulunamadı.")
        return

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Taranan Enstrüman", len(df_screen))
    m2.metric("Aktif AL", int((df_screen["Hareket"] == "AL").sum()))
    m3.metric("Aktif SAT", int((df_screen["Hareket"] == "SAT").sum()))
    m4.metric("R/R ≥ 1.70", int((df_screen["R/R"] >= 1.70).sum()))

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

    st.subheader("Filtrelenmiş Screener Raporu")
    st.dataframe(filtered, width="stretch", hide_index=True)

    st.download_button(
        label="Filtrelenmiş Raporu CSV İndir",
        data=filtered.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"screener_filtreli_{datetime.now(IST).strftime('%Y-%m-%d')}.csv",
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

            levels = [
                ("Giriş", row["Giriş"], "#2563eb"),
                ("TP", row["Kâr Al (TP)"], "#16a34a"),
                ("SL", row["Zarar Durdur (SL)"], "#dc2626"),
                ("Pivot", row["Pivot"], "#ea580c"),
                ("MOR Üst", row["MOR Üst"], "#7c3aed"),
                ("MOR Alt", row["MOR Alt"], "#7c3aed"),
            ]

            for label_txt, val, col in levels:
                fig.add_shape(
                    type="line",
                    x0=hist.index[0],
                    x1=last_dt,
                    y0=val,
                    y1=val,
                    line=dict(color=col, width=1.4, dash="dash"),
                )
            for label_txt, val, col in [
                ("Giriş", row["Giriş"], "#2563eb"),
                ("SL", row["Zarar Durdur (SL)"], "#dc2626"),
                ("TP", row["Kâr Al (TP)"], "#16a34a"),
            ]:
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
                title=f"{selected_sym} ({row['Grup']}) — {row['Hareket']} | R/R: {row['R/R']}",
                margin=dict(r=140),
            )
            st.plotly_chart(fig, width="stretch")


if __name__ == "__main__":
    main()