from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
import gspread
from google.oauth2.service_account import Credentials

DEFAULT_GOOGLE_SHEET_ID = "18sptWc58oo4SiyDkid4f95dldn8Q202kmFAF3N6gTxw"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

PORTFOLIO_HEADERS = [
    "ID",
    "Açılış Zamanı",
    "Kaynak Rapor",
    "Grup",
    "Enstrüman",
    "Para Birimi",
    "Sembol",
    "Yön",
    "Miktar",
    "Giriş Fiyatı",
    "TP",
    "SL",
    "Durum",
    "Kapanış Tipi",
    "Çıkış Zamanı",
    "Çıkış Fiyatı",
    "Gerçekleşen K/Z",
    "Not",
]

LOCK_HEADERS = ["Tarih_Gunu", "Kilit_Key", "Payload_JSON"]

ARCHIVE_HEADERS = [
    "Rapor Günü",
    "Grup",
    "Sembol",
    "Para Birimi",
    "Tarih",
    "Piyasa",
    "Açılış",
    "Son",
    "Trend",
    "Sinyal",
    "Hareket",
    "Giriş",
    "TP",
    "SL",
    "R/R",
    "Kalite",
    "Pivot",
    "MOR Üst",
    "MOR Alt",
    "5DPR Üst",
    "5DPR Alt",
    "Kilit Modu",
]


def _get_sheet_id() -> str:
    sid = os.getenv("GOOGLE_SHEET_ID", "").strip()
    if sid:
        return sid
    try:
        import streamlit as st

        if hasattr(st, "secrets") and "GOOGLE_SHEET_ID" in st.secrets:
            val = str(st.secrets["GOOGLE_SHEET_ID"]).strip()
            if val:
                return val
    except Exception:
        pass
    return DEFAULT_GOOGLE_SHEET_ID


def _get_credentials() -> Credentials | None:
    try:
        import streamlit as st

        if hasattr(st, "secrets") and "gcp_service_account" in st.secrets:
            info = dict(st.secrets["gcp_service_account"])
            return Credentials.from_service_account_info(info, scopes=SCOPES)
    except Exception:
        pass

    raw_json = os.getenv("GCP_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        return Credentials.from_service_account_info(json.loads(raw_json), scopes=SCOPES)

    env_path = os.getenv("GCP_SERVICE_ACCOUNT_FILE", "").strip()
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    here = Path(__file__).resolve().parent
    candidates.extend([
        Path.cwd() / "service_account.json",
        here / "service_account.json",
    ])

    for cand in candidates:
        p = cand.resolve()
        if p.exists() and p.is_file():
            return Credentials.from_service_account_file(str(p), scopes=SCOPES)
    return None


def sheets_enabled() -> bool:
    return bool(_get_sheet_id() and _get_credentials() is not None)


def get_spreadsheet() -> gspread.Spreadsheet:
    sheet_id = _get_sheet_id()
    if not sheet_id:
        raise RuntimeError("GOOGLE_SHEET_ID tanımlanmamış.")
    creds = _get_credentials()
    if creds is None:
        raise RuntimeError("Google Service Account kimlik bilgisi (service_account.json veya Secrets) bulunamadı.")
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id)


def _get_or_create_ws(sh: gspread.Spreadsheet, title: str, headers: list[str]) -> gspread.Worksheet:
    try:
        ws = sh.worksheet(title)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=title, rows=500, cols=max(10, len(headers)))
    first_row = ws.row_values(1)
    if not first_row:
        ws.update(values=[headers], range_name="A1")
    return ws


def read_portfolio_from_sheet() -> list[dict[str, Any]]:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "portfoy", PORTFOLIO_HEADERS)
    records = ws.get_all_records()
    cleaned: list[dict[str, Any]] = []
    for r in records:
        if not isinstance(r, dict) or not str(r.get("Sembol", "")).strip():
            continue
        item = dict(r)
        for null_col in ("Kapanış Tipi", "Çıkış Zamanı", "Çıkış Fiyatı"):
            if item.get(null_col) == "":
                item[null_col] = None
        cleaned.append(item)
    return cleaned


def write_portfolio_to_sheet(positions: list[dict[str, Any]]) -> None:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "portfoy", PORTFOLIO_HEADERS)
    rows: list[list[Any]] = []
    for pos in positions:
        rows.append([
            "" if pos.get(col) is None else pos.get(col)
            for col in PORTFOLIO_HEADERS
        ])
    ws.clear()
    ws.update(values=[PORTFOLIO_HEADERS] + rows, range_name="A1")


def read_daily_lock_from_sheet(date_str: str) -> dict[str, dict[str, Any]]:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "gunluk_kilit", LOCK_HEADERS)
    rows = ws.get_all_records()
    entries: dict[str, dict[str, Any]] = {}
    for r in rows:
        if str(r.get("Tarih_Gunu", "")).strip() == date_str:
            k = str(r.get("Kilit_Key", "")).strip()
            raw_p = r.get("Payload_JSON", "")
            if k and raw_p:
                try:
                    entries[k] = json.loads(raw_p) if isinstance(raw_p, str) else dict(raw_p)
                except Exception:
                    pass
    return entries


def write_daily_lock_to_sheet(date_str: str, entries: dict[str, dict[str, Any]]) -> None:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "gunluk_kilit", LOCK_HEADERS)
    existing = ws.get_all_records()
    kept_rows: list[list[Any]] = []
    for r in existing:
        if str(r.get("Tarih_Gunu", "")).strip() != date_str:
            kept_rows.append([
                r.get("Tarih_Gunu", ""),
                r.get("Kilit_Key", ""),
                r.get("Payload_JSON", ""),
            ])
    for k, payload in entries.items():
        kept_rows.append([date_str, k, json.dumps(payload, ensure_ascii=False)])
    ws.clear()
    ws.update(values=[LOCK_HEADERS] + kept_rows, range_name="A1")


def write_screener_archive_to_sheet(rows: list[dict[str, Any]], worksheet_title: str = "screener_arsiv") -> None:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, worksheet_title, ARCHIVE_HEADERS)
    existing = ws.get_all_records()

    target_days = {str(r.get("Rapor Günü", "")).strip() for r in rows if r.get("Rapor Günü")}
    kept_rows: list[list[Any]] = []
    for r in existing:
        day_val = str(r.get("Rapor Günü", "")).strip()
        if day_val not in target_days:
            kept_rows.append(["" if r.get(h) is None else r.get(h) for h in ARCHIVE_HEADERS])

    new_rows: list[list[Any]] = [
        ["" if r.get(h) is None else r.get(h) for h in ARCHIVE_HEADERS]
        for r in rows
    ]

    all_data = [ARCHIVE_HEADERS] + kept_rows + new_rows
    needed_rows = max(len(all_data) + 50, 500)
    if ws.row_count < needed_rows:
        ws.resize(rows=needed_rows, cols=len(ARCHIVE_HEADERS))
    ws.clear()
    ws.update(values=all_data, range_name="A1")


def read_screener_archive_from_sheet(worksheet_title: str = "screener_arsiv") -> list[dict[str, Any]]:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, worksheet_title, ARCHIVE_HEADERS)
    records = ws.get_all_records()
    cleaned: list[dict[str, Any]] = []
    for r in records:
        if not isinstance(r, dict) or not str(r.get("Sembol", "")).strip():
            continue
        item = dict(r)
        day_val = str(item.get("Rapor Günü") or item.get("Tarih") or "").strip()
        if day_val:
            item["Rapor Günü"] = day_val
        cleaned.append(item)
    return cleaned

def _parse_number_tr_us(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        num = float(val)
        return default if (num != num or num in (float("inf"), float("-inf"))) else num
    s = str(val).strip().replace(" ", "").replace("\u00a0", "")
    for unit in ("TRY", "USD", "PUAN", "$", "₺"):
        s = s.replace(unit, "")
    if not s or s == "-":
        return default
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        num = float(s)
        return default if (num != num or num in (float("inf"), float("-inf"))) else num
    except (TypeError, ValueError):
        return default


NUMERIC_PORTFOLIO_COLS = ("Miktar", "Giriş Fiyatı", "TP", "SL", "Çıkış Fiyatı", "Gerçekleşen K/Z")


def read_portfolio_from_sheet() -> list[dict[str, Any]]:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "portfoy", PORTFOLIO_HEADERS)
    records = ws.get_all_records(value_render_option="UNFORMATTED_VALUE")
    cleaned: list[dict[str, Any]] = []
    for r in records:
        if not isinstance(r, dict) or not str(r.get("Sembol", "")).strip():
            continue
        item = dict(r)
        for null_col in ("Kapanış Tipi", "Çıkış Zamanı", "Çıkış Fiyatı"):
            if item.get(null_col) == "":
                item[null_col] = None
        for num_col in NUMERIC_PORTFOLIO_COLS:
            if item.get(num_col) is not None:
                item[num_col] = _parse_number_tr_us(item.get(num_col), 0.0)
        cleaned.append(item)
    return cleaned


def write_portfolio_to_sheet(positions: list[dict[str, Any]]) -> None:
    sh = get_spreadsheet()
    ws = _get_or_create_ws(sh, "portfoy", PORTFOLIO_HEADERS)
    rows: list[list[Any]] = []
    for pos in positions:
        row_vals: list[Any] = []
        for col in PORTFOLIO_HEADERS:
            v = pos.get(col)
            if v is None:
                row_vals.append("")
            elif col in NUMERIC_PORTFOLIO_COLS:
                row_vals.append(_parse_number_tr_us(v, 0.0))
            else:
                row_vals.append(v)
        rows.append(row_vals)
    ws.clear()
    ws.update(values=[PORTFOLIO_HEADERS] + rows, range_name="A1", value_input_option="USER_ENTERED")