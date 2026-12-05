from datetime import datetime
from typing import Dict, List
import pandas as pd

from all_universe_final_h4 import (
    attach_trend_smas_no_repaint,
    evaluate_strict_trend,
    fetch_h4_yfinance,
    generate_pivots,
    has_h4_breakout_retest_no_repaint,
    is_weakness_triggered,
)

FULL_UNIVERSE: List[Dict] = [
    # Kripto
    {
        "category": "Kripto",
        "symbol": "BTC",
        "ticker": "BTC-USD",
        "weakness_threshold": 57000.0,
    },
    {
        "category": "Kripto",
        "symbol": "ETH",
        "ticker": "ETH-USD",
        "weakness_threshold": 1570.0,
    },
    {
        "category": "Kripto",
        "symbol": "BNB",
        "ticker": "BNB-USD",
        "weakness_threshold": 557.0,
    },
    {
        "category": "Kripto",
        "symbol": "XRP",
        "ticker": "XRP-USD",
        "weakness_threshold": 0.92,
    },
    {
        "category": "Kripto",
        "symbol": "SOL",
        "ticker": "SOL-USD",
        "weakness_threshold": 75.7,
    },
    # Commodity
    {
        "category": "Commodity",
        "symbol": "XAU/USD",
        "ticker": "GC=F",
        "weakness_threshold": 3570.0,
    },
    {
        "category": "Commodity",
        "symbol": "XAG/USD",
        "ticker": "SI=F",
        "weakness_threshold": 45.7,
    },
    # Endeks
    {
        "category": "Endeks",
        "symbol": "SP500",
        "ticker": "^GSPC",
        "weakness_threshold": 6920.0,
    },
    {
        "category": "Endeks",
        "symbol": "NASDAQ",
        "ticker": "^NDX",
        "weakness_threshold": 24570.0,
    },
    {
        "category": "Endeks",
        "symbol": "BIST30",
        "ticker": "XU030.IS",
        "weakness_threshold": 13570.0,
    },
    {
        "category": "Endeks",
        "symbol": "BIST100",
        "ticker": "XU100.IS",
        "weakness_threshold": 10920.0,
    },
    # Stocks
    {
        "category": "Stocks",
        "symbol": "THYAO",
        "ticker": "THYAO.IS",
        "weakness_threshold": 292.0,
    },
    {
        "category": "Stocks",
        "symbol": "ASELS",
        "ticker": "ASELS.IS",
        "weakness_threshold": 75.7,
    },
    {
        "category": "Stocks",
        "symbol": "AAPL",
        "ticker": "AAPL",
        "weakness_threshold": 192.0,
    },
    {
        "category": "Stocks",
        "symbol": "NVDA",
        "ticker": "NVDA",
        "weakness_threshold": 145.7,
    },
]


def build_live_scan_report(
    universe: List[Dict], period: str = "180d"
) -> pd.DataFrame:
  rows: List[Dict] = []

  for item in universe:
    df_h4 = fetch_h4_yfinance(item["ticker"], period=period, interval="4h")
    weak_thresh = item.get("weakness_threshold")

    if df_h4.empty or len(df_h4) < 3:
      rows.append({
          "category": item["category"],
          "symbol": item["symbol"],
          "ticker": item["ticker"],
          "last_bar_time": None,
          "last_close": None,
          "active_pivot": None,
          "pivot_dist_pct": None,
          "weakness_threshold": weak_thresh,
          "weakness_buffer_pct": None,
          "next_target": None,
          "target_upside_pct": None,
          "down_target": None,
          "trend_regime": "NO_DATA",
          "signal": "NO_DATA",
          "action_note": "H4 veri alınamadı veya mum sayısı yetersiz",
      })
      continue

    df_ind = attach_trend_smas_no_repaint(df_h4)
    last_ts = df_ind.index[-1]
    last_close = float(df_ind.iloc[-1]["close"])

    levels = generate_pivots(last_close, weakness_threshold=weak_thresh)
    trend_info = evaluate_strict_trend(df_ind.iloc[-1])
    weak_now = is_weakness_triggered(last_close, weak_thresh)
    allow_long = bool(trend_info["allow_long"])
    retest_tol = 0.005 * float(trend_info["retest_mult"])

    has_setup = (
        allow_long
        and not weak_now
        and has_h4_breakout_retest_no_repaint(
            df_closed=df_ind.iloc[max(0, len(df_ind) - 24) :],
            pivot=levels.active_pivot,
            weakness_threshold=weak_thresh,
            retest_tol=retest_tol,
        )
    )

    if weak_now:
      signal = "WEAKNESS_ALERT"
      action_note = (
          f"H4 kapanış ({last_close:.4f}) zayıflık eşiği"
          f" ({weak_thresh}) altında — aşağı pivot {levels.down_target} izlenir"
      )
    elif has_setup:
      signal = "LONG_SETUP"
      action_note = (
          f"STRONG_BULL kırılım+retest teyitli — pivot {levels.active_pivot},"
          f" hedef {levels.next_target}"
      )
    elif allow_long:
      signal = "WAIT_CONFIRM"
      action_note = (
          f"STRONG_BULL rejiminde — pivot {levels.active_pivot} üzeri"
          f" kırılım/retest bekleniyor (hedef {levels.next_target})"
      )
    else:
      signal = "LONG_BLOCKED_NON_STRONG_BULL"
      action_note = (
          f"{trend_info['trend_regime']} — long kapalı, zayıflık eşiği"
          f" {weak_thresh} takip edilir"
      )

    pivot_dist_pct = round(
        ((last_close - levels.active_pivot) / levels.active_pivot) * 100.0, 2
    )
    target_upside_pct = round(
        ((levels.next_target - last_close) / last_close) * 100.0, 2
    )
    weakness_buffer_pct = (
        round(((last_close - weak_thresh) / weak_thresh) * 100.0, 2)
        if weak_thresh is not None and weak_thresh > 0
        else None
    )

    rows.append({
        "category": item["category"],
        "symbol": item["symbol"],
        "ticker": item["ticker"],
        "last_bar_time": str(last_ts),
        "last_close": round(last_close, 4),
        "active_pivot": levels.active_pivot,
        "pivot_dist_pct": pivot_dist_pct,
        "weakness_threshold": weak_thresh,
        "weakness_buffer_pct": weakness_buffer_pct,
        "next_target": levels.next_target,
        "target_upside_pct": target_upside_pct,
        "down_target": levels.down_target,
        "trend_regime": trend_info["trend_regime"],
        "signal": signal,
        "action_note": action_note,
    })

  return pd.DataFrame(rows)


if __name__ == "__main__":
  scan_df = build_live_scan_report(FULL_UNIVERSE, period="180d")
  now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

  print(f"=== CANLI H4 TARAMA RAPORU ({now_str}) ===")
  summary_cols = [
      "category",
      "symbol",
      "last_close",
      "active_pivot",
      "pivot_dist_pct",
      "weakness_threshold",
      "weakness_buffer_pct",
      "next_target",
      "target_upside_pct",
      "down_target",
      "trend_regime",
      "signal",
  ]
  print(scan_df[summary_cols].to_string(index=False))

  for sig in [
      "LONG_SETUP",
      "WEAKNESS_ALERT",
      "WAIT_CONFIRM",
      "LONG_BLOCKED_NON_STRONG_BULL",
  ]:
    sub = scan_df[scan_df["signal"] == sig]
    print(f"\n--- {sig} ({len(sub)}) ---")
    if sub.empty:
      print("Yok")
    else:
      for _, r in sub.iterrows():
        print(
            f"[{r['category']}] {r['symbol']} ({r['ticker']}) | Son:"
            f" {r['last_close']} | Mum: {r['last_bar_time']} | {r['action_note']}"
        )

  out_csv = "live_h4_scan_report.csv"
  scan_df.to_csv(out_csv, index=False)
  print(f"\nRapor kaydedildi: {out_csv}")