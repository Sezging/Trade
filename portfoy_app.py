from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from screener_birlesik import (
    GROUPS,
    IST,
    PORTFOLIO_FILE,
    REPORT_DIR,
    build_trade_results_df,
    close_open_position_by_id,
    detect_currency,
    evaluate_symbol_with_single_daily_lock,
    fetch_crypto_03_opens_batch,
    fetch_daily_batch,
    get_screener_signal_direction,
    is_crypto_0300_window_ready,
    is_market_open_for_group,
    is_symbol_market_open,
    is_today_report_file,
    list_saved_reports,
    load_daily_lock,
    load_portfolio_records,
    normalize_group,
    open_new_position,
    render_portfolio_summary_cards,
    run_daily_screener,
    safe_float,
    save_daily_lock,
    today_report_filename,
    update_live_wicks_in_csv,
)


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        from datetime import timedelta, timezone
        return timezone(timedelta(hours=3))


IST_TZ = IST or get_ist_tz()


@st.cache_data(ttl=300, show_spinner=False)
def cached_batch(symbols: tuple[str, ...], period: str = "65d") -> dict[str, pd.DataFrame]:
    return fetch_daily_batch(list(symbols), period=period)


def _live_scan_with_lock(
    norm_groups: list[str],
    now_ist: datetime,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    run_date_str = now_ist.strftime("%Y-%m-%d")
    lock_bundle = load_daily_lock(run_date_str)
    entries: dict[str, dict] = lock_bundle["entries"]  # type: ignore[assignment]
    prev_entry_count = len(entries)

    crypto_03_ready = is_crypto_0300_window_ready(now_ist)
    crypto_03_map: dict[str, float] = {}
    if "Kripto" in norm_groups and crypto_03_ready:
        crypto_03_map = fetch_crypto_03_opens_batch(GROUPS.get("Kripto", []), now_ist)

    rows: list[dict] = []
    ohlc_lookup: dict[str, pd.DataFrame] = {}

    for grp in norm_groups:
        allow_new = True if grp != "Kripto" else crypto_03_ready
        syms = GROUPS.get(grp, [])
        batch = cached_batch(tuple(syms), period="65d")
        for s in syms:
            df_s = batch.get(s, pd.DataFrame())
            if not df_s.empty:
                ohlc_lookup[s] = df_s
            rec = evaluate_symbol_with_single_daily_lock(
                group=grp,
                sym=s,
                df=df_s,
                run_date_str=run_date_str,
                now_ist=now_ist,
                entries=entries,
                crypto_03_open=crypto_03_map.get(s) if grp == "Kripto" else None,
                allow_new_lock=allow_new,
            )
            if rec is not None:
                rows.append(rec)

    if len(entries) != prev_entry_count:
        save_daily_lock(run_date_str, {"single_run_day": run_date_str, "entries": entries})

    return pd.DataFrame(rows), ohlc_lookup


def _render_position_section(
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
        key="app_pos_open_sym",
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
        st.info(f"{chosen_sym} için tarama sonucu aktif Long/Short yönü üretmediği için pozisyon açılamaz.")

    with st.form(key="app_open_position_form", clear_on_submit=False):
        c1, c2, c3, c4 = st.columns(4)
        qty_val = c1.number_input("Miktar", min_value=0.0001, value=1.0, step=0.1, format="%.4f")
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

        btn_txt = f"{side_text} Pozisyon Aç" if has_valid_signal else "Pozisyon Açılamaz"
        submitted = st.form_submit_button(
            btn_txt,
            type="primary",
            disabled=not bool(mkt_open and has_valid_signal),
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
                note="screener_app üzerinden tarama yönüne göre açıldı",
                now_ist=now_ist,
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    positions = load_portfolio_records()
    open_positions = [p for p in positions if str(p.get("Durum", "")).upper() == "AÇIK"]
    if open_positions:
        st.markdown("#### Açık Pozisyonu Manuel Kapat")
        open_labels = {
            f"{p.get('ID')} | {p.get('Sembol')} ({p.get('Yön')}) x{p.get('Miktar')} @ {p.get('Giriş Fiyatı')}": str(p.get("ID"))
            for p in open_positions
        }
        k1, k2, k3 = st.columns([2.5, 1.2, 1.3])
        selected_open_lbl = k1.selectbox("Açık Pozisyon Seç", options=list(open_labels.keys()), key="app_close_pos_sel")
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
            key="app_close_exit_px",
        )
        if k3.button("Seçili Pozisyonu Kapat", width="stretch"):
            ok_c, msg_c = close_open_position_by_id(chosen_pos_id, float(exit_val), now_ist)
            if ok_c:
                st.success(msg_c)
                st.rerun()
            else:
                st.error(msg_c)


def main() -> None:
    st.set_page_config(page_title="Çoklu Piyasa Pivot & MOR Screener", layout="wide")
    st.title("Çoklu Piyasa Günlük Screener & Dashboard")

    now_ist = datetime.now(IST_TZ)
    today_csv_name = today_report_filename(now_ist)
    mkt_badges = " | ".join(
        f"{g}: {'AÇIK' if is_market_open_for_group(g, now_ist) else 'KAPALI'}"
        for g in GROUPS
    )
    st.caption(f"Son senkronizasyon zamanı: {now_ist.strftime('%Y-%m-%d %H:%M TSİ')} | {mkt_badges}")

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
            default=["AL", "SAT"],
        )
        min_rr = st.slider("Minimum Risk/Getiri (R/R)", 0.0, 5.0, 1.70, 0.05)

        st.header("3. Günlük Rapor & Arşiv")
        if st.button("Günlük Raporu Şimdi Kaydet (CSV/XLSX)", width="stretch"):
            saved_df, out_csv = run_daily_screener(
                selected_groups=selected_groups or list(GROUPS.keys()),
                save_files=True,
            )
            cached_batch.clear()
            st.success(f"Kaydedildi: {out_csv.name if out_csv else '-'} ({len(saved_df)} satır).")
            st.rerun()

        saved_files = list_saved_reports()
        archive_choice = st.selectbox(
            "Kayıtlı Günlük Raporlar",
            options=["Canlı Tarama"] + [f.name for f in saved_files],
        )

        is_today_selected = archive_choice != "Canlı Tarama" and is_today_report_file(archive_choice, now_ist)
        if st.button(
            "Canlı Fiyat & Fitil Kontrolü Yap",
            width="stretch",
            disabled=not is_today_selected,
            help=f"Yalnızca bugünün dosyasında ({today_csv_name}) çalışır.",
        ):
            try:
                update_live_wicks_in_csv(REPORT_DIR / archive_choice, now_ist)
                cached_batch.clear()
                st.success(f"Fitil ve son fiyat sütunları güncellendi: {archive_choice}")
                st.rerun()
            except ValueError as err:
                st.warning(str(err))

        st.header("4. Portföy Büyüklük Ayarı")
        initial_capital = st.number_input(
            "Başlangıç Portföy Büyüklüğü",
            min_value=100.0,
            value=10000.0,
            step=500.0,
            format="%.2f",
        )

    norm_groups = [normalize_group(g) for g in selected_groups]

    if not norm_groups and archive_choice == "Canlı Tarama":
        st.warning("Lütfen en az bir enstrüman grubu seçin.")
        return

    ohlc_lookup: dict[str, pd.DataFrame] = {}
    if archive_choice != "Canlı Tarama":
        df_screen = pd.read_csv(REPORT_DIR / archive_choice)
        if "Piyasa Durumu" in df_screen.columns and "Piyasa" not in df_screen.columns:
            df_screen = df_screen.rename(columns={"Piyasa Durumu": "Piyasa"})
        if "Grup" in df_screen.columns:
            df_screen["Grup"] = df_screen["Grup"].astype(str).map(normalize_group)
            if norm_groups:
                df_screen = df_screen[df_screen["Grup"].isin(norm_groups)]
    else:
        df_screen, ohlc_lookup = _live_scan_with_lock(norm_groups, now_ist)

    if df_screen.empty:
        st.info("Seçili kriterlere uygun veri bulunamadı.")
        return

    rr_all = pd.to_numeric(df_screen["R/R"], errors="coerce") if "R/R" in df_screen.columns else pd.Series(dtype=float)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Taranan Enstrüman", len(df_screen))
    m2.metric("Aktif AL", int((df_screen["Hareket"] == "AL").sum()) if "Hareket" in df_screen.columns else 0)
    m3.metric("Aktif SAT", int((df_screen["Hareket"] == "SAT").sum()) if "Hareket" in df_screen.columns else 0)
    m4.metric(f"R/R ≥ {min_rr:.2f}", int((rr_all >= min_rr).sum()) if not rr_all.empty else 0)

    if "Grup" in df_screen.columns and "Hareket" in df_screen.columns:
        grp_df = df_screen.copy()
        grp_df["_rr"] = pd.to_numeric(grp_df["R/R"], errors="coerce").fillna(0.0) if "R/R" in grp_df.columns else 0.0
        grp_summary = (
            grp_df.groupby("Grup", as_index=False)
            .agg(
                Toplam=("Sembol", "count"),
                AL=("Hareket", lambda x: int((x == "AL").sum())),
                SAT=("Hareket", lambda x: int((x == "SAT").sum())),
                BEKLE=("Hareket", lambda x: int((x == "BEKLE").sum())),
                Ort_RR=("_rr", "mean"),
            )
        )
        grp_summary["Ort_RR"] = grp_summary["Ort_RR"].round(2)
        st.subheader("Grup Bazlı Özet")
        st.dataframe(grp_summary, width="stretch", hide_index=True)

    filtered = df_screen.copy()
    if "Hareket" in filtered.columns and action_filter:
        filtered = filtered[filtered["Hareket"].isin(action_filter)]
    if "R/R" in filtered.columns:
        rr_f = pd.to_numeric(filtered["R/R"], errors="coerce")
        filtered = filtered[rr_f >= min_rr]
        filtered = filtered.sort_values(by=["Grup", "Hareket", "R/R"], ascending=[True, True, False])

    st.subheader("Filtrelenmiş Screener Raporu")
    st.dataframe(filtered, width="stretch", hide_index=True)

    st.download_button(
        label="Filtrelenmiş Raporu CSV İndir",
        data=filtered.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"screener_filtreli_{now_ist.strftime('%Y-%m-%d')}.csv",
        mime="text/csv",
    )

    if not filtered.empty and "Sembol" in filtered.columns:
        filt_syms = sorted(filtered["Sembol"].dropna().astype(str).unique().tolist())
        if not ohlc_lookup and filt_syms:
            ohlc_lookup = cached_batch(tuple(filt_syms), period="40d")
        available_syms = [s for s in filt_syms if s in ohlc_lookup and not ohlc_lookup[s].empty]
        if available_syms:
            selected_sym = st.selectbox("Grafik İnceleme İçin Enstrüman Seçin", available_syms, key="grafik_secili_sembol")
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
                ("Giriş", safe_float(row.get("Giriş"), np.nan), "#2563eb"),
                ("TP", safe_float(row.get("TP"), np.nan), "#16a34a"),
                ("SL", safe_float(row.get("SL"), np.nan), "#dc2626"),
                ("Pivot", safe_float(row.get("Pivot"), np.nan), "#ea580c"),
                ("MOR Üst", safe_float(row.get("MOR Üst"), np.nan), "#7c3aed"),
                ("MOR Alt", safe_float(row.get("MOR Alt"), np.nan), "#7c3aed"),
            ]

            for _, val, col in levels:
                if np.isnan(val):
                    continue
                fig.add_shape(
                    type="line",
                    x0=hist.index[0],
                    x1=last_dt,
                    y0=val,
                    y1=val,
                    line=dict(color=col, width=1.4, dash="dash"),
                )
            for label_txt, val, col in [
                ("Giriş", safe_float(row.get("Giriş"), np.nan), "#2563eb"),
                ("SL", safe_float(row.get("SL"), np.nan), "#dc2626"),
                ("TP", safe_float(row.get("TP"), np.nan), "#16a34a"),
            ]:
                if np.isnan(val):
                    continue
                fig.add_annotation(
                    x=last_dt + (bar_step * 0.4),
                    y=val,
                    text=f"{label_txt}: {val:.4f}",
                    showarrow=False,
                    xanchor="left",
                    yanchor="middle",
                    font=dict(size=12, color=col),
                )

            fig.update_layout(
                height=520,
                xaxis_rangeslider_visible=False,
                xaxis=dict(range=[hist.index[0] - bar_step, right_pad]),
                title=f"{selected_sym} ({row.get('Grup', '')}) — {row.get('Hareket', '')} | R/R: {row.get('R/R', '-')}",
                margin=dict(r=140),
            )
            st.plotly_chart(fig, width="stretch")

    price_map: dict[str, float] = {}
    if "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        for s_val, p_val in zip(df_screen["Sembol"], df_screen["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p):
                price_map[str(s_val)] = num_p

    _render_position_section(df_screen, filtered, price_map, now_ist)

    st.divider()
    st.subheader("AL / SAT İşlem Neticeleri ve Portföy Büyüklüğü / Değişimi")
    positions = load_portfolio_records()
    trades_df = build_trade_results_df(positions, price_map)
    if trades_df.empty:
        st.info(f"Henüz kaydedilmiş AL / SAT işlemi bulunmuyor (`{PORTFOLIO_FILE.name}` boş).")
    else:
        st.dataframe(trades_df, width="stretch", hide_index=True)

    render_portfolio_summary_cards(trades_df, initial_capital)


if __name__ == "__main__":
    main()
