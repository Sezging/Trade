import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
import pandas as pd
import yfinance as yf


@dataclass
class PivotLevels:
  active_pivot: float
  weakness_threshold: Optional[float]
  next_target: float
  down_target: float


def fetch_h4_yfinance(
    ticker: str, period: str = "180d", interval: str = "4h"
) -> pd.DataFrame:
  df = yf.download(
      tickers=ticker,
      period=period,
      interval=interval,
      auto_adjust=False,
      progress=False,
  )
  if df is None or df.empty:
    return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

  if isinstance(df.columns, pd.MultiIndex):
    df.columns = [col[0].lower() for col in df.columns]
  else:
    df.columns = [str(col).lower() for col in df.columns]

  required = ["open", "high", "low", "close"]
  missing = [c for c in required if c not in df.columns]
  if missing:
    raise ValueError(f"{ticker} için eksik sütunlar: {missing}")

  return df.dropna(subset=required).sort_index()


def attach_trend_smas_no_repaint(
    df_h4: pd.DataFrame,
    sma1_len: int = 719,
    sma2_len: int = 799,
    w_sma3_len: int = 136,
    w_sma4_len: int = 200,
) -> pd.DataFrame:
  out = df_h4.copy().sort_index()
  out["sma1_h4_719"] = out["close"].rolling(sma1_len, min_periods=1).mean()
  out["sma2_h4_799"] = out["close"].rolling(sma2_len, min_periods=1).mean()

  df_w = (
      out["close"].resample("W-SUN").last().dropna().to_frame(name="w_close")
  )
  df_w["sma3_w_136"] = (
      df_w["w_close"].rolling(w_sma3_len, min_periods=1).mean().shift(1)
  )
  df_w["sma4_w_200"] = (
      df_w["w_close"].rolling(w_sma4_len, min_periods=1).mean().shift(1)
  )

  aligned_w = df_w[["sma3_w_136", "sma4_w_200"]].reindex(
      out.index, method="ffill"
  )
  out["sma3_w_136"] = aligned_w["sma3_w_136"]
  out["sma4_w_200"] = aligned_w["sma4_w_200"]
  return out


def evaluate_strict_trend(row: pd.Series) -> Dict[str, object]:
  """
    Yalnızca STRONG_BULL rejiminde long giriş izni verir.
    """
  close_val = float(row["close"])
  sma1 = row.get("sma1_h4_719")
  sma2 = row.get("sma2_h4_799")
  sma3 = row.get("sma3_w_136")
  sma4 = row.get("sma4_w_200")

  has_h4 = pd.notna(sma1) and pd.notna(sma2)
  has_w = pd.notna(sma3) and pd.notna(sma4)

  h4_above_band = has_h4 and (close_val > max(float(sma1), float(sma2)))
  h4_aligned = has_h4 and (float(sma1) >= float(sma2))

  w_above_band = has_w and (close_val > max(float(sma3), float(sma4)))
  w_aligned = has_w and (float(sma3) >= float(sma4))

  if h4_above_band and w_above_band and (h4_aligned or w_aligned):
    return {
        "trend_regime": "STRONG_BULL",
        "allow_long": True,
        "retest_mult": 1.0,
        "trend_report": (
            "STRONG_BULL: H4(719/799) ve Haftalık(136/200) SMA bantları"
            " üzerinde — long aktif"
        ),
    }

  if not h4_above_band and not w_above_band:
    return {
        "trend_regime": "BEAR_OR_CHOP",
        "allow_long": False,
        "retest_mult": 0.0,
        "trend_report": (
            "BEAR_OR_CHOP: H4 ve Haftalık SMA altında — long kapalı,"
            " zayıflık/aşağı pivot izlenir"
        ),
    }

  return {
      "trend_regime": "WEAK_OR_MIXED",
      "allow_long": False,
      "retest_mult": 0.0,
      "trend_report": (
          "WEAK_OR_MIXED: Tam band teyidi yok — testere/ayı koruması"
          " nedeniyle long kapalı"
      ),
  }


def generate_pivots(
    price: float, weakness_threshold: Optional[float] = None
) -> PivotLevels:
  if price <= 0:
    raise ValueError("Fiyat 0'dan büyük olmalıdır.")

  exponent = math.floor(math.log10(price))
  scale = 10**exponent

  base_multipliers = [
      0.06,
      0.16,
      0.26,
      0.36,
      0.46,
      0.56,
      0.60,
      0.66,
      0.76,
      0.86,
      0.96,
      1.06,
      1.46,
      1.60,
      1.86,
      2.06,
      2.60,
      3.06,
      3.60,
      4.60,
      5.60,
      6.00,
      6.60,
      7.60,
      8.60,
      9.60,
      10.60,
  ]

  candidates = sorted({
      round(m * s, 10)
      for s in (scale * 0.1, scale, scale * 10)
      for m in base_multipliers
  })

  active_pivot = min(candidates, key=lambda p: abs(p - price))
  idx = candidates.index(active_pivot)

  next_target = (
      candidates[idx + 1]
      if idx + 1 < len(candidates)
      else round(active_pivot * 1.10, 10)
  )

  lower_candidates = [p for p in candidates if p < active_pivot * 0.96]
  down_target = (
      lower_candidates[-1]
      if lower_candidates
      else (
          candidates[idx - 1] if idx - 1 >= 0 else round(active_pivot * 0.90, 10)
      )
  )

  return PivotLevels(
      active_pivot=active_pivot,
      weakness_threshold=weakness_threshold,
      next_target=next_target,
      down_target=down_target,
  )


def is_weakness_triggered(
    h4_close: float, weakness_threshold: Optional[float]
) -> bool:
  if weakness_threshold is None:
    return False
  return h4_close < weakness_threshold


def has_h4_breakout_retest_no_repaint(
    df_closed: pd.DataFrame,
    pivot: float,
    weakness_threshold: Optional[float] = None,
    min_breakout: float = 0.002,
    retest_tol: float = 0.005,
    max_retest_bars: int = 12,
) -> bool:
  if len(df_closed) < 3 or retest_tol <= 0:
    return False

  closes = df_closed["close"].values
  lows = df_closed["low"].values
  last_idx = len(df_closed) - 1

  if closes[last_idx] <= pivot:
    return False
  if weakness_threshold is not None and closes[last_idx] < weakness_threshold:
    return False

  start_idx = max(0, last_idx - max_retest_bars)
  for b_idx in range(start_idx, last_idx):
    if closes[b_idx] > pivot * (1.0 + min_breakout):
      for r_idx in range(b_idx + 1, last_idx + 1):
        if (
            weakness_threshold is not None
            and closes[r_idx] < weakness_threshold
        ):
          return False
        touched_pivot = lows[r_idx] <= pivot * (1.0 + retest_tol)
        closed_above = closes[r_idx] > pivot
        if touched_pivot and closed_above and r_idx == last_idx:
          return True
  return False


def backtest_h4_instrument(
    category: str,
    symbol: str,
    df_h4: pd.DataFrame,
    weakness_threshold: Optional[float] = None,
    commission_rate: float = 0.005,
    retest_tol: float = 0.005,
    lookback_bars: int = 24,
    pivot_cooldown_bars: int = 6,
    max_entries_per_pivot: int = 1,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
  df_ind = attach_trend_smas_no_repaint(df_h4)
  trades: List[Dict] = []
  alerts: List[Dict] = []

  in_position = False
  entry_price = 0.0
  entry_time = None
  entry_pivot = 0.0
  entry_target = 0.0
  entry_down_target = 0.0
  entry_regime = ""
  entry_report = ""
  reached_target = False

  last_stop_bar_by_pivot: Dict[float, int] = {}
  entries_count_by_pivot: Dict[float, int] = {}
  bonus_entries_by_pivot: Dict[float, int] = {}

  for i in range(2, len(df_ind)):
    row = df_ind.iloc[i]
    ts = df_ind.index[i]
    close_val = float(row["close"])
    high_val = float(row["high"])

    trend_info = evaluate_strict_trend(row)
    weak_now = is_weakness_triggered(close_val, weakness_threshold)

    if weak_now:
      alerts.append({
          "category": category,
          "symbol": symbol,
          "timestamp": ts,
          "close": round(close_val, 6),
          "weakness_threshold": weakness_threshold,
          "trend_regime": trend_info["trend_regime"],
          "trend_report": trend_info["trend_report"],
          "alert": "WEAKNESS_ALERT",
      })

    if in_position:
      if high_val >= entry_target or close_val >= entry_target:
        reached_target = True

      exit_reason = None
      if close_val < entry_pivot or weak_now:
        exit_reason = "STOP_LOSS_H4_CLOSE_BELOW_PIVOT"
      elif reached_target and close_val < entry_target:
        exit_reason = "TAKE_PROFIT_H4_CLOSE_BELOW_TARGET"

      if exit_reason is not None:
        gross_ret = (close_val - entry_price) / entry_price
        net_ret = gross_ret - (2.0 * commission_rate)
        trades.append({
            "category": category,
            "symbol": symbol,
            "entry_time": entry_time,
            "exit_time": ts,
            "entry_price": round(entry_price, 6),
            "exit_price": round(close_val, 6),
            "active_pivot": entry_pivot,
            "next_target": entry_target,
            "down_target": entry_down_target,
            "trend_regime": entry_regime,
            "trend_report": entry_report,
            "net_return_pct": round(net_ret * 100, 2),
            "exit_reason": exit_reason,
        })
        if exit_reason == "STOP_LOSS_H4_CLOSE_BELOW_PIVOT":
          last_stop_bar_by_pivot[entry_pivot] = i
        elif exit_reason == "TAKE_PROFIT_H4_CLOSE_BELOW_TARGET":
          # Kâr al gerçekleştiğinde ilgili pivota 1 ek giriş hakkı tanı
          bonus_entries_by_pivot[entry_pivot] = (
              bonus_entries_by_pivot.get(entry_pivot, 0) + 1
          )
        in_position = False
        reached_target = False
        continue

    effective_tol = retest_tol * float(trend_info["retest_mult"])
    if (
        not in_position
        and not weak_now
        and bool(trend_info["allow_long"])
        and effective_tol > 0
        and i + 1 < len(df_ind)
    ):
      levels = generate_pivots(close_val, weakness_threshold=weakness_threshold)
      piv = levels.active_pivot

      allowed_entries_for_piv = max_entries_per_pivot + bonus_entries_by_pivot.get(
          piv, 0
      )
      if entries_count_by_pivot.get(piv, 0) >= allowed_entries_for_piv:
        continue

      last_stop_idx = last_stop_bar_by_pivot.get(piv)
      if (
          last_stop_idx is not None
          and (i - last_stop_idx) < pivot_cooldown_bars
      ):
        continue

      window_start = max(0, i - lookback_bars + 1)
      df_closed = df_ind.iloc[window_start : i + 1]

      if has_h4_breakout_retest_no_repaint(
          df_closed=df_closed,
          pivot=piv,
          weakness_threshold=weakness_threshold,
          retest_tol=effective_tol,
      ):
        next_bar = df_ind.iloc[i + 1]
        in_position = True
        entry_price = float(next_bar["open"])
        entry_time = df_ind.index[i + 1]
        entry_pivot = piv
        entry_target = levels.next_target
        entry_down_target = levels.down_target
        entry_regime = str(trend_info["trend_regime"])
        entry_report = str(trend_info["trend_report"])
        reached_target = False
        entries_count_by_pivot[piv] = entries_count_by_pivot.get(piv, 0) + 1

  return pd.DataFrame(trades), pd.DataFrame(alerts)


def run_full_universe_backtest(
    universe: List[Dict], period: str = "180d"
) -> Tuple[pd.DataFrame, pd.DataFrame]:
  summary_rows = []
  all_trades = []

  for item in universe:
    df_h4 = fetch_h4_yfinance(item["ticker"], period=period, interval="4h")
    if df_h4.empty:
      summary_rows.append({
          "category": item["category"],
          "symbol": item["symbol"],
          "ticker": item["ticker"],
          "bars_h4": 0,
          "last_price": None,
          "active_pivot": None,
          "weakness_threshold": item.get("weakness_threshold"),
          "next_target": None,
          "down_target": None,
          "trend_regime": "NO_DATA",
          "trend_report": "yfinance H4 veri döndürmedi",
          "signal": "NO_DATA",
          "trades": 0,
          "net_return_pct": 0.0,
      })
      continue

    df_ind = attach_trend_smas_no_repaint(df_h4)
    last_row = df_ind.iloc[-1]
    last_close = float(last_row["close"])
    levels = generate_pivots(
        last_close, weakness_threshold=item.get("weakness_threshold")
    )
    trend_info = evaluate_strict_trend(last_row)
    weak_now = is_weakness_triggered(
        last_close, item.get("weakness_threshold")
    )

    if weak_now:
      signal = "WEAKNESS_ALERT"
    elif not bool(trend_info["allow_long"]):
      signal = "LONG_BLOCKED_NON_STRONG_BULL"
    elif has_h4_breakout_retest_no_repaint(
        df_closed=df_ind.iloc[max(0, len(df_ind) - 24) :],
        pivot=levels.active_pivot,
        weakness_threshold=item.get("weakness_threshold"),
        retest_tol=0.005 * float(trend_info["retest_mult"]),
    ):
      signal = "LONG_SETUP"
    else:
      signal = "WAIT_CONFIRM"

    t_df, _ = backtest_h4_instrument(
        category=item["category"],
        symbol=item["symbol"],
        df_h4=df_h4,
        weakness_threshold=item.get("weakness_threshold"),
        commission_rate=0.005,
        retest_tol=0.005,
        pivot_cooldown_bars=6,
        max_entries_per_pivot=1,
    )
    if not t_df.empty:
      all_trades.append(t_df)

    summary_rows.append({
        "category": item["category"],
        "symbol": item["symbol"],
        "ticker": item["ticker"],
        "bars_h4": len(df_h4),
        "last_price": round(last_close, 4),
        "active_pivot": levels.active_pivot,
        "weakness_threshold": item.get("weakness_threshold"),
        "next_target": levels.next_target,
        "down_target": levels.down_target,
        "trend_regime": trend_info["trend_regime"],
        "trend_report": trend_info["trend_report"],
        "signal": signal,
        "trades": len(t_df),
        "net_return_pct": (
            round(float(t_df["net_return_pct"].sum()), 2)
            if not t_df.empty
            else 0.0
        ),
    })

  trades_full = (
      pd.concat(all_trades, ignore_index=True)
      if all_trades
      else pd.DataFrame()
  )
  return pd.DataFrame(summary_rows), trades_full


if __name__ == "__main__":
  full_universe = [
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

  summary_df, trades_df = run_full_universe_backtest(
      full_universe, period="180d"
  )
  print("=== TÜM EVREN H4 BACKTEST (SON HALİ) ===")
  print(summary_df.to_string(index=False))

  print(f"\nToplam Gerçekleşen İşlem Sayısı: {len(trades_df)}")
  if not trades_df.empty:
    print("\n=== İŞLEM DETAYLARI ===")
    print(trades_df.to_string(index=False))