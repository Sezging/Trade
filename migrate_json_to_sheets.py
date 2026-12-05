from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from screener_birlesik import (
    PORTFOLIO_FILE,
    REPORT_DIR,
    _filter_valid_portfolio_items,
    _load_local_daily_lock,
    detect_currency,
    format_instrument_name,
    normalize_group,
    safe_float,
)
from sheets_sync import (
    read_daily_lock_from_sheet,
    read_portfolio_from_sheet,
    sheets_enabled,
    write_daily_lock_to_sheet,
    write_portfolio_to_sheet,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migrate_json_to_sheets")


def _normalize_position(raw: dict[str, Any], idx: int) -> dict[str, Any]:
    sym = str(raw.get("Sembol", "")).strip().upper()
    grp = normalize_group(str(raw.get("Grup", "")))
    ccy = str(raw.get("Para Birimi") or detect_currency(sym, grp)).strip()
    pos_id = str(raw.get("ID") or f"LEGACY-{idx + 1}-{sym}").strip()
    status = str(raw.get("Durum") or "AÇIK").strip().upper()

    exit_type = raw.get("Kapanış Tipi")
    exit_time = raw.get("Çıkış Zamanı")
    exit_px = raw.get("Çıkış Fiyatı")

    return {
        "ID": pos_id,
        "Açılış Zamanı": str(raw.get("Açılış Zamanı") or ""),
        "Kaynak Rapor": str(raw.get("Kaynak Rapor") or "portfoy_test.json"),
        "Grup": grp,
        "Enstrüman": str(raw.get("Enstrüman") or format_instrument_name(sym)),
        "Para Birimi": ccy,
        "Sembol": sym,
        "Yön": str(raw.get("Yön") or "AL").strip().upper(),
        "Miktar": safe_float(raw.get("Miktar"), 0.0),
        "Giriş Fiyatı": round(safe_float(raw.get("Giriş Fiyatı"), 0.0), 6),
        "TP": round(safe_float(raw.get("TP"), 0.0), 6),
        "SL": round(safe_float(raw.get("SL"), 0.0), 6),
        "Durum": status,
        "Kapanış Tipi": None if exit_type in ("", None) else str(exit_type),
        "Çıkış Zamanı": None if exit_time in ("", None) else str(exit_time),
        "Çıkış Fiyatı": None if exit_px in ("", None) else round(safe_float(exit_px), 6),
        "Gerçekleşen K/Z": round(safe_float(raw.get("Gerçekleşen K/Z"), 0.0), 6),
        "Not": str(raw.get("Not") or "Eski JSON'dan aktarıldı"),
    }


def migrate_portfolio() -> int:
    if not PORTFOLIO_FILE.exists():
        logger.info("Yerel portföy JSON dosyası bulunamadı: %s", PORTFOLIO_FILE)
        return 0

    raw_data = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
    if not isinstance(raw_data, list):
        logger.warning("Portföy JSON listesi geçerli değil.")
        return 0

    local_valid = _filter_valid_portfolio_items(raw_data)
    local_normalized = [_normalize_position(item, i) for i, item in enumerate(local_valid)]

    existing_sheet = read_portfolio_from_sheet()
    merged_by_id: dict[str, dict[str, Any]] = {}

    for item in existing_sheet:
        norm = _normalize_position(item, len(merged_by_id))
        merged_by_id[norm["ID"]] = norm

    added = 0
    for item in local_normalized:
        if item["ID"] not in merged_by_id:
            merged_by_id[item["ID"]] = item
            added += 1

    write_portfolio_to_sheet(list(merged_by_id.values()))
    logger.info(
        "Portföy aktarımı tamamlandı: yerel %d kayıt, yeni eklenen %d, toplam Sheets kaydı %d.",
        len(local_normalized),
        added,
        len(merged_by_id),
    )
    return added


def migrate_daily_locks() -> int:
    lock_files = sorted(REPORT_DIR.glob("karar_kilidi_*.json"))
    if not lock_files:
        logger.info("Yerel günlük kilit JSON dosyası bulunamadı.")
        return 0

    total_added = 0
    for lf in lock_files:
        date_str = lf.stem.removeprefix("karar_kilidi_").strip()
        if not date_str:
            continue
        local_entries = _load_local_daily_lock(date_str)
        if not local_entries:
            continue

        sheet_entries = read_daily_lock_from_sheet(date_str)
        merged = dict(local_entries)
        merged.update(sheet_entries)
        added_for_day = max(0, len(merged) - len(sheet_entries))
        write_daily_lock_to_sheet(date_str, merged)
        total_added += added_for_day
        logger.info("Günlük kilit (%s): %d kayıt senkronize edildi.", date_str, len(merged))

    return total_added


def main() -> None:
    if not sheets_enabled():
        raise RuntimeError(
            "Google Sheets bağlantısı aktif değil. service_account.json veya Secrets/env ayarlarını kontrol edin."
        )
    p_added = migrate_portfolio()
    l_added = migrate_daily_locks()
    logger.info("Aktarım bitti. Yeni eklenen pozisyon: %d | Yeni kilit kaydı: %d", p_added, l_added)


if __name__ == "__main__":
    main()