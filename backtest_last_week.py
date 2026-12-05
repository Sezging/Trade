from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd

from daily_runner import GROUPS, REPORT_DIR, fetch_daily_batch


def compute_signals_on_slice(group: str, sym: str, sub_df: pd.DataFrame) -> dict | None:
    """Yalnızca verilen geçmiş pencere (sub_df) üzerinden ileriye bakmadan sinyal üretir."""
    if len(sub_df) < 5:
        return None

    last_5 = sub_df.iloc[-5:]
    h5 = float(last_5["High"].max())
    l5 = float(last_5["Low"].min())
    c5 = float(sub_df["Close"].iloc[-1])
    sig_date = sub_df.index[-1]

    pivot = (h5 + l5 + c5) / 3.0
    mid = (h5 + l5) / 2.0
    diff = mid - pivot

    dpr_5_high = (pivot - diff) if c5 > pivot else mid
    dpr_5_low = (pivot - diff) if c5 < pivot else mid

    cur_month_df = sub_df[
        (sub_df.index.year == sig_date.year) & (sub_df.index.month == sig_date.month)
    ]
    mor_base = cur_month_df.iloc[0] if not cur_month_df.empty else sub_df.iloc[-1]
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

    product = trend_score * sig_score
    if product > 10:
        action = "AL"
    elif product == 1:
        action = "SAT"
    else:
        action = "BEKLE"

    if action == "BEKLE":
        return None

    r1 = (2.0 * pivot) - l5
    s1 = (2.0 * pivot) - h5
    ara_destek = (pivot + s1) / 2.0
    ara_direnc = (pivot + r1) / 2.0

    if action == "AL":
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

    if risk <= 0 or reward <= 0:
        return None

    rr = float(reward / risk)
    return {
        "Grup": group,
        "Sembol": sym,
        "Sinyal_Tarihi": sig_date,
        "Hareket": action,
        "Giriş": entry,
        "TP": tp,
        "SL": sl,
        "Risk": risk,
        "Getiri": reward,
        "R/R": rr,
    }


def simulate_outcome(sig: dict, future_df: pd.DataFrame) -> dict:
    """Sinyal gününden sonraki barlarda TP veya SL gerçekleşmesini simüle eder."""
    action = sig["Hareket"]
    tp = sig["TP"]
    sl = sig["SL"]
    risk = sig["Risk"]
    reward = sig["Getiri"]
    rr = sig["R/R"]

    status = "AÇIK"
    exit_date = None
    pnl_r = 0.0
    pnl_abs = 0.0

    for dt, bar in future_df.iterrows():
        hi = float(bar["High"])
        lo = float(bar["Low"])

        if action == "AL":
            hit_sl = lo <= sl
            hit_tp = hi >= tp
            if hit_sl and hit_tp:
                # Aynı mumda ikisi de görülürse kötümser varsayım: SL önce
                status, exit_date, pnl_r, pnl_abs = "ZARAR (SL)", dt, -1.0, -risk
                break
            if hit_sl:
                status, exit_date, pnl_r, pnl_abs = "ZARAR (SL)", dt, -1.0, -risk
                break
            if hit_tp:
                status, exit_date, pnl_r, pnl_abs = "KÂR (TP)", dt, rr, reward
                break
        else:  # SAT
            hit_sl = hi >= sl
            hit_tp = lo <= tp
            if hit_sl and hit_tp:
                status, exit_date, pnl_r, pnl_abs = "ZARAR (SL)", dt, -1.0, -risk
                break
            if hit_sl:
                status, exit_date, pnl_r, pnl_abs = "ZARAR (SL)", dt, -1.0, -risk
                break
            if hit_tp:
                status, exit_date, pnl_r, pnl_abs = "KÂR (TP)", dt, rr, reward
                break

    return {
        "Grup": sig["Grup"],
        "Sembol": sig["Sembol"],
        "Sinyal Tarihi": sig["Sinyal_Tarihi"].strftime("%Y-%m-%d"),
        "Çıkış Tarihi": exit_date.strftime("%Y-%m-%d") if exit_date is not None else "-",
        "Hareket": action,
        "Giriş": round(sig["Giriş"], 6),
        "TP": round(sig["TP"], 6),
        "SL": round(sig["SL"], 6),
        "R/R": round(rr, 2),
        "Sonuç": status,
        "Net_R": round(pnl_r, 2),
        "Net_Fiyat": round(pnl_abs, 6),
    }


def run_last_week_backtest(
    selected_groups: list[str] | None = None,
    days_back: int = 7,
    min_rr: float = 1.5,
) -> pd.DataFrame:
    groups_to_run = selected_groups if selected_groups else list(GROUPS.keys())
    now_ist = datetime.now(ZoneInfo("Europe/Istanbul"))
    cutoff_dt = pd.Timestamp((now_ist - timedelta(days=days_back)).date())

    trades: list[dict] = []

    for grp in groups_to_run:
        syms = GROUPS.get(grp, [])
        ohlc_map = fetch_daily_batch(syms, period="75d")
        for sym, df in ohlc_map.items():
            df = df.sort_index()
            candidate_indices = [i for i, dt in enumerate(df.index) if dt >= cutoff_dt]
            for idx in candidate_indices:
                sub_df = df.iloc[: idx + 1]
                sig = compute_signals_on_slice(grp, sym, sub_df)
                if sig is None or sig["R/R"] < min_rr:
                    continue
                future_df = df.iloc[idx + 1 :]
                trades.append(simulate_outcome(sig, future_df))

    df_trades = pd.DataFrame(trades)
    if not df_trades.empty:
        out_path = REPORT_DIR / f"backtest_gecen_hafta_{now_ist.strftime('%Y-%m-%d')}.csv"
        df_trades.to_csv(out_path, index=False, encoding="utf-8-sig")
    return df_trades


if __name__ == "__main__":
    df_bt = run_last_week_backtest(days_back=7, min_rr=1.5)
    if df_bt.empty:
        print("Geçen hafta kriterlere uyan AL/SAT sinyali oluşmadı.")
    else:
        closed = df_bt[df_bt["Sonuç"] != "AÇIK"]
        wins = int((closed["Sonuç"] == "KÂR (TP)").sum())
        losses = int((closed["Sonuç"] == "ZARAR (SL)").sum())
        open_cnt = int((df_bt["Sonuç"] == "AÇIK").sum())
        win_rate = (wins / len(closed) * 100) if len(closed) > 0 else 0.0
        total_r = float(df_bt["Net_R"].sum())

        print(f"Toplam Sinyal: {len(df_bt)} | Kâr: {wins} | Zarar: {losses} | Açık: {open_cnt}")
        print(f"Kapanan İşlemlerde Win Rate: %{win_rate:.1f} | Toplam Net R: {total_r:+.2f}R")
        print("\nGrup Bazlı Net R Özeti:")
        print(
            df_bt.groupby("Grup", as_index=False)
            .agg(Sinyal=("Sembol", "count"), Toplam_R=("Net_R", "sum"), Ort_RR=("R/R", "mean"))
            .round(2)
            .to_string(index=False)
        )