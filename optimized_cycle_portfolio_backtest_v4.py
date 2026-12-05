# -*- coding: utf-8 -*-
"""
Optimize Edilmiş Döngüsel Ticaret Stratejisi ve Çoklu Varlık Portföy Backtest Sistemi (v2)
Düzeltmeler ve İyileştirmeler:
1. Sürekli Logaritmik/Yüzdesel Döngü Normalizasyonu (Basamak sıçraması hatası giderildi)
2. Dinamik Döngü ve Segment İndeksleme (606 sınırı ve ölü kod hatası giderildi)
3. Sabit Giriş Çarpanı ile Stop-Loss Hesaplaması (Ölçek kayması hatası giderildi)
4. Gerçekçi İşlem Simülasyonu (Next-Bar Open giriş/çıkış + Komisyon ve Slippage)
5. Detaylı Performans Metrikleri (Sharpe, Max Drawdown, Win Rate, Profit Factor, Buy & Hold karşılaştırması)
"""

import math
import pandas as pd
import numpy as np
import yfinance as yf
import matplotlib.pyplot as plt
import seaborn as sns

# ===================================
# YARDIMCI FONKSİYONLAR (DİNAMİK VE SÜREKLİ)
# ===================================

def normalize_price_continuous(price):
    """
    Fiyatı basamak sıçraması (10x jump) yaratmadan sürekli bir koordinata dönüştürür.
    Log10 tabanlı modüler döngü: Her 10 katlık artışta 100 birimlik (100-200 arası)
    kesintisiz ve sürekli bir ölçek üretir.
    Örn: 100 -> 100.0, 316.23 -> 150.0, 999.9 -> 199.99, 1000.0 -> 100.0 (veya kümülatif log ölçeği)
    Not: Kümülatif logaritmik ölçek sayesinde fiyat arttıkça koordinat hiç geri sıçramadan
    sürekli yukarı ilerler (100, 200, 300, 400, 500, 600...).
    """
    p = float(price)
    if p <= 0:
        return None
    # log10(p) * 100 -> Her 10x fiyat artışında koordinat tam 100 birim ilerler.
    # Örn: $10 -> 100, $100 -> 200, $1,000 -> 300, $10,000 -> 400, $100,000 -> 500
    coord = math.log10(p) * 100.0
    return round(coord, 4)

def coord_to_price(coord):
    """Koordinatı tekrar gerçek fiyata dönüştürür (Stop ve hedef seviyeleri için kesin dönüşüm)."""
    return 10 ** (coord / 100.0)

def get_dynamic_cycle(coord):
    """
    Herhangi bir koordinat değeri için (negatif veya 606 üzeri dahil)
    100'lük bloklar halinde dinamik döngü (reset, entry, target) üretir.
    Ölü kod ve gelecekteki döngüye erken atlama hatası tamamen giderilmiştir.
    """
    # Her 100'lük blokta baz döngü: [base + 57, base + 60, base + 106]
    # Eğer coord bir döngünün target'ını geçtiyse (ör. 106 ile 157 arası),
    # aktif döngü hala içinde bulunduğu bloktur (target_reached fazında kalır).
    base = math.floor((coord - 57) / 100.0) * 100.0
    reset = base + 57.0
    entry = base + 60.0
    target = base + 106.0
    return {
        "reset": reset,
        "entry": entry,
        "target": target,
        "base": base
    }

def get_phase(coord, cycle):
    if coord < cycle["entry"]:
        return "RESET_ZONE"
    elif coord < cycle["target"]:
        return "ENTRY_ACTIVE"
    else:
        return "TARGET_REACHED"

def get_optimized_progress(coord, cycle, asset_type="CRYPTO"):
    raw_progress = ((coord - cycle["reset"]) / (cycle["target"] - cycle["reset"])) * 100.0
    speed_factors = {"CRYPTO": 1.0, "INDEX": 0.6, "COMMODITY": 0.8}
    factor = speed_factors.get(asset_type, 1.0)
    optimized_progress = raw_progress * factor
    return round(max(0.0, min(optimized_progress, 100.0)), 2)

def calculate_rr(coord, cycle):
    """Gerçek fiyat seviyeleri üzerinden Risk/Ödül oranı hesaplar."""
    current_price = coord_to_price(coord)
    stop_price = coord_to_price(cycle["reset"])
    target_price = coord_to_price(cycle["target"])

    risk_pct = ((current_price - stop_price) / current_price) * 100.0
    reward_pct = ((target_price - current_price) / current_price) * 100.0

    if risk_pct <= 0.1:
        risk_pct = 0.1  # Sıfıra bölünme koruması
    if reward_pct < 0:
        reward_pct = 0.0

    rr = round(reward_pct / risk_pct, 2)
    return round(risk_pct, 2), round(reward_pct, 2), rr

def interpolate_segment_index(coord, cycle):
    """
    Sabit 606 sınırı yerine her 100'lük döngü bloğu için dinamik segment interpolasyonu yapar.
    """
    base = cycle["base"]
    levels = [base + 57.0, base + 60.0, base + 92.0, base + 106.0]
    # İlk blok (57-106) için orijinal düşük indeksler, sonraki bloklar için standart indeksler
    if base == 0:
        indexes = [2, 7, 35, 76]
    else:
        indexes = [32, 51, 16, 29]

    if levels[0] <= coord <= levels[-1]:
        for i in range(len(levels) - 1):
            x1, x2 = levels[i], levels[i + 1]
            if x1 <= coord <= x2:
                y1, y2 = indexes[i], indexes[i + 1]
                ratio = (coord - x1) / (x2 - x1)
                return round(y1 + ratio * (y2 - y1), 2)
    return 0.0

def setup_score(progress, rr, index_value, asset_type="CRYPTO"):
    score = 0.0
    index_mult = 0.2 if asset_type == "CRYPTO" else 0.35
    score += index_value * index_mult
    max_rr_cap = 40.0 if asset_type == "CRYPTO" else 30.0
    if rr is not None:
        score += min(rr * 15.0, max_rr_cap)
    score += max(0.0, 30.0 - progress) * 1.5
    return round(score, 2)

def get_trading_signals(score, phase, rr, progress):
    if phase == "TARGET_REACHED":
        return "SAT / KAÇIN (Sell / Avoid)", "Hedefe ulaşıldı, döngü sonlandı."
    if phase == "RESET_ZONE":
        if score >= 75 and rr >= 5:
            return "GÜÇLÜ AL (Strong Buy)", "Reset bölgesinde mükemmel risk/ödül oranı."
        return "KADEMELİ AL (Accumulate)", "Reset bölgesi, dönüş sinyali bekleniyor."
    if phase == "ENTRY_ACTIVE":
        if score >= 70 and rr >= 3:
            return "AL (Buy)", "Yüksek skor ve elverişli risk/ödül rasyosu."
        elif progress < 50:
            return "TUT (Hold)", "Döngünün ilk yarısında kararlı ilerleyiş."
        else:
            return "YAKINDAN TAKİP / ELDE TUT (Hold / Watch)", "Hedefe yaklaşıyor, yeni alım için riskli."
    return "N/A", "Yetersiz veri."


# ===================================
# BACKTESTER SINIFI (GERÇEKÇİ SİMÜLASYON)
# ===================================

class OptimizedCycleBacktester:
    def __init__(
        self,
        asset_name,
        ticker,
        asset_type,
        initial_capital=10000.0,
        trailing_pct=5.0,
        break_even_trigger=8.0,
        commission_pct=0.005,  # Binde 5 (%0.5) komisyon
        slippage_pct=0.0005    # %0.05 kayma (slippage)
    ):
        self.asset_name = asset_name
        self.ticker = ticker
        self.asset_type = asset_type
        self.initial_capital = initial_capital
        self.trailing_pct = trailing_pct
        self.break_even_trigger = break_even_trigger
        self.commission_pct = commission_pct
        self.slippage_pct = slippage_pct

    def run(self, start_date="2024-01-01", end_date="2024-11-20"):
        df_hist = yf.download(
            self.ticker,
            start=start_date,
            end=end_date,
            interval="1wk",
            auto_adjust=True,
            progress=False
        )
        if df_hist.empty:
            return None

        # MultiIndex sütunları düzleştirme
        if isinstance(df_hist.columns, pd.MultiIndex):
            df_hist.columns = df_hist.columns.get_level_values(0)

        df_hist = df_hist[["Open", "High", "Low", "Close"]].dropna()

        capital = self.initial_capital
        position = 0.0
        entry_price = 0.0
        entry_cycle = None
        highest_price_since_entry = 0.0
        is_break_even_active = False

        pending_action = None  # "BUY" veya "SELL" (Ertesi gün açılışta uygulanır)
        pending_reason = ""

        trades = []
        portfolio_values = []

        dates = df_hist.index
        for i in range(len(df_hist)):
            date = dates[i]
            open_p = float(df_hist["Open"].iloc[i])
            low_p = float(df_hist["Low"].iloc[i])
            close_p = float(df_hist["Close"].iloc[i])

            # 1. Önceki gün kapanışında oluşan emri bugünün AÇILIŞ (Open) fiyatından uygula (Look-ahead bias önleme)
            if pending_action == "BUY" and position == 0:
                exec_price = open_p * (1 + self.slippage_pct)
                cost_multiplier = 1 - self.commission_pct
                position = (capital * cost_multiplier) / exec_price
                entry_price = exec_price
                highest_price_since_entry = exec_price
                is_break_even_active = False
                entry_coord = normalize_price_continuous(exec_price)
                entry_cycle = get_dynamic_cycle(entry_coord)
                capital = 0.0
                trades.append({
                    "type": "BUY",
                    "date": date,
                    "price": round(exec_price, 4),
                    "reason": pending_reason
                })
                pending_action = None

            elif pending_action == "SELL" and position > 0:
                exec_price = open_p * (1 - self.slippage_pct)
                capital = position * exec_price * (1 - self.commission_pct)
                pct_return = ((exec_price - entry_price) / entry_price) * 100.0
                trades.append({
                    "type": "SELL",
                    "date": date,
                    "price": round(exec_price, 4),
                    "return_pct": round(pct_return, 2),
                    "reason": pending_reason
                })
                position = 0.0
                entry_cycle = None
                pending_action = None

            # 2. Gün içi Stop-Loss kontrolü (Pozisyon açıksa)
            if position > 0:
                if close_p > highest_price_since_entry:
                    highest_price_since_entry = close_p

                current_profit_pct = ((close_p - entry_price) / entry_price) * 100.0
                if not is_break_even_active and current_profit_pct >= self.break_even_trigger:
                    is_break_even_active = True

                # Giriş yapılan döngünün gerçek reset fiyatını baz al (Ölçek kayması yok)
                base_stop_price = coord_to_price(entry_cycle["reset"])
                if is_break_even_active:
                    base_stop_price = max(base_stop_price, entry_price)

                trailing_stop_price = highest_price_since_entry * (1.0 - self.trailing_pct / 100.0)
                final_stop_price = max(base_stop_price, trailing_stop_price)

                # Gün içi en düşük fiyat veya kapanış stop seviyesini kırdıysa stop ol
                if low_p <= final_stop_price:
                    stop_exec_price = min(open_p, final_stop_price) * (1 - self.slippage_pct)
                    capital = position * stop_exec_price * (1 - self.commission_pct)
                    pct_return = ((stop_exec_price - entry_price) / entry_price) * 100.0
                    trades.append({
                        "type": "STOP_SELL",
                        "date": date,
                        "price": round(stop_exec_price, 4),
                        "return_pct": round(pct_return, 2),
                        "reason": "Trailing / Break-Even Stop"
                    })
                    position = 0.0
                    entry_cycle = None
                    pending_action = None

            # 3. Gün sonu (Close) sinyal değerlendirmesi (Bir sonraki günün açılışı için)
            coord = normalize_price_continuous(close_p)
            if coord is not None:
                cycle = get_dynamic_cycle(coord)
                phase = get_phase(coord, cycle)
                progress = get_optimized_progress(coord, cycle, asset_type=self.asset_type)
                _, _, rr = calculate_rr(coord, cycle)
                index_value = interpolate_segment_index(coord, cycle)
                score = setup_score(progress, rr, index_value, asset_type=self.asset_type)
                signal, _ = get_trading_signals(score, phase, rr, progress)

                if position == 0 and signal in ["GÜÇLÜ AL (Strong Buy)", "AL (Buy)"]:
                    pending_action = "BUY"
                    pending_reason = signal
                elif position > 0 and signal == "SAT / KAÇIN (Sell / Avoid)":
                    pending_action = "SELL"
                    pending_reason = signal

            # Gün sonu portföy değeri
            current_val = capital if position == 0 else position * close_p
            portfolio_values.append(current_val)

        # Backtest sonunda açık pozisyon varsa kapat
        if position > 0:
            last_price = float(df_hist["Close"].iloc[-1])
            capital = position * last_price * (1 - self.commission_pct)
            pct_return = ((last_price - entry_price) / entry_price) * 100.0
            trades.append({
                "type": "SELL_END",
                "date": df_hist.index[-1],
                "price": round(last_price, 4),
                "return_pct": round(pct_return, 2),
                "reason": "Backtest Sonu"
            })
            portfolio_values[-1] = capital

        df_results = pd.DataFrame(index=df_hist.index)
        df_results["Close"] = df_hist["Close"]
        df_results["Portfolio_Value"] = portfolio_values
        # Buy & Hold kıyaslama serisi
        df_results["Buy_Hold_Value"] = (df_hist["Close"] / df_hist["Close"].iloc[0]) * self.initial_capital

        return df_results, pd.DataFrame(trades)


# ===================================
# PERFORMANS ANALİZİ VE METRİKLER
# ===================================

def calculate_performance_metrics(equity_series, trades_df, initial_capital):
    returns = equity_series.pct_change().dropna()
    final_val = equity_series.iloc[-1]
    total_return_pct = ((final_val - initial_capital) / initial_capital) * 100.0

    # Yıllıklandırılmış Sharpe Oranı (252 işlem günü varsayımı, risksiz getiri = 0)
    sharpe = (returns.mean() / returns.std()) * np.sqrt(252) if returns.std() != 0 else 0.0

    # Maksimum Düşüş (Max Drawdown)
    rolling_max = equity_series.cummax()
    drawdown = (equity_series - rolling_max) / rolling_max
    max_dd_pct = drawdown.min() * 100.0

    # İşlem bazlı metrikler
    if not trades_df.empty and "return_pct" in trades_df.columns:
        closed_trades = trades_df.dropna(subset=["return_pct"])
        total_trades = len(closed_trades)
        wins = closed_trades[closed_trades["return_pct"] > 0]
        losses = closed_trades[closed_trades["return_pct"] <= 0]
        win_rate = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
        gross_profit = wins["return_pct"].sum()
        gross_loss = abs(losses["return_pct"].sum())
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float("inf")
    else:
        total_trades, win_rate, profit_factor = 0, 0.0, 0.0

    return {
        "Bitiş ($)": round(final_val, 2),
        "Getiri (%)": round(total_return_pct, 2),
        "Max DD (%)": round(max_dd_pct, 2),
        "Sharpe": round(sharpe, 2),
        "İşlem Sayısı": total_trades,
        "Win Rate (%)": round(win_rate, 1),
        "Profit Factor": round(profit_factor, 2)
    }


def format_trade_pairs(trades_df):
    """BUY and exit rows into one row per completed trade."""
    trade_pairs = []
    pending_buy = None

    for _, trade in trades_df.iterrows():
        if trade["type"] == "BUY":
            pending_buy = trade
            continue

        if pending_buy is not None and trade["type"] in ["STOP_SELL", "SELL", "SELL_END"]:
            trade_pairs.append({
                "Giriş Tarihi": pending_buy["date"].strftime("%Y-%m-%d"),
                "Giriş Fiyatı": round(pending_buy["price"], 4),
                "Alış Sebebi": pending_buy["reason"],
                "Çıkış Tarihi": trade["date"].strftime("%Y-%m-%d"),
                "Çıkış Fiyatı": round(trade["price"], 4),
                "Satış Sebebi": trade["reason"],
                "Getiri (%)": round(trade["return_pct"], 2),
            })
            pending_buy = None

    return pd.DataFrame(trade_pairs)



# ===================================
# CANLI / ANLIK PİYASA TARAMA (SCREENER) MODU
# ===================================

def run_cycle_screener(watchlist, period="3mo"):
    """
    Verilen varlık listesini (watchlist) tek tek tarayarak en güncel kapanış/anlık
    fiyat üzerinden döngü koordinatı, faz, ilerleme, risk/ödül (R/R), skor ve
    sinyal durumunu tablo (DataFrame) olarak döndürür.

    watchlist formatı:
    [
        {"name": "Bitcoin", "ticker": "BTC-USD", "type": "CRYPTO"},
        {"name": "Apple", "ticker": "AAPL", "type": "INDEX"},
        ...
    ]
    """
    rows = []
    for item in watchlist:
        name = item.get("name", item["ticker"])
        ticker = item["ticker"]
        asset_type = item.get("type", "CRYPTO")

        try:
            df = yf.download(ticker, period=period, interval="1wk", auto_adjust=True, progress=False)
            if df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            close_series = df["Close"].dropna()
            if close_series.empty:
                continue

            last_date = close_series.index[-1].strftime("%Y-%m-%d")
            last_price = float(close_series.iloc[-1])
            coord = normalize_price_continuous(last_price)
            if coord is None:
                continue

            cycle = get_dynamic_cycle(coord)
            phase = get_phase(coord, cycle)
            progress = get_optimized_progress(coord, cycle, asset_type=asset_type)
            risk_pct, reward_pct, rr = calculate_rr(coord, cycle)
            index_value = interpolate_segment_index(coord, cycle)
            score = setup_score(progress, rr, index_value, asset_type=asset_type)
            signal, note = get_trading_signals(score, phase, rr, progress)

            rows.append({
                "Varlık": name,
                "Ticker": ticker,
                "Tip": asset_type,
                "Tarih": last_date,
                "Fiyat": round(last_price, 4),
                "Coord": round(coord, 2),
                "Döngü (R-E-T)": f"{int(cycle['reset'])}-{int(cycle['entry'])}-{int(cycle['target'])}",
                "Faz": phase,
                "İlerleme (%)": progress,
                "Risk (%)": risk_pct,
                "Ödül (%)": reward_pct,
                "R/R": rr,
                "Skor": score,
                "Sinyal": signal,
                "Açıklama": note
            })
        except Exception as e:
            rows.append({
                "Varlık": name,
                "Ticker": ticker,
                "Tip": asset_type,
                "Tarih": "HATA",
                "Fiyat": None,
                "Coord": None,
                "Döngü (R-E-T)": "-",
                "Faz": "ERROR",
                "İlerleme (%)": None,
                "Risk (%)": None,
                "Ödül (%)": None,
                "R/R": None,
                "Skor": -1,
                "Sinyal": "VERİ ALINAMADI",
                "Açıklama": str(e)
            })

    df_screener = pd.DataFrame(rows)
    if not df_screener.empty:
        # En yüksek skora göre sırala
        df_screener = df_screener.sort_values(by="Skor", ascending=False).reset_index(drop=True)
    return df_screener


# ===================================
# ÇOKLU VARLIK PORTFÖY TESTİ VE GÖRSELLEŞTİRME
# ===================================

if __name__ == "__main__":
    portfolio_config = [
        {"name": "Bitcoin (Crypto)", "ticker": "BTC-USD", "type": "CRYPTO", "stop": 10.0, "weight": 1 / 3},
        {"name": "Nasdaq (Index)", "ticker": "^IXIC", "type": "INDEX", "stop": 3.0, "weight": 1 / 3},
        {"name": "Gold (Commodity)", "ticker": "GC=F", "type": "COMMODITY", "stop": 5.0, "weight": 1 / 3}
    ]

    initial_total_capital = 10000.0
    start_date = "2022-01-01"
    end_date = "2026-11-29"

    all_perf_series = {}
    all_bh_series = {}
    summary_rows = []

    print("Güncellenmiş Portföy Backtesti Çalıştırılıyor...\n")

    for asset in portfolio_config:
        asset_capital = initial_total_capital * asset["weight"]
        tester = OptimizedCycleBacktester(
            asset_name=asset["name"],
            ticker=asset["ticker"],
            asset_type=asset["type"],
            initial_capital=asset_capital,
            trailing_pct=asset["stop"],
            break_even_trigger=8.0,
            commission_pct=0.005,
            slippage_pct=0.0005
        )
        res = tester.run(start_date=start_date, end_date=end_date)
        if res is not None:
            df_perf, df_trades = res
            all_perf_series[asset["name"]] = df_perf["Portfolio_Value"]
            all_bh_series[asset["name"]] = df_perf["Buy_Hold_Value"]

            metrics = calculate_performance_metrics(df_perf["Portfolio_Value"], df_trades, asset_capital)
            bh_ret = ((df_perf["Buy_Hold_Value"].iloc[-1] - asset_capital) / asset_capital) * 100.0
            metrics["Varlık"] = asset["name"]
            metrics["Buy & Hold (%)"] = round(bh_ret, 2)
            summary_rows.append(metrics)

            if asset["name"] == "Gold (Commodity)":
                gold_trade_pairs = format_trade_pairs(df_trades)
                print("\nGOLD İŞLEM DETAYLARI (Haftalık Veriler)")
                print(gold_trade_pairs.to_string(index=False))

    df_portfolio = pd.DataFrame(all_perf_series).ffill().bfill()
    df_portfolio["Total_Portfolio_Value"] = df_portfolio.sum(axis=1)

    df_bh_portfolio = pd.DataFrame(all_bh_series).ffill().bfill()
    df_bh_portfolio["Total_BH_Value"] = df_bh_portfolio.sum(axis=1)

    # Toplam portföy metrikleri
    total_metrics = calculate_performance_metrics(
        df_portfolio["Total_Portfolio_Value"], pd.DataFrame(), initial_total_capital
    )
    total_bh_ret = ((df_bh_portfolio["Total_BH_Value"].iloc[-1] - initial_total_capital) / initial_total_capital) * 100.0
    total_metrics["Varlık"] = "TOPLAM PORTFÖY"
    total_metrics["Buy & Hold (%)"] = round(total_bh_ret, 2)
    summary_rows.append(total_metrics)

    df_summary = pd.DataFrame(summary_rows)[[
        "Varlık", "Bitiş ($)", "Getiri (%)", "Buy & Hold (%)", "Max DD (%)", "Sharpe", "İşlem Sayısı", "Win Rate (%)", "Profit Factor"
    ]]
    print(df_summary.to_string(index=False))

    # Görselleştirme (Portföy Değer Eğrisi + Drawdown Grafiği)
    sns.set_theme(style="whitegrid")
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 10), gridspec_kw={"height_ratios": [3, 1]}, sharex=True)

    colors = {"Bitcoin (Crypto)": "#f39c12", "Nasdaq (Index)": "#2980b9", "Gold (Commodity)": "#d35400"}
    for col in all_perf_series.keys():
        ax1.plot(df_portfolio.index, df_portfolio[col], label=f"{col} Strateji", color=colors.get(col, "#7f8c8d"), linestyle="--", alpha=0.75)

    ax1.plot(df_portfolio.index, df_portfolio["Total_Portfolio_Value"], label="Toplam Strateji Portföyü", color="#8e44ad", lw=3)
    ax1.plot(df_bh_portfolio.index, df_bh_portfolio["Total_BH_Value"], label="Toplam Buy & Hold (Kıyas)", color="#2c3e50", lw=2, linestyle=":")
    ax1.set_title("Döngü Tabanlı Strateji vs. Buy & Hold Portföy Performansı", fontsize=14, fontweight="bold")
    ax1.set_ylabel("Portföy Değeri ($)")
    ax1.legend(loc="upper left")

    # Drawdown Alt Grafiği
    rolling_max = df_portfolio["Total_Portfolio_Value"].cummax()
    dd_series = ((df_portfolio["Total_Portfolio_Value"] - rolling_max) / rolling_max) * 100.0
    ax2.fill_between(df_portfolio.index, dd_series, 0, color="#e74c3c", alpha=0.4)
    ax2.plot(df_portfolio.index, dd_series, color="#c0392b", lw=1)
    ax2.set_ylabel("Drawdown (%)")
    ax2.set_xlabel("Tarih")

    plt.tight_layout()
    plt.show()

    # ===================================
    # SCREENER (TARAMA) MODU ÇALIŞTIRMA
    # ===================================
    screener_watchlist = [
        {"name": "Bitcoin", "ticker": "BTC-USD", "type": "CRYPTO"},
        {"name": "Ethereum", "ticker": "ETH-USD", "type": "CRYPTO"},
        {"name": "Solana", "ticker": "SOL-USD", "type": "CRYPTO"},
        {"name": "Nasdaq 100", "ticker": "^IXIC", "type": "INDEX"},
        {"name": "S&P 500", "ticker": "^GSPC", "type": "INDEX"},
        {"name": "Gold", "ticker": "GC=F", "type": "COMMODITY"},
        {"name": "Silver", "ticker": "SI=F", "type": "COMMODITY"}
    ]

    print("\n" + "=" * 80)
    print("DÖNGÜSEL STRATEJİ SCREENER (PİYASA TARAMA) RAPORU")
    print("=" * 80)
    df_screen = run_cycle_screener(screener_watchlist)
    if not df_screen.empty:
        display_cols = ["Varlık", "Ticker", "Fiyat", "Coord", "Faz", "İlerleme (%)", "R/R", "Skor", "Sinyal"]
        print(df_screen[display_cols].to_string(index=False))

