from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import numpy as np
import pandas as pd
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from screener_birlesik1 import (
    GROUPS,
    IST,
    REPORT_DIR,
    calc_position_pnl,
    close_open_position_by_id,
    detect_currency,
    evaluate_and_autoclose_positions,
    fetch_live_ohlc_for_symbols,
    is_crypto_0300_window_ready,
    is_market_open_for_group,
    is_today_report_file,
    load_daily_lock,
    load_portfolio_records,
    normalize_group,
    normalize_side,
    normalize_status,
    open_new_position,
    run_daily_screener,
    safe_float,
    today_report_filename,
    update_live_wicks_in_csv,
)
from sheets_sync import read_screener_archive_from_sheet, sheets_enabled

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("telegram_bot")

DEFAULT_MIN_RR = 1.70
MAX_TG_MSG_LEN = 3900
DEFAULT_BOT_TOKEN = "9162548175:AAGbfU8ywX35amTKNq11aUiXWtj6dWY4LMg"
TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or DEFAULT_BOT_TOKEN).strip()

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


def get_ist_tz():
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=3))


IST_TZ = IST or get_ist_tz()


def load_allowed_chat_ids() -> set[int]:
    raw = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
    if not raw:
        return set()
    allowed: set[int] = set()
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            allowed.add(int(p))
        except ValueError:
            logger.warning("Geçersiz TELEGRAM_ALLOWED_CHAT_IDS değeri atlandı: %s", p)
    return allowed


ALLOWED_CHAT_IDS: set[int] = load_allowed_chat_ids()


def format_instrument_name(sym: str) -> str:
    s = str(sym or "").strip().upper()
    if s in INSTRUMENT_LABELS:
        return INSTRUMENT_LABELS[s]
    if s.endswith("-USD"):
        return s[:-4]
    if s.endswith(".IS"):
        return s[:-3]
    return s


def is_authorized(update: Update) -> bool:
    if not ALLOWED_CHAT_IDS:
        return True
    chat = update.effective_chat
    return bool(chat and chat.id in ALLOWED_CHAT_IDS)


def has_single_daily_lock(today_str: str) -> bool:
    bundle = load_daily_lock(today_str)
    entries = bundle.get("entries")
    return isinstance(entries, dict) and len(entries) > 0


def format_market_status_block(now_ist: datetime) -> str:
    current_ist = now_ist.astimezone(IST_TZ)
    lines = ["<b>Piyasa Durumları (TSİ):</b>"]
    for grp in GROUPS:
        grp_norm = normalize_group(grp)
        is_open = is_market_open_for_group(grp_norm, current_ist)
        durum = "AÇIK" if is_open else "KAPALI"
        lines.append(f"  • <b>{html.escape(grp_norm)}</b>: <code>{durum}</code>")
    return "\n".join(lines)


def get_latest_screener_csv() -> Path | None:
    if not REPORT_DIR.exists():
        return None
    files = sorted(REPORT_DIR.glob("screener_*.csv"), reverse=True)
    return files[0] if files else None


def _normalize_screener_df(df: pd.DataFrame, now_ist: datetime) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if "Piyasa Durumu" in out.columns and "Piyasa" not in out.columns:
        out = out.rename(columns={"Piyasa Durumu": "Piyasa"})
    if "Grup" in out.columns:
        out["Grup"] = out["Grup"].astype(str).map(normalize_group)
        out["Piyasa"] = [
            "AÇIK" if is_market_open_for_group(g, now_ist) else "KAPALI"
            for g in out["Grup"]
        ]
    else:
        out["Piyasa"] = "KAPALI"

    for num_col in ("Açılış", "Son", "Giriş", "TP", "SL", "R/R", "Pivot", "MOR Üst", "MOR Alt", "5DPR Üst", "5DPR Alt"):
        if num_col in out.columns:
            out[num_col] = out[num_col].map(lambda v: safe_float(v, default=np.nan))

    if "Sembol" in out.columns:
        out["Sembol"] = out["Sembol"].astype(str).str.strip().str.upper()
        if "Para Birimi" not in out.columns:
            grp_col = out["Grup"].tolist() if "Grup" in out.columns else [""] * len(out)
            out["Para Birimi"] = [detect_currency(s, g) for s, g in zip(out["Sembol"], grp_col)]
        out["Enstrüman"] = out["Sembol"].map(format_instrument_name)
    return out


def _load_latest_sheets_archive_df(now_ist: datetime) -> pd.DataFrame:
    if not sheets_enabled():
        return pd.DataFrame()
    try:
        rows = read_screener_archive_from_sheet("screener_arsiv")
        if not rows:
            return pd.DataFrame()
        df_arch = pd.DataFrame(rows)
        day_col = "Rapor Günü" if "Rapor Günü" in df_arch.columns else ("Tarih" if "Tarih" in df_arch.columns else None)
        if day_col:
            days = sorted(
                {str(d).strip() for d in df_arch[day_col].dropna().tolist() if str(d).strip()},
                reverse=True,
            )
            if days:
                df_arch = df_arch[df_arch[day_col].astype(str).str.strip() == days[0]].copy()
        return _normalize_screener_df(df_arch, now_ist)
    except Exception as exc:
        logger.warning("Google Sheets screener_arsiv okunamadı: %s", exc)
        return pd.DataFrame()


def load_screener_df(force_refresh: bool = False) -> tuple[pd.DataFrame, str]:
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    today_str = now_ist.strftime("%Y-%m-%d")
    today_csv = REPORT_DIR / today_report_filename(now_ist)
    lock_exists = has_single_daily_lock(today_str)
    crypto_03_ok = is_crypto_0300_window_ready(now_ist)

    status_note = ""
    if force_refresh:
        try:
            df_res, csv_p = run_daily_screener(save_files=True, target_date_str=today_str)
            target_csv = csv_p if (csv_p and csv_p.exists()) else today_csv
            if target_csv.exists() and is_today_report_file(target_csv, now_ist):
                df_res = update_live_wicks_in_csv(target_csv, now_ist)
            if lock_exists:
                status_note = f"Günlük kilit aktif ({today_str}): kararlar sabit, açık piyasaların fitil ve son fiyatı güncellendi."
            elif not crypto_03_ok:
                status_note = "03:00 TSİ kripto kapanış/açılış penceresi henüz oluşmadı; kripto yeni kilidi 03:00 TSİ sonrasında alınır."
            else:
                status_note = f"Tek seferlik günlük kilit oluşturuldu ({today_str})."
            norm = _normalize_screener_df(df_res, now_ist)
            if not norm.empty:
                return norm, status_note
        except Exception as exc:
            logger.error("Tarama/fitil yenileme hatası: %s", exc)

    latest = get_latest_screener_csv()
    if latest is not None and latest.exists():
        try:
            df = pd.read_csv(latest)
            norm = _normalize_screener_df(df, now_ist)
            if not norm.empty:
                return norm, status_note
        except Exception as exc:
            logger.error("CSV okunamadı (%s): %s", latest.name, exc)

    sheets_df = _load_latest_sheets_archive_df(now_ist)
    if not sheets_df.empty:
        return sheets_df, status_note

    try:
        df_res, _ = run_daily_screener(save_files=True, target_date_str=today_str)
        return _normalize_screener_df(df_res, now_ist), status_note
    except Exception as exc:
        logger.error("İlk günlük tarama oluşturulamadı: %s", exc)
        return pd.DataFrame(), status_note


def sync_portfolio_and_autoclose(df_screen: pd.DataFrame) -> tuple[list[dict], list[str], dict[str, float]]:
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    positions = load_portfolio_records()

    csv_price_map: dict[str, float] = {}
    if not df_screen.empty and "Sembol" in df_screen.columns and "Son" in df_screen.columns:
        for s_val, p_val in zip(df_screen["Sembol"], df_screen["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p) and num_p > 0:
                csv_price_map[str(s_val).strip().upper()] = num_p

    open_syms = tuple(
        sorted({
            str(p.get("Sembol", "")).strip().upper()
            for p in positions
            if normalize_status(p.get("Durum")) == "AÇIK" and p.get("Sembol")
        })
    )
    ohlc_map = fetch_live_ohlc_for_symbols.__wrapped__(open_syms) if open_syms else {}

    positions, raw_closed_events, price_map = evaluate_and_autoclose_positions(
        positions=positions,
        ohlc_map=ohlc_map,
        csv_price_map=csv_price_map,
        now_ist=now_ist,
    )
    closed_events = [html.escape(ev) for ev in raw_closed_events]
    return positions, closed_events, price_map


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Şimdi Güncelle", callback_data="cmd_guncelle")],
        [
            InlineKeyboardButton("Pozisyon Açılabilir", callback_data="cmd_adaylar"),
            InlineKeyboardButton("Long Adayları", callback_data="cmd_long"),
            InlineKeyboardButton("Short Adayları", callback_data="cmd_short"),
        ],
        [InlineKeyboardButton("Portföy & Açık İşlemler", callback_data="cmd_portfoy")],
    ])


def _truncate_message(text: str, limit: int = MAX_TG_MSG_LEN) -> str:
    if len(text) <= limit:
        return text
    suffix = "\n\n<i>... liste mesaj boyutu sınırına göre kısaltıldı.</i>"
    return text[: max(0, limit - len(suffix))] + suffix


def format_update_summary_text(
    df: pd.DataFrame,
    positions: list[dict],
    closed_events: list[str],
    now_ist: datetime,
    note: str = "",
) -> str:
    current_ist = now_ist.astimezone(IST_TZ)
    ts_str = current_ist.strftime("%Y-%m-%d %H:%M TSİ")

    total_cnt = len(df) if df is not None else 0
    if df is not None and not df.empty and "Hareket" in df.columns:
        actions = df["Hareket"].astype(str).str.strip().str.upper()
        al_cnt = int((actions == "AL").sum())
        sat_cnt = int((actions == "SAT").sum())
        if "R/R" in df.columns:
            rr_vals = pd.to_numeric(df["R/R"], errors="coerce")
            open_series = (
                df["Piyasa"].astype(str).str.strip().str.upper() == "AÇIK"
                if "Piyasa" in df.columns
                else pd.Series([True] * len(df), index=df.index)
            )
            cand_cnt = int((open_series & actions.isin(["AL", "SAT"]) & (rr_vals >= DEFAULT_MIN_RR)).sum())
        else:
            cand_cnt = al_cnt + sat_cnt
    else:
        al_cnt = 0
        sat_cnt = 0
        cand_cnt = 0

    open_cnt = sum(1 for p in positions if normalize_status(p.get("Durum")) == "AÇIK")

    lines = [
        f"✅ <b>Güncelleme Tamamlandı</b> (<code>{html.escape(ts_str)}</code>)",
        f"• Taranan Enstrüman: <b>{total_cnt}</b>",
        f"• Aktif Long (AL): <b>{al_cnt}</b> | Aktif Short (SAT): <b>{sat_cnt}</b>",
        f"• R/R ≥ {DEFAULT_MIN_RR:.2f} Pozisyon Açılabilir: <b>{cand_cnt}</b>",
        f"• Açık Pozisyon Sayısı: <b>{open_cnt}</b>",
    ]

    if note:
        lines.append(f"\n<i>{html.escape(note)}</i>")

    lines.append("")
    lines.append(format_market_status_block(current_ist))

    if closed_events:
        lines.append("")
        lines.append("<b>Otomatik Kapananlar:</b>")
        for ev in closed_events:
            lines.append(f"• {ev}")

    return _truncate_message("\n".join(lines).strip())


def format_candidates_text(
    df: pd.DataFrame,
    side: str | None = None,
    min_rr: float = DEFAULT_MIN_RR,
    now_ist: datetime | None = None,
) -> str:
    if df.empty:
        return "Screener verisi bulunamadı. Önce /guncelle çalıştırın."

    current_ist = (now_ist or datetime.now(IST_TZ)).astimezone(IST_TZ)
    sub = df.copy()

    if "Grup" in sub.columns:
        grp_norm = sub["Grup"].astype(str).map(normalize_group)
        mkt_open_mask = grp_norm.map(lambda g: is_market_open_for_group(g, current_ist))
    elif "Piyasa" in sub.columns:
        mkt_open_mask = sub["Piyasa"].astype(str).str.strip().str.upper() == "AÇIK"
    else:
        mkt_open_mask = pd.Series([True] * len(sub), index=sub.index)

    sub = sub[mkt_open_mask]

    if "R/R" in sub.columns:
        rr_num = pd.to_numeric(sub["R/R"], errors="coerce")
        sub = sub[rr_num >= min_rr]

    if "Hareket" in sub.columns:
        act_norm = sub["Hareket"].astype(str).str.strip().str.upper()
        if side in ("AL", "SAT"):
            sub = sub[act_norm == side]
        else:
            sub = sub[act_norm.isin(["AL", "SAT"])]

    if sub.empty:
        tag = f" ({side})" if side else ""
        return f"Açık piyasalarda R/R ≥ {min_rr:.2f} kriterine uygun{tag} aday bulunamadı."

    sub = sub.copy()
    sub["_rr_sort"] = pd.to_numeric(sub.get("R/R", 0.0), errors="coerce").fillna(0.0)
    sub = sub.sort_values(by=["Grup", "_rr_sort"], ascending=[True, False]).head(20)

    if side == "AL":
        title = "Long Adayları"
    elif side == "SAT":
        title = "Short Adayları"
    else:
        title = "Pozisyon Açılabilir"

    lines = [f"<b>{html.escape(title)}</b> (R/R ≥ <b>{min_rr:.2f}</b>)", ""]

    for _, r in sub.iterrows():
        grp_raw = normalize_group(str(r.get("Grup", "")))
        sym_raw = str(r.get("Sembol", "")).strip().upper()
        act_raw = str(r.get("Hareket", "")).strip().upper()
        badge = "🟢" if act_raw == "AL" else ("🔴" if act_raw == "SAT" else "⚪")

        name_raw = str(r.get("Enstrüman") or format_instrument_name(sym_raw))
        ccy_raw = str(r.get("Para Birimi") or detect_currency(sym_raw, grp_raw))

        entry = safe_float(r.get("Giriş"), 0.0)
        tp = safe_float(r.get("TP"), 0.0)
        sl = safe_float(r.get("SL"), 0.0)
        rr = safe_float(r.get("R/R"), 0.0)

        lines.append(
            f"{badge} <b>{html.escape(act_raw)}</b> | {html.escape(name_raw)} "
            f"(<code>{html.escape(sym_raw)}</code>) {html.escape(grp_raw)}\n"
            f"Giriş: <code>{entry:.4f}</code> | TP: <code>{tp:.4f}</code> | "
            f"SL: <code>{sl:.4f}</code> {html.escape(ccy_raw)} | R/R: <b>{rr:.2f}</b>"
        )

    return _truncate_message("\n".join(lines).strip())


def format_portfolio_text(positions: list[dict], price_map: dict[str, float], closed_events: list[str]) -> str:
    lines = ["<b>Portföy Özeti</b>", ""]
    if closed_events:
        lines.append("<b>Otomatik Kapananlar:</b>")
        for ev in closed_events:
            lines.append(f"• {ev}")
        lines.append("")

    for ccy in ["USD", "TRY", "PUAN"]:
        c_pos = [
            p for p in positions
            if (p.get("Para Birimi") or detect_currency(str(p.get("Sembol", "")), str(p.get("Grup", "")))) == ccy
        ]
        open_pos = [p for p in c_pos if normalize_status(p.get("Durum")) == "AÇIK"]
        closed_pos = [p for p in c_pos if normalize_status(p.get("Durum")) == "KAPALI"]

        realized = sum(safe_float(p.get("Gerçekleşen K/Z"), 0.0) for p in closed_pos)
        u_vals = [
            v for p in open_pos
            if (v := calc_position_pnl(p, price_map.get(str(p.get("Sembol", "")).strip().upper()))) is not None
        ]
        unrealized = sum(u_vals) if u_vals else 0.0
        safe_ccy = html.escape(ccy)

        lines.append(
            f"<b>[{safe_ccy}]</b> Açık: <b>{len(open_pos)}</b> | Kapalı: <b>{len(closed_pos)}</b> | "
            f"Açık K/Z: <b>{unrealized:+.4f} {safe_ccy}</b> | Gerçekleşen: <b>{realized:+.4f} {safe_ccy}</b>"
        )
        for p in open_pos:
            sym_raw = str(p.get("Sembol", "")).strip().upper()
            sym = html.escape(sym_raw)
            lbl = html.escape(str(p.get("Enstrüman") or format_instrument_name(sym_raw)))
            side_raw = normalize_side(p.get("Yön"))
            side = html.escape(side_raw)
            badge = "🟢" if side_raw == "AL" else ("🔴" if side_raw == "SAT" else "⚪")
            qty = safe_float(p.get("Miktar"), 0.0)
            entry = safe_float(p.get("Giriş Fiyatı"), 0.0)
            u_pnl = calc_position_pnl(p, price_map.get(sym_raw))
            pnl_str = f"{u_pnl:+.4f} {safe_ccy}" if u_pnl is not None else "N/A"
            lines.append(
                f"  {badge} {lbl} (<code>{sym}</code>) <b>{side}</b> "
                f"x{qty:g} @ <code>{entry:.4f}</code> | K/Z: <b>{pnl_str}</b>"
            )
        lines.append("")

    return _truncate_message("\n".join(lines).strip())


async def _run_guncelle_message(chat_id: int, context: ContextTypes.DEFAULT_TYPE, edit_msg=None) -> None:
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    df, note = load_screener_df(force_refresh=True)
    positions, closed_events, _ = sync_portfolio_and_autoclose(df)
    full_txt = format_update_summary_text(df, positions, closed_events, now_ist, note=note)
    if edit_msg is not None:
        await edit_msg.edit_text(text=full_txt, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())
    else:
        await context.bot.send_message(
            chat_id=chat_id,
            text=full_txt,
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    await update.message.reply_text(
        "<b>Portföy & Sinyal Botu Aktif</b>\n"
        "Komutlar: /guncelle, /adaylar, /long, /short, /portfoy, /ac, /kapat, /id",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat and update.message:
        await update.message.reply_text(f"Chat ID: <code>{chat.id}</code>", parse_mode=ParseMode.HTML)


async def guncelle_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message or not update.effective_chat:
        return
    msg = await update.message.reply_text("Tarama, piyasa durumu ve TP/SL fitil kontrolü çalıştırılıyor...")
    await _run_guncelle_message(update.effective_chat.id, context, edit_msg=msg)


async def adaylar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    df, _ = load_screener_df(force_refresh=False)
    await update.message.reply_text(
        format_candidates_text(df, side=None, min_rr=DEFAULT_MIN_RR, now_ist=now_ist),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def long_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    df, _ = load_screener_df(force_refresh=False)
    await update.message.reply_text(
        format_candidates_text(df, side="AL", min_rr=DEFAULT_MIN_RR, now_ist=now_ist),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def short_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    df, _ = load_screener_df(force_refresh=False)
    await update.message.reply_text(
        format_candidates_text(df, side="SAT", min_rr=DEFAULT_MIN_RR, now_ist=now_ist),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def portfoy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    df, _ = load_screener_df(force_refresh=False)
    positions, closed_events, price_map = sync_portfolio_and_autoclose(df)
    await update.message.reply_text(
        format_portfolio_text(positions, price_map, closed_events),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def ac_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Kullanım: <code>/ac SEMBOL MIKTAR [GIRIS]</code>\n"
            "Yön sorulmaz; tarama sonucu ne diyorsa (Long/Short) o yönde açılır.\n"
            "Örnek: <code>/ac BTC-USD 0.1</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    sym = args[0].strip().upper()
    qty = safe_float(args[1].replace(",", "."), default=0.0)
    if qty <= 0:
        await update.message.reply_text("Miktar sıfırdan büyük geçerli bir sayı olmalıdır.")
        return

    df, _ = load_screener_df(force_refresh=False)
    matched = df[df["Sembol"] == sym] if (not df.empty and "Sembol" in df.columns) else pd.DataFrame()
    row = matched.iloc[0] if not matched.empty else None

    hint_grp = normalize_group(str(row.get("Grup", ""))) if row is not None else ""
    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)

    if len(args) >= 3:
        entry_px = safe_float(args[2].replace(",", "."), default=0.0)
        if entry_px <= 0:
            await update.message.reply_text("Giriş fiyatı sıfırdan büyük geçerli bir sayı olmalıdır.")
            return
    elif row is not None:
        entry_px = safe_float(row.get("Giriş"), default=0.0)
        if entry_px <= 0:
            entry_px = safe_float(row.get("Son"), default=0.0)
        if entry_px <= 0:
            await update.message.reply_text("Raporda geçerli giriş fiyatı bulunamadı; fiyatı elle girin: /ac SEMBOL MIKTAR FIYAT")
            return
    else:
        await update.message.reply_text("Sembol raporda bulunamadı; giriş fiyatı yazın: /ac SEMBOL MIKTAR FIYAT")
        return

    tp_px = safe_float(row.get("TP"), 0.0) if row is not None else 0.0
    sl_px = safe_float(row.get("SL"), 0.0) if row is not None else 0.0

    ok, msg = open_new_position(
        sym=sym,
        qty=qty,
        entry_px=entry_px,
        tp_px=tp_px,
        sl_px=sl_px,
        grp=hint_grp,
        df_screen=df,
        note="Telegram üzerinden tarama yönüne göre açıldı",
        now_ist=now_ist,
    )
    prefix = "✅ " if ok else "⛔ "
    await update.message.reply_text(
        f"{prefix}{html.escape(msg)}",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def kapat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update) or not update.message:
        return
    args = context.args or []
    if not args:
        await update.message.reply_text("Kullanım: <code>/kapat POS_ID [CIKIS_FIYATI]</code>", parse_mode=ParseMode.HTML)
        return

    target_id = args[0].strip()
    positions = load_portfolio_records()
    target = next((p for p in positions if str(p.get("ID", "")) == target_id and normalize_status(p.get("Durum")) == "AÇIK"), None)
    if target is None:
        await update.message.reply_text(f"Açık pozisyon bulunamadı: <code>{html.escape(target_id)}</code>", parse_mode=ParseMode.HTML)
        return

    df, _ = load_screener_df(force_refresh=False)
    price_map: dict[str, float] = {}
    if not df.empty and "Sembol" in df.columns and "Son" in df.columns:
        for s_val, p_val in zip(df["Sembol"], df["Son"]):
            num_p = safe_float(p_val, default=np.nan)
            if not np.isnan(num_p) and num_p > 0:
                price_map[str(s_val).strip().upper()] = num_p

    if len(args) >= 2:
        exit_px = safe_float(args[1].replace(",", "."), default=0.0)
        if exit_px <= 0:
            await update.message.reply_text("Çıkış fiyatı sıfırdan büyük geçerli bir sayı olmalıdır.")
            return
    else:
        sym_key = str(target.get("Sembol", "")).strip().upper()
        exit_px = price_map.get(sym_key) or safe_float(target.get("Giriş Fiyatı"), 0.0)

    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    ok, msg = close_open_position_by_id(target_id, exit_px, now_ist=now_ist)
    prefix = "✅ " if ok else "⛔ "
    await update.message.reply_text(
        f"{prefix}{html.escape(msg)}",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()

    data = query.data or ""
    if data == "cmd_guncelle":
        await _run_guncelle_message(query.message.chat.id, context, edit_msg=query)
        return

    now_ist = datetime.now(IST_TZ).astimezone(IST_TZ)
    df, _ = load_screener_df(force_refresh=False)
    if data == "cmd_adaylar":
        txt = format_candidates_text(df, side=None, min_rr=DEFAULT_MIN_RR, now_ist=now_ist)
    elif data == "cmd_long":
        txt = format_candidates_text(df, side="AL", min_rr=DEFAULT_MIN_RR, now_ist=now_ist)
    elif data == "cmd_short":
        txt = format_candidates_text(df, side="SAT", min_rr=DEFAULT_MIN_RR, now_ist=now_ist)
    elif data == "cmd_portfoy":
        positions, closed_events, price_map = sync_portfolio_and_autoclose(df)
        txt = format_portfolio_text(positions, price_map, closed_events)
    else:
        txt = "Bilinmeyen işlem."

    await query.edit_message_text(text=txt, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())


def main() -> None:
    if not TOKEN or TOKEN == "BURAYA_BOT_TOKEN_YAZIN":
        raise RuntimeError("TELEGRAM_BOT_TOKEN ortam değişkenini ayarlayın veya DEFAULT_BOT_TOKEN alanına yazın.")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("guncelle", guncelle_cmd))
    app.add_handler(CommandHandler("adaylar", adaylar_cmd))
    app.add_handler(CommandHandler("long", long_cmd))
    app.add_handler(CommandHandler("short", short_cmd))
    app.add_handler(CommandHandler("portfoy", portfoy_cmd))
    app.add_handler(CommandHandler("ac", ac_cmd))
    app.add_handler(CommandHandler("kapat", kapat_cmd))
    app.add_handler(CallbackQueryHandler(button_callback))

    logger.info("Telegram bot aktif. Durdurmak için Ctrl+C basın.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()