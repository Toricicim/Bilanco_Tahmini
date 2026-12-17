"""
parse_and_build_dataset.py
==========================
Bilanco_Tahmini reposundaki (docs/model_oncesi/degiskenler.json ve DEGISKEN_LISTESI.md)
veri sozlesmesine uygun olarak:
1. data/kap_raw_xls/ altindaki KAP finansal rapor dosyalarini (2010-2015 BIFF8 .xls ve
   2016-2020 HTML .xls formatlarini) ayristirir.
2. Her sirket-ceyrek icin birim (TL / 1.000 TL / Bin TL / Milyon TL) normalizasyonu yaparak tum
   parasal kalemleri tam TL (TRY) cinsine cevirir.
3. Yillik kumulatif (YTD) gelir ve nakit akisi kalemlerinden tek ceyreklik (3 aylik)
   akislari (Q1 = YTD_Q1, Q2 = 3Aylik veya YTD_Q2 - YTD_Q1, Q3 = 3Aylik veya YTD_Q3 - YTD_Q2,
   Q4 dahil farklar yalniz uyumlu kapsamlarda, gerekirse endekslenerek turetilir.
4. P0 cekirdek finansal oranlari (F01-F14), Turkiye makroekonomik serilerini (M01-M06),
   kuresel jeopolitik/ekonomik/finansal risk serilerini (R01-R04) ve rejim etkilesim
   degiskenlerini (X02-X03) acik gecikme/takvim varsayimlariyla esler; tarihsel
   yayin ve vintage dogrulugunu otomatik olarak garanti etmez.
5. Sonuc veri setini Wide Format .csv olarak kaydeder.
"""

from __future__ import annotations

import html
import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from inflation_adjustments import BASIS_PATH, price_levels, factor, basis_for
from fetch_kap_financials_2010_2020 import SELECTED_COMPANIES
from financial_quality import (
    FinancialValues, atomic_text, calendar_fx_change, cash_flow_total,
    compute_in_quarter_trajectories, finite_sum, gprd_available_series,
    missing_details, ofr_available_series, publication_metadata,
    save_json, save_jsonl_gzip, sha256,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
KAP_RAW_DIR = ROOT_DIR / "data" / "kap_raw_xls"
EXTERNAL_DIR = ROOT_DIR / "data" / "external"
OUTPUT_CSV = ROOT_DIR / "data" / "bist_bilanco_tahmini_2010_2020.csv"

QUARTER_START_DATES = {
    1: "01-01",
    2: "04-01",
    3: "07-01",
    4: "10-01",
}

QUARTER_END_DATES = {
    1: "03-31",
    2: "06-30",
    3: "09-30",
    4: "12-31",
}


def normalize_tr(text: Any) -> str:
    """Türkçe metinleri karşılaştırma için küçük harfe ve standart ASCII karakterlere indirger."""
    if text is None or (isinstance(text, float) and math.isnan(text)):
        return ""
    s = str(text).strip()
    s = s.replace("İ", "i").replace("I", "ı")
    s = s.lower()
    tr_map = str.maketrans("çğıöşüâîû", "cgiosuaiu")
    s = s.translate(tr_map)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def parse_number(val: Any) -> float | None:
    """KAP tablolarındaki sayısal hücreleri float'a çevirir. Boş hücreler None döner (0 değil)."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "--", "nan", "None", "null"):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    elif "." in s:
        parts = s.split(".")
        if (
            len(parts) == 2
            and len(parts[1]) == 3
            and len(parts[0]) >= 1
            and parts[0].lstrip("-").isdigit()
            and parts[1].isdigit()
        ):
            s = s.replace(".", "")
    s = re.sub(r"[^0-9.\-]", "", s)
    if not s or s == "-" or s == ".":
        return None
    try:
        res = float(s)
        return -abs(res) if neg else res
    except ValueError:
        return None


def detect_unit_multiplier(unit_str: str) -> tuple[str, float]:
    """Raporlama birimini (TL, 1.000 TL, Bin TL, Milyon TL) tespit eder ve TL çarpanını döndürür."""
    u_raw = (unit_str or "").strip()
    u = normalize_tr(u_raw)
    if not u:
        return "TL", 1.0
    if "milyon" in u or "1.000.000" in u or "1000000" in u:
        return u_raw, 1_000_000.0
    if "1.000" in u or "1000" in u or "bin" in u or "1,000" in u:
        return u_raw, 1_000.0
    return u_raw, 1.0


def extract_rows_from_biff8(file_path: Path) -> tuple[dict[str, str], list[tuple[str, float | None, float | None]]]:
    """2010-2015 BIFF8 (.xls) dosyasından üstbilgileri ve (etiket, cari_donem, cari_3aylik) satırlarını çıkarır."""
    df = pd.read_excel(file_path, header=None, engine="xlrd")
    meta = {
        "consolidation": "",
        "original_unit": "TL",
        "published_at_header": "",
        "financial_report_published_at": "",
        "embedded_csv_rows_recovered": 0,
    }
    rows: list[tuple[str, float | None, float | None]] = []

    col_ytd = 2
    col_3m: int | None = 4

    for _, r in df.iterrows():
        c0 = str(r[0]).strip() if pd.notna(r[0]) else ""
        # Some legacy KAP BIFF files contain a whole CSV record in column A.
        # Decode the record before interpreting the numeric columns; the number
        # was published but is otherwise invisible to the Excel column reader.
        if c0.startswith('"') and '","' in c0:
            try:
                decoded = next(csv.reader([c0], skipinitialspace=True))
            except csv.Error:
                decoded = []
            if len(decoded) >= 3:
                r = pd.Series(decoded, dtype=object)
                c0 = str(r[0]).strip()
                meta["embedded_csv_rows_recovered"] += 1
        c0_norm = normalize_tr(c0)

        # Dinamik sütun başlığı kontrolü ('Cari Dönem' ve 'Cari Dönem 3 Aylık' hangi sütunda?)
        row_norms = [normalize_tr(r[j]) if j < len(r) and pd.notna(r[j]) else "" for j in range(min(8, len(r)))]
        if any(rn == "cari donem" or rn.startswith("cari donem ") for rn in row_norms[1:]):
            found_ytd = None
            found_3m = None
            for j in range(1, len(row_norms)):
                rn = row_norms[j]
                if rn == "cari donem" and found_ytd is None:
                    found_ytd = j
                elif ("3 aylik" in rn or "uc aylik" in rn) and "cari" in rn and found_3m is None:
                    found_3m = j
            if found_ytd is not None:
                col_ytd = found_ytd
                col_3m = found_3m
            continue

        if not c0:
            continue

        # Üstbilgi satırı: "ASELSAN ... / ASELS , 2010/9 Aylık [] 12.11.2010 11:35:43"
        # veya "KAMUYU AYDINLATMA PLATFORMU [TTRAK] 06.08.2014 17:46:59"
        if ("[]" in c0 or "[" in c0):
            m = re.search(r"\]\s*(\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}:\d{2})", c0)
            if m:
                d_str = m.group(1)
                pts = d_str.split()
                d_parts = pts[0].split(".")
                cand_iso = f"{d_parts[2]}-{d_parts[1]}-{d_parts[0]} {pts[1]}"
                if not meta["published_at_header"] or cand_iso < meta["published_at_header"]:
                    meta["published_at_header"] = cand_iso
                if "[]" in c0:
                    # Cover announcements can precede a later financial version.
                    meta["financial_report_published_at"] = max(meta["financial_report_published_at"], cand_iso)

        if c0_norm == "finansal tablo turu":
            for j in range(1, min(6, len(r))):
                if pd.notna(r[j]) and str(r[j]).strip():
                    if not meta["consolidation"]:
                        meta["consolidation"] = str(r[j]).strip()
                    break
            continue
        if c0_norm == "raporlama birimi":
            for j in range(1, min(6, len(r))):
                if pd.notna(r[j]) and str(r[j]).strip():
                    u_cand = str(r[j]).strip()
                    if meta["original_unit"] == "TL" and u_cand:
                        meta["original_unit"] = u_cand
                    break
            continue

        # In some BIFF exports the generic headers and explicit dates disagree.
        if c0_norm == "donem" and col_3m is not None:
            intervals = {}
            for j in range(1, min(8, len(r))):
                match = re.fullmatch(r"01\.(01|04|07)\.(\d{4})\s*-\s*30\.(06|09)\.\2", str(r[j]).strip())
                if match:
                    start, year, end = match.groups()
                    intervals[year, start, end] = j
            if intervals:
                year = max(k[0] for k in intervals)
                for first, end in (("04", "06"), ("07", "09")):
                    if (year,"01",end) in intervals and (year,first,end) in intervals:
                        pair = intervals[year,"01",end], intervals[year,first,end]
                        if pair != (col_ytd, col_3m):
                            meta["date_columns"] = list(pair)
                        col_ytd, col_3m = pair
            continue
        c_ytd_raw = r[col_ytd] if col_ytd < len(r) else None
        c_3m_raw = r[col_3m] if (col_3m is not None and col_3m < len(r)) else None

        val_ytd = parse_number(c_ytd_raw)
        val_3m = parse_number(c_3m_raw)

        # Bazı 2010-2011 tablolarında Cari Dönem sütunu 4. sütuna kaymış olabilir:
        if val_ytd is None and col_ytd == 2 and len(r) > 4:
            alt_ytd = parse_number(r[4])
            if alt_ytd is not None and parse_number(r[2]) is None and parse_number(r[3]) is None:
                val_ytd = alt_ytd
                val_3m = parse_number(r[6]) if len(r) > 6 else None

        rows.append((c0, val_ytd, val_3m))

    return meta, rows


# Hızlı derlenmiş regex kalıpları (2016-2020 HTML .xls dosyaları için)
RE_UNIT = re.compile(r"Sunum Para Birimi\s*</td>\s*<td[^>]*>\s*([^<]+)", re.I | re.S)
RE_CONS = re.compile(r"Finansal Tablo Niteli[^\s<]*\s*</td>\s*<td[^>]*>\s*([^<]+)", re.I | re.S)
RE_LABEL_TR = re.compile(r'content-tr"[^>]*>\s*([^<]+)', re.I | re.S)
RE_TYPED_CAPTION = re.compile(r'typed-dimension-field-caption"[^>]*>\s*([^<]+)', re.I | re.S)
RE_BASIC_EPS_ROLE = re.compile(r"general_role_310\d+-row-66\b")
RE_CTX_CELL = re.compile(r'<td\s+class="taxonomy-context-value[^"]*"[^>]*>(.*?)</td>', re.I | re.S)
RE_TITLE_VAL = re.compile(r'title="([^"]+)"', re.I | re.S)
RE_INNER_TEXT = re.compile(r"<[^>]+>")


def _context_values(row_html: str):
    ctx_cells = RE_CTX_CELL.findall(row_html)
    parsed_vals: list[float | None] = []
    for cell_html in ctx_cells:
        m_t = RE_TITLE_VAL.search(cell_html)
        if m_t:
            parsed_vals.append(parse_number(m_t.group(1)))
        else:
            txt_val = html.unescape(RE_INNER_TEXT.sub(" ", cell_html)).strip()
            parsed_vals.append(parse_number(txt_val))
    return parsed_vals


def _parse_html_ctx_cells(row_html: str, quarter_index=2) -> tuple[float | None, float | None]:
    """Extract (val_ytd, val_3m) from KAP HTML taxonomy context cells."""
    parsed_vals = _context_values(row_html)
    val_ytd = parsed_vals[0] if len(parsed_vals) >= 1 else None
    val_3m = parsed_vals[quarter_index] if quarter_index is not None and len(parsed_vals) > quarter_index else None
    return val_ytd, val_3m


def extract_rows_from_html_xls(file_path: Path) -> tuple[dict[str, str], list[tuple[str, float | None, float | None]]]:
    """2016-2020 HTML tabanlı (.xls) dosyasından üstbilgileri ve (etiket, cari_donem, cari_3aylik) satırlarını hızla çıkarır."""
    html_text = file_path.read_bytes().decode("utf-8", errors="ignore")

    meta = {
        "consolidation": "",
        "original_unit": "TL",
        "published_at_header": "",
    }
    # Tam KAP bildirim sayfası indirildiyse <table class="financial-table öncesindeki başlığa da bak
    fin_tbl_pos = html_text.find("financial-header-title")
    search_slice = html_text[max(0, fin_tbl_pos - 500) : fin_tbl_pos + 15000] if fin_tbl_pos != -1 else html_text[:30000]
    search_slice_unesc = (
        search_slice.replace("\\u003c", "<")
        .replace("\\u003e", ">")
        .replace('\\"', '"')
        .replace("\\r\\n", " ")
        .replace("\\n", " ")
    )
    m_unit = RE_UNIT.search(search_slice_unesc)
    if m_unit:
        meta["original_unit"] = html.unescape(m_unit.group(1)).strip()
    m_cons = RE_CONS.search(search_slice_unesc)
    if m_cons:
        meta["consolidation"] = html.unescape(m_cons.group(1)).strip()

    rows: list[tuple[str, float | None, float | None]] = []
    # Map explicit current-quarter dates rather than assuming a fixed value position.
    quarter_index = 2
    version = re.search(r"_(\d{4})_Q([1-4])", file_path.name)
    if version and int(version[1]) >= 2021:
        head = html_text[:10000]
        stamp = re.search(r"Gönderim Tarihi:\s*(\d{2})\.(\d{2})\.(\d{4}) (\d{2}:\d{2}:\d{2})", head)
        if stamp and f"Yıl:{version[1]}" in head and f"Periyot:{version[2]}" in head:
            meta["published_at_header"] = f"{stamp[3]}-{stamp[2]}-{stamp[1]} {stamp[4]}"
        # Keep comparative cells tied to the later disclosure, outside of training.
        meta["contexts"] = {"headers": [], "rows": []}
        for header in html_text.split("</tr>"):
            cells = re.findall(r'class="context-header"[^>]*>(.*?)</td>', header, re.S)
            if cells:
                meta["contexts"]["headers"].append([" ".join(html.unescape(RE_INNER_TEXT.sub(" ", cell)).split()) for cell in cells])
        if not m_unit:
            meta["original_unit"] = "unknown"
    match = re.search(r"_(\d{4})_Q([234])", file_path.name)
    if match:
        year, quarter = match[1], int(match[2])
        expected = f"01.{3*quarter-2:02}.{year} - {QUARTER_END_DATES[quarter][3:]}.{3*quarter:02}.{year}"
        if int(year) >= 2021:
            quarter_index = None
        for header in html_text.split("</tr>"):
            if 'class="context-header"' not in header or "3 Aylık" not in header:
                continue
            cells = re.findall(r'class="context-header"[^>]*>(.*?)</td>', header, re.S)
            dates = [re.sub(r"\s+", " ", RE_INNER_TEXT.sub(" ", cell)).strip() for cell in cells]
            if any(expected in cell for cell in dates):
                quarter_index = next(j for j,cell in enumerate(dates) if expected in cell)
                meta["verified_annual_3m"] = quarter == 4
                break

    # KAP 716069 labels prior YTD as current 3m. Issuer PDF p. 5 and YTD agree.
    if file_path.name == "TTRAK_2018_Q3_716069.xls":
        if sha256(file_path) != "0d878451bd7b5e4eaaf0ba8442ea0e199eb342f4b21d98ead766c05db879c409":
            raise ValueError("Recheck 716069 column order against the original PDF")
        quarter_index = 1
        meta["date_columns"] = [0,1]
    chunks = html_text.split('<tr class="')
    last_role = ""
    last_typed_row_is_basic_eps = False

    def _emit_role_header(head_part: str) -> None:
        nonlocal last_role
        # Tablo rol kodunu kontrol et (general_role_210... = BS, 310... = IS, 510.../520... = CF, 610... = EQ)
        m_role = re.search(r"general_role_(\d{3})", head_part)
        if m_role:
            role_prefix = m_role.group(1)
            if role_prefix != last_role:
                last_role = role_prefix
                if role_prefix.startswith("21"):
                    rows.append(("Finansal Durum Tablosu", None, None))
                elif role_prefix.startswith("31") or role_prefix.startswith("32"):
                    rows.append(("Gelir Tablosu", None, None))
                elif role_prefix.startswith("51") or role_prefix.startswith("52"):
                    rows.append(("Nakit Akış Tablosu", None, None))
                elif role_prefix.startswith("61"):
                    rows.append(("Özkaynak Değişim Tablosu", None, None))

    for ch in chunks[1:]:
        head_part = ch[:140]
        if "typed-dimension-row" in head_part:
            last_typed_row_is_basic_eps = (
                "presentation-enabled" in head_part
                and bool(RE_BASIC_EPS_ROLE.search(head_part))
            )
            if "presentation-enabled" in head_part:
                _emit_role_header(head_part)
            continue

        if head_part.startswith("new-type-row"):
            if not last_typed_row_is_basic_eps:
                continue
            m_lbl = RE_TYPED_CAPTION.search(ch) or RE_LABEL_TR.search(ch)
            if not m_lbl:
                continue
            label = html.unescape(m_lbl.group(1)).strip()
            if not label:
                continue
            val_ytd, val_3m = _parse_html_ctx_cells(ch, quarter_index)
            rows.append((label, val_ytd, val_3m))
            continue

        last_typed_row_is_basic_eps = False
        if "presentation-disabled" in head_part:
            continue
        if "presentation-enabled" not in head_part:
            continue

        _emit_role_header(head_part)

        m_lbl = RE_LABEL_TR.search(ch)
        if not m_lbl:
            continue
        label = html.unescape(m_lbl.group(1)).strip()
        if not label:
            continue

        if "contexts" in meta:
            meta["contexts"]["rows"].append([last_role, label, _context_values(ch)])
        val_ytd, val_3m = _parse_html_ctx_cells(ch, quarter_index)
        rows.append((label, val_ytd, val_3m))

    return meta, rows


def parse_financial_rows(rows: list[tuple[str, float | None, float | None]], mult: float, audit: dict | None = None) -> dict[str, float | None]:
    """
    (etiket, cari_ytd, cari_3m) satır listesini Bilanço, Gelir Tablosu ve Nakit Akış
    bölümlerine ayırarak T01-T17 ve F01-F14 kalemlerini tam TL cinsinden döndürür.
    """
    out = FinancialValues({
        "net_monetary_gain_loss_ytd": None,
        "net_monetary_gain_loss_3m_raw": None,
        "cash_inflation_effect_ytd": None,
        "T01_hasilat_ytd": None,
        "T01_hasilat_3m_raw": None,
        "T02_satislarin_maliyeti_ytd": None,
        "T02_satislarin_maliyeti_3m_raw": None,
        "T03_brut_kar_ytd": None,
        "T03_brut_kar_3m_raw": None,
        "T04_esas_faaliyet_kari_ytd": None,
        "T04_esas_faaliyet_kari_3m_raw": None,
        "F16_pazarlama_giderleri_ytd": None,
        "F16_pazarlama_giderleri_3m_raw": None,
        "F16_genel_yonetim_giderleri_ytd": None,
        "F16_genel_yonetim_giderleri_3m_raw": None,
        "F16_ar_ge_giderleri_ytd": None,
        "F16_ar_ge_giderleri_3m_raw": None,
        "T05_finansman_gideri_ytd": None,
        "T05_finansman_gideri_3m_raw": None,
        "F07_finansman_geliri_ytd": None,
        "F07_finansman_geliri_3m_raw": None,
        "vergi_oncesi_kar_zarar_ytd": None,
        "vergi_oncesi_kar_zarar_3m_raw": None,
        "T06_vergi_gideri_geliri_ytd": None,
        "T06_vergi_gideri_geliri_3m_raw": None,
        "T07_donem_net_kari_ytd": None,
        "T07_donem_net_kari_3m_raw": None,
        "T07_ana_ortaklik_net_kari_ytd": None,
        "T07_ana_ortaklik_net_kari_3m_raw": None,
        "T08_nakit_ve_nakit_benzerleri": None,
        "F10_kisa_vadeli_ticari_alacaklar": None,
        "F10_uzun_vadeli_ticari_alacaklar": None,
        "T09_ticari_alacaklar": None,
        "T10_stoklar": None,
        "F15_maddi_duran_varliklar": None,
        "F15_maddi_olmayan_duran_varliklar": None,
        "donen_varliklar": None,
        "duran_varliklar": None,
        "T11_toplam_varliklar": None,
        "F13_kisa_vadeli_finansal_borclar": None,
        "F13_uzun_vadeli_finansal_borclar": None,
        "T12_finansal_borclar": None,
        "kisa_vadeli_ticari_borclar": None,
        "uzun_vadeli_ticari_borclar": None,
        "F12_ticari_borclar": None,
        "F18_kisa_vadeli_ertelenmis_gelir_ve_avanslar": None,
        "F18_uzun_vadeli_ertelenmis_gelir_ve_avanslar": None,
        "kisa_vadeli_yukumlulukler": None,
        "uzun_vadeli_yukumlulukler": None,
        "T13_toplam_yukumlulukler": None,
        "T14_toplam_ozkaynaklar": None,
        "T14_ana_ortakliga_ait_ozkaynaklar": None,
        "odenmis_sermaye": None,
        "kap_raporlanan_hbk_ytd": None,
        "T15_isletme_nakit_akisi_ytd": None,
        "T16_yatirim_nakit_akisi_ytd": None,
        "T17_finansman_nakit_akisi_ytd": None,
        "F15_amortisman_ve_itfa_ytd": None,
        "F15_capex_ytd": None,
    })

    def optional_round(value, digits):
        return round(value, digits) if value is not None else None

    def scale(v: float | None) -> float | None:
        return round(v * mult, 2) if v is not None else None

    statement = "BS"
    bs_section = "DONEN"
    cf_section = ""

    kisa_borc_parts: list[float] = []
    uzun_borc_parts: list[float] = []
    kisa_f18_parts: dict[str, float] = {}
    uzun_f18_parts: dict[str, float] = {}
    f18_labels = (
        "ertelenmis gelirler",
        "ertelenmis gelirler (musteri sozlesmelerinden dogan yukumluluklerin disinda kalanlar)",
        "musteri sozlesmelerinden dogan yukumlulukler",
        "alinan avanslar",
        "alinan siparis avanslari",
    )
    alt_cash_parts: list[float] = []
    alt_rev_ytd: float | None = None
    alt_rev_3m: float | None = None
    alt_rev_3m_complete: bool = True
    alt_cogs_ytd: float | None = None
    alt_cogs_3m: float | None = None
    alt_cogs_3m_complete: bool = True
    hizmet_rev_ytd: float | None = None
    hizmet_rev_3m: float | None = None
    hizmet_rev_label: str = ""
    donem_vergi_ytd: float | None = None
    donem_vergi_3m: float | None = None
    ertelenmis_vergi_ytd: float | None = None
    ertelenmis_vergi_3m: float | None = None
    net_kar_from_continuing: bool = False

    cf_priorities: dict[str, int] = {}
    cf_matched_labels: dict[str, str] = {}
    alternative_revenue_parts = []
    alternative_cost_parts = []
    flags = set()
    financial_gross = None
    active_blank_parent: str | None = None
    f10_kisa_children: list[tuple[str, float]] = []
    f10_uzun_children: list[tuple[str, float]] = []
    tb_kisa_children: list[tuple[str, float]] = []
    tb_uzun_children: list[tuple[str, float]] = []
    f13_kisa_children: list[tuple[str, float]] = []
    f13_uzun_children: list[tuple[str, float]] = []
    capex_combined: tuple[str, float] | None = None
    capex_parts: list[tuple[str, float]] = []
    amort_combined: tuple[str, float] | None = None
    amort_parts: list[tuple[str, float]] = []
    amort_seen: set[tuple[str, float]] = set()

    for label, v_ytd, v_3m in rows:
        out.reading(label, v_ytd, v_3m)
        ln = normalize_tr(label)
        if not ln:
            continue

        # Tablo geçişlerini tespit et (geri dönüşlere de izin ver, örn. TTRAK_2014_Q2 kapak satırları)
        if ln in ("bilanco", "finansal durum tablosu", "finansal durum tablosu (bilanco)", "donen varliklar", "aktif kalemler"):
            statement = "BS"
            bs_section = "DONEN"
            active_blank_parent = None
            if ln == "donen varliklar" and v_ytd is not None:
                out["donen_varliklar"] = scale(v_ytd)
            continue
        elif ln == "nazim hesaplar":
            statement = "OFF_BS"
            active_blank_parent = None
            continue
        elif ln in (
            "diger kapsamli gelir tablosu",
            "diger kapsamli gelir",
            "diger kapsamli gelir unsurlari",
            "diger kapsamli giderler",
        ) or (ln == "kapsamli gelir tablosu" and out["T07_donem_net_kari_ytd"] is not None):
            statement = "OCI"
            active_blank_parent = None
            continue
        elif ln in (
            "gelir tablosu",
            "kapsamli gelir tablosu",
            "kar veya zarar ve diger kapsamli gelir tablosu",
            "kar veya zarar tablosu",
            "kar veya zarar kismi",
            "surdurulen faaliyetler",
        ):
            statement = "IS"
            active_blank_parent = None
            continue
        elif (
            ln in ("nakit akim tablosu", "nakit akis tablosu", "nakit akis tablosu dolayli yontem", "nakit akis tablosu dogrudan yontem")
            or "isletme faaliyetlerine iliskin nakit akimlari" in ln
            or "a. isletme faaliyetlerinden nakit akislari" in ln
            or "a - esas faaliyetlere iliskin nakit akislari" in ln
            or "faaliyetlerden kaynaklanan nakit akimlari" in ln
        ):
            statement = "CF"
            active_blank_parent = None
            heading_total = cash_flow_total(ln)
            if v_ytd is not None and heading_total is not None:
                field, priority = heading_total
                out[field] = scale(v_ytd)
                cf_priorities[field] = priority
                cf_matched_labels[field] = ln
            cf_section = "OP"
            continue
        elif "ozsermaye degisim tablosu" in ln or "ozkaynak degisim tablosu" in ln or "ozkaynaklar degisim tablosu" in ln or "finansal tablo dipnot" in ln:
            statement = "EQ"
            active_blank_parent = None
            continue

        # ---------------- 1. BİLANÇO (BS) ----------------
        if statement == "BS":
            if ln == "donen varliklar":
                bs_section = "DONEN"
                active_blank_parent = None
                if v_ytd is not None:
                    out["donen_varliklar"] = scale(v_ytd)
                continue
            elif ln == "toplam donen varliklar":
                if v_ytd is not None:
                    out["donen_varliklar"] = scale(v_ytd)
                bs_section = "DURAN"
                active_blank_parent = None
                continue
            elif ln == "duran varliklar":
                bs_section = "DURAN"
                active_blank_parent = None
                if v_ytd is not None:
                    out["duran_varliklar"] = scale(v_ytd)
                continue
            elif ln == "toplam duran varliklar":
                if v_ytd is not None:
                    out["duran_varliklar"] = scale(v_ytd)
                active_blank_parent = None
                continue
            elif ln in ("toplam varliklar", "toplam aktifler", "aktif toplami"):
                if v_ytd is not None:
                    out["T11_toplam_varliklar"] = scale(v_ytd)
                bs_section = "KISA_YUK"
                active_blank_parent = None
                continue
            elif ln in ("kisa vadeli yukumlulukler", "pasif kalemler"):
                bs_section = "KISA_YUK"
                active_blank_parent = None
                if ln == "kisa vadeli yukumlulukler" and v_ytd is not None:
                    out["kisa_vadeli_yukumlulukler"] = scale(v_ytd)
                continue
            elif ln == "toplam kisa vadeli yukumlulukler":
                if v_ytd is not None:
                    out["kisa_vadeli_yukumlulukler"] = scale(v_ytd)
                bs_section = "UZUN_YUK"
                active_blank_parent = None
                continue
            elif ln == "uzun vadeli yukumlulukler":
                bs_section = "UZUN_YUK"
                active_blank_parent = None
                if v_ytd is not None:
                    out["uzun_vadeli_yukumlulukler"] = scale(v_ytd)
                continue
            elif ln == "toplam uzun vadeli yukumlulukler":
                if v_ytd is not None:
                    out["uzun_vadeli_yukumlulukler"] = scale(v_ytd)
                active_blank_parent = None
                continue
            elif ln == "toplam yukumlulukler":
                if v_ytd is not None:
                    out["T13_toplam_yukumlulukler"] = scale(v_ytd)
                bs_section = "OZKAYNAK"
                active_blank_parent = None
                continue
            elif ln in ("o z k a y n a k l a r", "ozkaynaklar", "toplam ozkaynaklar"):
                bs_section = "OZKAYNAK"
                active_blank_parent = None
                if v_ytd is not None:
                    out["T14_toplam_ozkaynaklar"] = scale(v_ytd)
                continue
            elif ln == "ana ortakliga ait ozkaynaklar":
                active_blank_parent = None
                if v_ytd is not None:
                    out["T14_ana_ortakliga_ait_ozkaynaklar"] = scale(v_ytd)
                continue
            elif ln in ("odenmis sermaye", "sermaye", "cikarilmis sermaye") and (out["odenmis_sermaye"] is None or out["odenmis_sermaye"] == 0):
                active_blank_parent = None
                if v_ytd is not None and v_ytd != 0:
                    out["odenmis_sermaye"] = scale(v_ytd)
                continue

            if bs_section in ("DONEN", "DURAN"):
                if ln in ("maddi duran varliklar", "maddi duran varliklar (net)") and out["F15_maddi_duran_varliklar"] is None:
                    out["F15_maddi_duran_varliklar"] = scale(v_ytd)
                    active_blank_parent = None
                elif ln in ("maddi olmayan duran varliklar", "maddi olmayan duran varliklar (net)") and out["F15_maddi_olmayan_duran_varliklar"] is None:
                    out["F15_maddi_olmayan_duran_varliklar"] = scale(v_ytd)
                    active_blank_parent = None

            if bs_section == "DONEN":
                if ln in ("nakit ve benzerleri", "nakit ve nakit benzerleri") and out["T08_nakit_ve_nakit_benzerleri"] is None:
                    out["T08_nakit_ve_nakit_benzerleri"] = scale(v_ytd)
                    active_blank_parent = None
                elif ln in ("nakit degerler", "bankalar") and v_ytd is not None:
                    alt_cash_parts.append(scale(v_ytd))
                    active_blank_parent = None
                elif ln == "ticari alacaklar" and out["F10_kisa_vadeli_ticari_alacaklar"] is None:
                    if v_ytd is not None:
                        out["F10_kisa_vadeli_ticari_alacaklar"] = scale(v_ytd)
                        active_blank_parent = None
                    else:
                        out["F10_kisa_vadeli_ticari_alacaklar"] = None
                        active_blank_parent = "F10_kisa"
                elif (
                    out["F10_kisa_vadeli_ticari_alacaklar"] is None
                    and "ticari alacak" in ln
                    and not any(x in ln for x in ("karsilik", "deger dusuklugu", "supheli"))
                    and (
                        active_blank_parent == "F10_kisa"
                        or "iliskili" in ln
                        or "diger ticari alacak" in ln
                        or re.sub(r"^-\s*", "", ln) == "ticari alacaklar"
                    )
                ):
                    if v_ytd is not None:
                        f10_kisa_children.append((label, scale(v_ytd)))
                elif ln == "stoklar" and out["T10_stoklar"] is None:
                    out["T10_stoklar"] = scale(v_ytd)
                    active_blank_parent = None
                else:
                    active_blank_parent = None
            elif bs_section == "DURAN":
                if ln in ("ticari alacaklar", "uzun vadeli ticari alacaklar") and out["F10_uzun_vadeli_ticari_alacaklar"] is None:
                    if v_ytd is not None:
                        out["F10_uzun_vadeli_ticari_alacaklar"] = scale(v_ytd)
                        active_blank_parent = None
                    else:
                        out["F10_uzun_vadeli_ticari_alacaklar"] = None
                        active_blank_parent = "F10_uzun"
                elif (
                    out["F10_uzun_vadeli_ticari_alacaklar"] is None
                    and "ticari alacak" in ln
                    and not any(x in ln for x in ("karsilik", "deger dusuklugu", "supheli"))
                    and (
                        active_blank_parent == "F10_uzun"
                        or "iliskili" in ln
                        or "diger ticari alacak" in ln
                        or re.sub(r"^-\s*", "", ln) == "ticari alacaklar"
                    )
                ):
                    if v_ytd is not None:
                        f10_uzun_children.append((label, scale(v_ytd)))
                else:
                    active_blank_parent = None
            elif bs_section == "KISA_YUK":
                if active_blank_parent == "F13_kisa":
                    if label.lstrip().startswith("-") and any(
                        k in ln
                        for k in ("finansal borc", "banka kredi", "finansal kiralama", "borclanma", "tahvil", "bono", "ihrac edilmis")
                    ):
                        if v_ytd is not None:
                            f13_kisa_children.append((label, scale(v_ytd)))
                        continue
                    active_blank_parent = None
                if ln in ("finansal borclar", "kisa vadeli borclanmalar", "uzun vadeli borclanmalarin kisa vadeli kisimlari", "alinan krediler"):
                    if v_ytd is not None:
                        kisa_borc_parts.append(scale(v_ytd))
                    elif ln in ("finansal borclar", "kisa vadeli borclanmalar") and not kisa_borc_parts:
                        active_blank_parent = "F13_kisa"
                        if out["F13_kisa_vadeli_finansal_borclar"] is None:
                            out["F13_kisa_vadeli_finansal_borclar"] = None
                elif ln == "ticari borclar" and out["kisa_vadeli_ticari_borclar"] is None:
                    if v_ytd is not None:
                        out["kisa_vadeli_ticari_borclar"] = scale(v_ytd)
                        active_blank_parent = None
                    else:
                        out["kisa_vadeli_ticari_borclar"] = None
                        active_blank_parent = "tb_kisa"
                elif (
                    out["kisa_vadeli_ticari_borclar"] is None
                    and "ticari borc" in ln
                    and not any(x in ln for x in ("karsilik", "deger dusuklugu"))
                    and (
                        active_blank_parent == "tb_kisa"
                        or "iliskili" in ln
                        or "diger ticari borc" in ln
                        or re.sub(r"^-\s*", "", ln) == "ticari borclar"
                    )
                ):
                    if v_ytd is not None:
                        tb_kisa_children.append((label, scale(v_ytd)))
                elif ln in f18_labels:
                    active_blank_parent = None
                    if v_ytd is not None and ln not in kisa_f18_parts:
                        kisa_f18_parts[ln] = scale(v_ytd)
                        out["F18_kisa_vadeli_ertelenmis_gelir_ve_avanslar"] = round(sum(kisa_f18_parts.values()), 2)
                    elif v_ytd is None and not kisa_f18_parts:
                        out["F18_kisa_vadeli_ertelenmis_gelir_ve_avanslar"] = None
                else:
                    active_blank_parent = None
            elif bs_section == "UZUN_YUK":
                if active_blank_parent == "F13_uzun":
                    if label.lstrip().startswith("-") and any(
                        k in ln
                        for k in ("finansal borc", "banka kredi", "finansal kiralama", "borclanma", "tahvil", "bono", "ihrac edilmis")
                    ):
                        if v_ytd is not None:
                            f13_uzun_children.append((label, scale(v_ytd)))
                        continue
                    active_blank_parent = None
                if ln in ("finansal borclar", "uzun vadeli borclanmalar"):
                    if v_ytd is not None:
                        uzun_borc_parts.append(scale(v_ytd))
                    elif not uzun_borc_parts:
                        active_blank_parent = "F13_uzun"
                        if out["F13_uzun_vadeli_finansal_borclar"] is None:
                            out["F13_uzun_vadeli_finansal_borclar"] = None
                elif ln in ("ticari borclar", "uzun vadeli ticari borclar", "uzun vadeli diger ticari borclar") and out["uzun_vadeli_ticari_borclar"] is None:
                    if v_ytd is not None:
                        out["uzun_vadeli_ticari_borclar"] = scale(v_ytd)
                        active_blank_parent = None
                    else:
                        out["uzun_vadeli_ticari_borclar"] = None
                        active_blank_parent = "tb_uzun"
                elif (
                    out["uzun_vadeli_ticari_borclar"] is None
                    and "ticari borc" in ln
                    and not any(x in ln for x in ("karsilik", "deger dusuklugu"))
                    and (
                        active_blank_parent == "tb_uzun"
                        or "iliskili" in ln
                        or "diger ticari borc" in ln
                        or re.sub(r"^-\s*", "", ln) == "ticari borclar"
                    )
                ):
                    if v_ytd is not None:
                        tb_uzun_children.append((label, scale(v_ytd)))
                elif ln in f18_labels:
                    active_blank_parent = None
                    if v_ytd is not None and ln not in uzun_f18_parts:
                        uzun_f18_parts[ln] = scale(v_ytd)
                        out["F18_uzun_vadeli_ertelenmis_gelir_ve_avanslar"] = round(sum(uzun_f18_parts.values()), 2)
                    elif v_ytd is None and not uzun_f18_parts:
                        out["F18_uzun_vadeli_ertelenmis_gelir_ve_avanslar"] = None
                else:
                    active_blank_parent = None

        # ---------------- 2. GELİR TABLOSU (IS) ----------------
        elif statement == "IS":
            if re.match(r"^(net )?parasal (pozisyon )?(kazanc|kayip)", ln):
                out["net_monetary_gain_loss_ytd"] = scale(v_ytd)
                out["net_monetary_gain_loss_3m_raw"] = scale(v_3m)
                continue
            if ln in ("satis gelirleri", "hasilat") and (out["T01_hasilat_ytd"] is None or out["T01_hasilat_ytd"] == 0):
                if v_ytd is not None:
                    out["T01_hasilat_ytd"] = scale(v_ytd)
                    out["T01_hasilat_3m_raw"] = scale(v_3m)
            elif ln in ("hizmet gelirleri", "hizmet gelirleri (net)"):
                if v_ytd is not None and v_ytd != 0 and hizmet_rev_ytd is None:
                    hizmet_rev_ytd = scale(v_ytd)
                    hizmet_rev_3m = scale(v_3m)
                    hizmet_rev_label = label
            elif (
                ln in ("finans sektoru faaliyetleri hasilati", "faiz, ucret, prim, komisyon ve diger gelirler", "esas faaliyet gelirleri")
                or ln.startswith("- denizcilik sektoru gelirleri")
                or ln.startswith("- denizcilik sektoru hasilati")
                or ln.startswith("- grup-ici hizmet faaliyetlerinden gelirler")
            ):
                if v_ytd is not None and v_ytd != 0:
                    alt_rev_ytd = (alt_rev_ytd or 0.0) + scale(v_ytd)
                    alternative_revenue_parts.append({"label": label, "value": scale(v_ytd)})
                    if "finans sektoru" in ln:
                        flags.add("mixed_activity_income_statement")
                    if v_3m is not None:
                        alt_rev_3m = (alt_rev_3m or 0.0) + scale(v_3m)
                    else:
                        alt_rev_3m_complete = False
            elif ln in ("satislarin maliyeti (-)", "satislarin maliyeti") and (out["T02_satislarin_maliyeti_ytd"] is None or out["T02_satislarin_maliyeti_ytd"] == 0):
                if v_ytd is not None:
                    out["T02_satislarin_maliyeti_ytd"] = scale(v_ytd)
                    out["T02_satislarin_maliyeti_3m_raw"] = scale(v_3m)
            elif (
                ln in ("finans sektoru faaliyetleri maliyeti (-)", "faiz, ucret, prim, komisyon ve diger giderler (-)", "esas faaliyet giderleri (-)")
                or ln.startswith("- denizcilik sektoru giderleri")
                or ln.startswith("- grup-ici hizmet faaliyetlerinden giderler")
            ):
                if v_ytd is not None and v_ytd != 0:
                    alt_cogs_ytd = (alt_cogs_ytd or 0.0) + scale(v_ytd)
                    alternative_cost_parts.append({"label": label, "value": scale(v_ytd)})
                    if v_3m is not None:
                        alt_cogs_3m = (alt_cogs_3m or 0.0) + scale(v_3m)
                    else:
                        alt_cogs_3m_complete = False
            elif ln in ("finans sektoru faaliyetlerinden brut kar (zarar)", "finans sektoru faaliyetlerinden brut kar/zarar"):
                financial_gross = scale(v_ytd)
                if v_ytd not in (None, 0):
                    flags.add("mixed_activity_income_statement")
            elif ln in ("brut kar/zarar", "brut kar (zarar)", "ticari faaliyetlerden brut kar (zarar)", "ticari faaliyetlerden brut kar/zarar"):
                # Some templates report zero in the aggregate while reporting a
                # nonzero commercial subtotal and explicitly zero financial gross.
                # Preserve the complete subtotal reconciliation and flag the
                # contradictory aggregate, rather than replacing it with zero.
                if ln in ("brut kar/zarar", "brut kar (zarar)") and v_ytd == 0 and financial_gross == 0 and out["T03_brut_kar_ytd"] not in (None, 0):
                    flags.add("gross_total_conflicts_with_complete_subtotals")
                    out.fields["T03_brut_kar_ytd"]["status"] = "reconciled_from_gross_subtotals"
                    continue
                if ln in ("brut kar/zarar", "brut kar (zarar)") or out["T03_brut_kar_ytd"] is None or (out["T03_brut_kar_ytd"] == 0 and v_ytd):
                    if v_ytd is not None:
                        out["T03_brut_kar_ytd"] = scale(v_ytd)
                        out["T03_brut_kar_3m_raw"] = scale(v_3m)
            elif ln in (
                "pazarlama giderleri",
                "pazarlama, satis ve dagitim giderleri (-)",
                "pazarlama giderleri (-)",
                "pazarlama, satis ve dagitim giderleri",
            ) and out["F16_pazarlama_giderleri_ytd"] is None:
                out["F16_pazarlama_giderleri_ytd"] = scale(v_ytd)
                out["F16_pazarlama_giderleri_3m_raw"] = scale(v_3m)
            elif ln in ("genel yonetim giderleri (-)", "genel yonetim giderleri") and out["F16_genel_yonetim_giderleri_ytd"] is None:
                out["F16_genel_yonetim_giderleri_ytd"] = scale(v_ytd)
                out["F16_genel_yonetim_giderleri_3m_raw"] = scale(v_3m)
            elif ln in ("arastirma ve gelistirme giderleri (-)", "arastirma ve gelistirme giderleri") and out["F16_ar_ge_giderleri_ytd"] is None:
                out["F16_ar_ge_giderleri_ytd"] = scale(v_ytd)
                out["F16_ar_ge_giderleri_3m_raw"] = scale(v_3m)
            elif ln in ("faaliyet kari/zarari", "esas faaliyet kari/zarari", "esas faaliyet kari (zarari)", "net faaliyet k/z", "esas faaliyet kari veya zarari") and out["T04_esas_faaliyet_kari_ytd"] is None:
                if v_ytd is not None:
                    out["T04_esas_faaliyet_kari_ytd"] = scale(v_ytd)
                    out["T04_esas_faaliyet_kari_3m_raw"] = scale(v_3m)
            elif ln in (
                "finansal gelirler",
                "finansman gelirleri",
                "finansman gelirleri (+)",
                "finansman gelirleri (-)",
                "-finansman gelirleri",
                "- finansman gelirleri",
                "finansman geliri",
                "esas faaliyet disi finansal gelirler",
            ) and out["F07_finansman_geliri_ytd"] is None:
                if v_ytd is not None:
                    out["F07_finansman_geliri_ytd"] = scale(v_ytd)
                    out["F07_finansman_geliri_3m_raw"] = scale(v_3m)
            elif ln in (
                "finansal giderler (-)",
                "finansal giderler(-)",
                "finansman giderleri (-)",
                "finansman giderleri(-)",
                "finansman giderleri",
                "esas faaliyet disi finansal giderler (-)",
            ) and out["T05_finansman_gideri_ytd"] is None:
                if v_ytd is not None:
                    out["T05_finansman_gideri_ytd"] = scale(v_ytd)
                    out["T05_finansman_gideri_3m_raw"] = scale(v_3m)
            elif ln in (
                "surdurulen faaliyetler vergi oncesi kari/zarari",
                "surdurulen faaliyetler vergi oncesi kari (zarari)",
                "surdurulen faaliyetler vergi oncesi k/z",
                "vergi oncesi kar/zarar",
                "vergi oncesi kar (zarar)",
            ) and out["vergi_oncesi_kar_zarar_ytd"] is None:
                out["vergi_oncesi_kar_zarar_ytd"] = scale(v_ytd)
                out["vergi_oncesi_kar_zarar_3m_raw"] = scale(v_3m)
            elif ln in (
                "surdurulen faaliyetler vergi (gideri) geliri",
                "surdurulen faaliyetler vergi gelir/gideri",
                "surdurulen faaliyetler vergi gideri/geliri",
                "surdurulen faaliyetler vergi gideri (-)/geliri",
                "surdurulen faaliyetler vergi karsiligi (+-)",
                "vergi karsiligi (-)",
                "vergi gideri/geliri",
                "vergi (gideri) geliri",
            ) and out["T06_vergi_gideri_geliri_ytd"] is None:
                out["T06_vergi_gideri_geliri_ytd"] = scale(v_ytd)
                out["T06_vergi_gideri_geliri_3m_raw"] = scale(v_3m)
            elif ln in (
                "donem vergi (gideri) geliri",
                "- donem vergi gideri (-)/geliri",
                "- donem vergi gelir/gideri",
                "donem vergi gideri (-)/geliri",
                "donem vergi gelir/gideri",
                "cari vergi karsiligi",
                "- donem vergi (gideri) geliri",
            ) and donem_vergi_ytd is None:
                if v_ytd is not None:
                    donem_vergi_ytd = scale(v_ytd)
                    donem_vergi_3m = scale(v_3m)
            elif ln in (
                "ertelenmis vergi (gideri) geliri",
                "- ertelenmis vergi gideri (-)/geliri",
                "- ertelenmis vergi gelir/gideri",
                "ertelenmis vergi gideri (-)/geliri",
                "ertelenmis vergi gelir/gideri",
                "ertelenmis vergi gelir etkisi (-)",
                "ertelenmis vergi gider etkisi (+)",
                "- ertelenmis vergi (gideri) geliri",
            ) and ertelenmis_vergi_ytd is None:
                if v_ytd is not None:
                    ertelenmis_vergi_ytd = scale(v_ytd)
                    ertelenmis_vergi_3m = scale(v_3m)
            elif ln in (
                "donem kari/zarari",
                "donem kari (zarari)",
                "surdurulen faaliyetler donem kari/zarari",
                "surdurulen faaliyetler donem kari (zarari)",
                "net donem kari/zarari",
                "net donem kari (zarari)",
                "donem net kari veya zarari",
            ):
                is_continuing_only = ln.startswith("surdurulen faaliyetler")
                if out["T07_donem_net_kari_ytd"] is None or (net_kar_from_continuing and not is_continuing_only):
                    if v_ytd is not None:
                        out["T07_donem_net_kari_ytd"] = scale(v_ytd)
                        out["T07_donem_net_kari_3m_raw"] = scale(v_3m)
                        net_kar_from_continuing = is_continuing_only
            elif ln in ("ana ortaklik paylari", "- ana ortaklik paylari") and out["T07_ana_ortaklik_net_kari_ytd"] is None:
                if v_ytd is not None:
                    out["T07_ana_ortaklik_net_kari_ytd"] = scale(v_ytd)
                    out["T07_ana_ortaklik_net_kari_3m_raw"] = scale(v_3m)
            elif (
                ("pay basina" in ln or "hisse basina" in ln)
                and any(k in ln for k in ("kazanc", "kar", "zarar", "kayip"))
                and not any(x in ln for x in ("sulandirilmis", "durdurulan", "pay bazli"))
                and ("seyreltilmis" not in ln or "adi ve seyreltilmis" in ln)
            ) and out["kap_raporlanan_hbk_ytd"] is None:
                if v_ytd is not None:
                    out["kap_raporlanan_hbk_ytd"] = float(v_ytd)

        # ---------------- 3. NAKİT AKIŞ TABLOSU (CF) ----------------
        elif statement == "CF":
            if "nakit" in ln and "enflasyon etkisi" in ln:
                out["cash_inflation_effect_ytd"] = scale(v_ytd)
                continue
            total = cash_flow_total(ln)
            if total is not None:
                field, priority = total
                prev_prio = cf_priorities.get(field, 0)
                if v_ytd is not None and (priority > prev_prio or (priority == prev_prio and ln != cf_matched_labels.get(field))):
                    out[field] = scale(v_ytd)
                    cf_priorities[field] = priority
                    cf_matched_labels[field] = ln
                continue
            if (
                any(k in ln for k in ("amortisman", "amortisan", "itfa", "tukenme"))
                and not any(
                    x in ln
                    for x in (
                        "imtiyaz kira",
                        "kira gideri",
                        "pesin oden",
                        "kredi",
                        "tahvil",
                        "bono",
                        "borclanma",
                        "finansman",
                        "iskonto",
                        "prim",
                        "durdurulan",
                        "ertelenmis",
                        "satis",
                        "elden cikar",
                        "deger dusuklugu",
                        "stok",
                        "alacak",
                        "karsilik",
                        "vergi",
                        "kur farki",
                    )
                )
            ):
                if v_ytd is None:
                    if amort_combined is None and not amort_parts and out["F15_amortisman_ve_itfa_ytd"] is None:
                        out["F15_amortisman_ve_itfa_ytd"] = None
                else:
                    scaled_val = scale(v_ytd)
                    is_combined = ("amortisman" in ln or "amortisan" in ln) and ("itfa" in ln or "tukenme" in ln)
                    if is_combined:
                        if amort_combined is None:
                            amort_combined = (label, scaled_val)
                    elif (ln, scaled_val) not in amort_seen:
                        amort_seen.add((ln, scaled_val))
                        amort_parts.append((label, scaled_val))
            elif (
                ("maddi" in ln or "sabit kiymet" in ln)
                and any(k in ln for k in ("alim", "satin al", "edinim", "yatirim harcama"))
                and not any(
                    x in ln
                    for x in (
                        "satis",
                        "satim",
                        "elden cikar",
                        "amortisman",
                        "itfa",
                        "deger dusuklugu",
                        "avans",
                        "net",
                        "tahsil",
                        "satilan",
                    )
                )
            ):
                if v_ytd is None:
                    if capex_combined is None and not capex_parts and out["F15_capex_ytd"] is None:
                        out["F15_capex_ytd"] = None
                else:
                    scaled_val = scale(v_ytd)
                    ln_no_int = re.sub(r"m(?:addi|adii|\.)\s*olmayan", "", ln)
                    is_combined = (
                        "maddi" in ln_no_int
                        and any(x in ln for x in ("maddi olmayan", "m.olmayan", "m. olmayan", "madii olmayan"))
                    ) or "sabit kiymet" in ln
                    if is_combined:
                        if capex_combined is None or (capex_combined[1] == 0 and scaled_val != 0):
                            capex_combined = (label, scaled_val)
                    else:
                        capex_parts.append((label, scaled_val))
    out.deriving()

    def _assign_from_parts(field: str, parts: list[tuple[str, float]]) -> None:
        if not parts:
            return
        total = round(sum(v for _, v in parts), 2)
        out[field] = total
        if len(parts) == 1:
            out.fields[field] = {
                "status": "reported",
                "source_label": parts[0][0],
                "value": total,
            }
        else:
            out.fields[field] = {
                "status": "derived_from_subrows",
                "subrow_labels": [lbl for lbl, _ in parts],
                "value": total,
            }

    if out["F10_kisa_vadeli_ticari_alacaklar"] is None:
        _assign_from_parts("F10_kisa_vadeli_ticari_alacaklar", f10_kisa_children)
    if out["F10_uzun_vadeli_ticari_alacaklar"] is None:
        _assign_from_parts("F10_uzun_vadeli_ticari_alacaklar", f10_uzun_children)
    if out["kisa_vadeli_ticari_borclar"] is None:
        _assign_from_parts("kisa_vadeli_ticari_borclar", tb_kisa_children)
    if out["uzun_vadeli_ticari_borclar"] is None:
        _assign_from_parts("uzun_vadeli_ticari_borclar", tb_uzun_children)

    if capex_combined is not None and (capex_combined[1] != 0 or not capex_parts):
        _assign_from_parts("F15_capex_ytd", [capex_combined])
    elif capex_parts:
        _assign_from_parts("F15_capex_ytd", capex_parts)

    if amort_combined is not None and (amort_combined[1] != 0 or not amort_parts):
        _assign_from_parts("F15_amortisman_ve_itfa_ytd", [amort_combined])
    elif amort_parts:
        _assign_from_parts("F15_amortisman_ve_itfa_ytd", amort_parts)

    # Vergi üst satırı boşsa (veya 0 olup alt kalemlerle çelişiyorsa) dönem + ertelenmiş vergi alt kalemlerinden türet
    tax_parts_ytd = [x for x in (donem_vergi_ytd, ertelenmis_vergi_ytd) if x is not None]
    if tax_parts_ytd and (
        out["T06_vergi_gideri_geliri_ytd"] is None
        or (out["T06_vergi_gideri_geliri_ytd"] == 0 and sum(tax_parts_ytd) != 0)
    ):
        out["T06_vergi_gideri_geliri_ytd"] = round(sum(tax_parts_ytd), 2)
        tax_parts_3m = [x for x in (donem_vergi_3m, ertelenmis_vergi_3m) if x is not None]
        if len(tax_parts_3m) == len(tax_parts_ytd):
            out["T06_vergi_gideri_geliri_3m_raw"] = round(sum(tax_parts_3m), 2)

    # Hasılat yedeği (GSDDE 2010-2016 gibi esas faaliyet / denizcilik geliri alt satırda yer alanlar için)
    if (out["T01_hasilat_ytd"] is None or out["T01_hasilat_ytd"] == 0) and alt_rev_ytd is not None:
        out["T01_hasilat_ytd"] = round(alt_rev_ytd, 2)
        out["T01_hasilat_3m_raw"] = round(alt_rev_3m, 2) if (alt_rev_3m is not None and alt_rev_3m_complete) else None
    if (out["T02_satislarin_maliyeti_ytd"] is None or out["T02_satislarin_maliyeti_ytd"] == 0) and alt_cogs_ytd is not None:
        out["T02_satislarin_maliyeti_ytd"] = round(alt_cogs_ytd, 2)
        out["T02_satislarin_maliyeti_3m_raw"] = round(alt_cogs_3m, 2) if (alt_cogs_3m is not None and alt_cogs_3m_complete) else None

    # TUPRS 2010-2012 gibi 'Satış Gelirleri' altında ayrı 'Hizmet Gelirleri' raporlayıp Brüt Kâr'a dahil edenler:
    if (
        hizmet_rev_ytd is not None
        and out["T01_hasilat_ytd"] is not None
        and out["T02_satislarin_maliyeti_ytd"] is not None
        and out["T03_brut_kar_ytd"] is not None
    ):
        current_gap = abs((out["T01_hasilat_ytd"] + out["T02_satislarin_maliyeti_ytd"]) - out["T03_brut_kar_ytd"])
        with_hizmet_gap = abs(
            (out["T01_hasilat_ytd"] + hizmet_rev_ytd + out["T02_satislarin_maliyeti_ytd"]) - out["T03_brut_kar_ytd"]
        )
        if current_gap > max(1.0, mult) and with_hizmet_gap <= max(1.0, mult):
            out["T01_hasilat_ytd"] = round(out["T01_hasilat_ytd"] + hizmet_rev_ytd, 2)
            alternative_revenue_parts.append({"label": hizmet_rev_label, "value": hizmet_rev_ytd})
            if out["T01_hasilat_3m_raw"] is not None and hizmet_rev_3m is not None:
                out["T01_hasilat_3m_raw"] = round(out["T01_hasilat_3m_raw"] + hizmet_rev_3m, 2)
            elif out["T01_hasilat_3m_raw"] is not None and hizmet_rev_3m is None:
                out["T01_hasilat_3m_raw"] = None

    # RYSAS 2011Q1 gibi 'Satışların Maliyeti (-)' satırı pozitif girildiği halde Hasılat - Maliyet == Brüt Kâr olanlar:
    if (
        out["T01_hasilat_ytd"] is not None
        and out["T02_satislarin_maliyeti_ytd"] is not None
        and out["T02_satislarin_maliyeti_ytd"] > 0
        and out["T03_brut_kar_ytd"] is not None
    ):
        if abs((out["T01_hasilat_ytd"] - out["T02_satislarin_maliyeti_ytd"]) - out["T03_brut_kar_ytd"]) <= max(1.0, mult):
            out["T02_satislarin_maliyeti_ytd"] = -out["T02_satislarin_maliyeti_ytd"]
            if out["T02_satislarin_maliyeti_3m_raw"] is not None and out["T02_satislarin_maliyeti_3m_raw"] > 0:
                out["T02_satislarin_maliyeti_3m_raw"] = -out["T02_satislarin_maliyeti_3m_raw"]
            flags.add("cogs_sign_normalized_from_gross_profit")

    # Bilanço türetilmiş toplam kontrolü:
    if out["T08_nakit_ve_nakit_benzerleri"] is None and alt_cash_parts:
        out["T08_nakit_ve_nakit_benzerleri"] = round(sum(alt_cash_parts), 2)
    if out["F10_kisa_vadeli_ticari_alacaklar"] is not None or out["F10_uzun_vadeli_ticari_alacaklar"] is not None:
        out["T09_ticari_alacaklar"] = optional_round(
            finite_sum([out["F10_kisa_vadeli_ticari_alacaklar"], out["F10_uzun_vadeli_ticari_alacaklar"]]), 2
        )
    if kisa_borc_parts:
        out["F13_kisa_vadeli_finansal_borclar"] = round(sum(kisa_borc_parts), 2)
    elif f13_kisa_children:
        _assign_from_parts("F13_kisa_vadeli_finansal_borclar", f13_kisa_children)
    if uzun_borc_parts:
        out["F13_uzun_vadeli_finansal_borclar"] = round(sum(uzun_borc_parts), 2)
    elif f13_uzun_children:
        _assign_from_parts("F13_uzun_vadeli_finansal_borclar", f13_uzun_children)
    if out["F13_kisa_vadeli_finansal_borclar"] is not None or out["F13_uzun_vadeli_finansal_borclar"] is not None:
        out["T12_finansal_borclar"] = optional_round(
            finite_sum([out["F13_kisa_vadeli_finansal_borclar"], out["F13_uzun_vadeli_finansal_borclar"]]), 2
        )
    if out["kisa_vadeli_ticari_borclar"] is not None or out["uzun_vadeli_ticari_borclar"] is not None:
        out["F12_ticari_borclar"] = optional_round(
            finite_sum([out["kisa_vadeli_ticari_borclar"], out["uzun_vadeli_ticari_borclar"]]), 2
        )
    if out["T11_toplam_varliklar"] is None:
        if out["donen_varliklar"] is not None and out["duran_varliklar"] is not None:
            out["T11_toplam_varliklar"] = round(out["donen_varliklar"] + out["duran_varliklar"], 2)
    if out["T13_toplam_yukumlulukler"] is None:
        if out["kisa_vadeli_yukumlulukler"] is not None and out["uzun_vadeli_yukumlulukler"] is not None:
            out["T13_toplam_yukumlulukler"] = round(
                (out["kisa_vadeli_yukumlulukler"] or 0.0) + (out["uzun_vadeli_yukumlulukler"] or 0.0), 2
            )
        elif out["T11_toplam_varliklar"] is not None and out["T14_toplam_ozkaynaklar"] is not None:
            out["T13_toplam_yukumlulukler"] = round(out["T11_toplam_varliklar"] - out["T14_toplam_ozkaynaklar"], 2)
    if out["T03_brut_kar_ytd"] is None and out["T01_hasilat_ytd"] is not None and out["T02_satislarin_maliyeti_ytd"] is not None:
        out["T03_brut_kar_ytd"] = round(out["T01_hasilat_ytd"] + out["T02_satislarin_maliyeti_ytd"], 2)
        if out["T01_hasilat_3m_raw"] is not None and out["T02_satislarin_maliyeti_3m_raw"] is not None:
            out["T03_brut_kar_3m_raw"] = round(out["T01_hasilat_3m_raw"] + out["T02_satislarin_maliyeti_3m_raw"], 2)

    if audit is not None:
        audit.update(out.diagnostics(rows))
        audit["flags"] = sorted(flags)
        audit["alternative_revenue_parts"] = alternative_revenue_parts
        audit["alternative_cost_parts"] = alternative_cost_parts
        audit["financial_gross_subtotal"] = financial_gross
    return dict(out)


def _catalog_summary_rank(summary: str) -> int:
    """Rank KAP financial disclosure summaries so primary statements beat Dipnot PDF covers."""
    norm = normalize_tr(summary)
    if not norm or norm == "finansal rapor":
        return 0
    if "bilanco" in norm or "finansal durum" in norm:
        return 1
    if "gelir tablosu" in norm or "kar veya zarar" in norm:
        return 2
    if "nakit akim" in norm or "nakit akis" in norm:
        return 3
    if "ozsermaye" in norm or "ozkaynak" in norm:
        return 4
    if "nazim" in norm:
        return 5
    if "dipnot" in norm:
        return 6
    return 7


def load_catalog_dates() -> tuple[dict[tuple[str, int, int], tuple[str, str]], dict[str, str]]:
    """
    data/kap_fr_catalog_2010_2020.json dosyasından:
    1) (ticker, year, quarter) -> (first_published_at, disclosure_index)
    2) disclosure_index -> first_published_at
    sözlüklerini oluşturur. 2010-2016Q1 arası aynı gün/saniyede parçalı yayımlanan
    bildirimlerde Dipnot PDF kapağı yerine birincil tabloyu (Bilanço/Finansal Rapor) seçer.
    """
    cat_path = ROOT_DIR / "data" / "kap_fr_catalog_2010_2020.json"
    if not cat_path.is_file():
        return {}, {}
    data = json.loads(cat_path.read_text(encoding="utf-8"))
    disclosures = data.get("disclosures", [])
    for snapshot in sorted((cat_path.parent / "kap_catalog_versions").glob("*.json")):
        disclosures.extend(json.loads(snapshot.read_text())["disclosures"])
    donem_map = {
        "3 Aylık": 1,
        "03 Aylık": 1,
        "1. Çeyrek": 1,
        "6 Aylık": 2,
        "06 Aylık": 2,
        "2. Çeyrek": 2,
        "9 Aylık": 3,
        "09 Aylık": 3,
        "3. Çeyrek": 3,
        "Yıllık": 4,
        "12 Aylık": 4,
        "4. Çeyrek": 4,
    }
    alias_map = {"KRDMA": "KRDMD", "KRDMB": "KRDMD", "KRDMD": "KRDMD"}
    result: dict[tuple[str, int, int], tuple[str, str]] = {}
    earliest_pub: dict[tuple[str, int, int], str] = {}
    best_stmt: dict[tuple[str, int, int], tuple[str, int, str, str]] = {}
    by_disc_idx: dict[str, str] = {}

    for d in disclosures:
        basic = d.get("disclosureBasic", d)
        subj = (basic.get("subject") or "").strip()
        if "Faaliyet Raporu" in subj or "Sorumluluk Beyan" in subj:
            continue
        pub_raw = (basic.get("publishDate") or "").strip()
        pub_iso = pub_raw
        m_dt = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2}(?::\d{2})?)$", pub_raw)
        if m_dt:
            t_part = m_dt.group(4) if len(m_dt.group(4)) == 8 else f"{m_dt.group(4)}:00"
            pub_iso = f"{m_dt.group(3)}-{m_dt.group(2)}-{m_dt.group(1)} {t_part}"
        disc_idx = str(basic.get("disclosureIndex") or "")
        if disc_idx and pub_iso:
            by_disc_idx[disc_idx] = pub_iso

        codes = [c.strip() for c in re.split(r"[, \-]+", basic.get("stockCodes") or basic.get("stockCode") or "") if c.strip()]
        matched_t = None
        for c in codes:
            m = alias_map.get(c, c)
            if m in SELECTED_COMPANIES:
                matched_t = m
                break
        if not matched_t:
            continue
        yr = basic.get("year")
        q = basic.get("period")
        if not q:
            donem = (basic.get("ruleType") or basic.get("ruleTypeTerm") or basic.get("donem") or "").strip()
            q = donem_map.get(donem)
        if not yr or not q or int(q) not in (1, 2, 3, 4):
            continue
        key = (matched_t, int(yr), int(q))
        if pub_iso and (key not in earliest_pub or pub_iso < earliest_pub[key]):
            earliest_pub[key] = pub_iso
        stmt_rank = _catalog_summary_rank(basic.get("summary") or "")
        cand_stmt = (
            pub_iso[:10] if pub_iso else "9999-99-99",
            stmt_rank,
            pub_iso or "9999-99-99 99:99:99",
            disc_idx,
        )
        if key not in best_stmt or cand_stmt < best_stmt[key]:
            best_stmt[key] = cand_stmt

    for key, stmt in best_stmt.items():
        result[key] = (earliest_pub.get(key, ""), stmt[3])
    return result, by_disc_idx


def derive_quarterly_flows(df):
    """Derive single-quarter flows and retain the exact method for each value."""
    quarter_methods = {}
    needs_previous_date = pd.Series(False, index=df.index)
    # ---------------- YTD -> ÇEYREKLİK (3 AYLIK) AKIŞ DÖNÜŞÜMÜ ----------------
    is_flow_items = [
        ("T01_hasilat", "T01_hasilat_ytd", "T01_hasilat_3m_raw"),
        ("T02_satislarin_maliyeti", "T02_satislarin_maliyeti_ytd", "T02_satislarin_maliyeti_3m_raw"),
        ("T03_brut_kar", "T03_brut_kar_ytd", "T03_brut_kar_3m_raw"),
        ("T04_esas_faaliyet_kari", "T04_esas_faaliyet_kari_ytd", "T04_esas_faaliyet_kari_3m_raw"),
        ("F16_pazarlama_giderleri", "F16_pazarlama_giderleri_ytd", "F16_pazarlama_giderleri_3m_raw"),
        ("F16_genel_yonetim_giderleri", "F16_genel_yonetim_giderleri_ytd", "F16_genel_yonetim_giderleri_3m_raw"),
        ("F16_ar_ge_giderleri", "F16_ar_ge_giderleri_ytd", "F16_ar_ge_giderleri_3m_raw"),
        ("T05_finansman_gideri", "T05_finansman_gideri_ytd", "T05_finansman_gideri_3m_raw"),
        ("F07_finansman_geliri", "F07_finansman_geliri_ytd", "F07_finansman_geliri_3m_raw"),
        ("vergi_oncesi_kar_zarar", "vergi_oncesi_kar_zarar_ytd", "vergi_oncesi_kar_zarar_3m_raw"),
        ("T06_vergi_gideri_geliri", "T06_vergi_gideri_geliri_ytd", "T06_vergi_gideri_geliri_3m_raw"),
        ("T07_donem_net_kari", "T07_donem_net_kari_ytd", "T07_donem_net_kari_3m_raw"),
        ("T07_ana_ortaklik_net_kari", "T07_ana_ortaklik_net_kari_ytd", "T07_ana_ortaklik_net_kari_3m_raw"),
    ]

    is_flow_items.append(("net_monetary_gain_loss", "net_monetary_gain_loss_ytd", "net_monetary_gain_loss_3m_raw"))
    for base in ("T15_isletme_nakit_akisi","T16_yatirim_nakit_akisi","T17_finansman_nakit_akisi",
                 "F15_amortisman_ve_itfa","F15_capex","cash_inflation_effect"):
        is_flow_items.append((base, base+"_ytd", None))

    levels = price_levels()
    records = df.to_dict("index")
    by_key = {(r["ticker"],r["year"],r["quarter"]): i for i,r in records.items()}
    dates = pd.to_datetime(df["source_available_at"],errors="coerce") if "source_available_at" in df else None
    for i, row in records.items():
        ticker, year, q = key = row["ticker"], int(row["year"]), int(row["quarter"])
        prev = records.get(by_key.get((ticker,year,q-1)))
        if "accounting_regime" in row:
            mult, release = factor(row, prev, levels)
        else:
            mult, release = (1. if prev and year < 2023 else np.nan), None
        # Some issuers round the CPI multiplier to five decimals. Require both
        # independent direct quarter amounts to reconcile before accepting that precision.
        rounded_match = False
        if release is not None and prev and "unit_multiplier" in row:
            rounded = round(mult, 5)
            tolerance = 2*max(row["unit_multiplier"], prev["unit_multiplier"]*mult)
            rounded_match = True
            for prefix in ("T01_hasilat", "T07_donem_net_kari"):
                parts = [row.get(prefix+"_ytd"), prev.get(prefix+"_ytd"), row.get(prefix+"_3m_raw")]
                if not all(pd.notna(x) for x in parts) or abs(parts[0]-parts[1]*rounded-parts[2]) > tolerance:
                    rounded_match = False
                    break
        methods = quarter_methods[key] = {}
        for base, ytd, raw in is_flow_items:
            if ytd not in row:
                continue
            col = base + "_ceyrek"
            reported = row.get(raw)
            diff = row[ytd] - prev[ytd]*mult if prev and pd.notna(row[ytd]) and pd.notna(prev[ytd]) else np.nan
            if q == 1:
                value, method = row[ytd], "q1_ytd"
            elif pd.notna(reported) and (q != 4 or row.get("verified_annual_3m") is True):
                value, method = reported, "reported_3m"
            elif pd.isna(mult):
                value, method = np.nan, "incompatible_basis"
            else:
                value = diff
                method = "indexed_difference" if release is not None else "ytd_difference"
            required = method in ("indexed_difference","ytd_difference")
            methods[col] = {"method": method, "current_component": ytd, "previous_component_required": required,
                            "factor": mult if required else None}
            if method == "reported_3m" and prev and pd.isna(mult):
                methods[col].update(review=True, difference=None, reported=value, reason="incompatible_basis")
            if method == "reported_3m" and pd.notna(diff) and "unit_multiplier" in row:
                tolerance = 2*max(row["unit_multiplier"], prev["unit_multiplier"]*mult)
                if abs(value-diff) > tolerance:
                    if rounded_match and abs(row[ytd]-prev[ytd]*rounded-value) <= tolerance:
                        methods[col].update(reconciliation="rounded_factor_5dp", factor=rounded,
                                            unrounded_difference=diff, reported=value)
                    else:
                        methods[col].update(review=True, difference=diff, reported=value)
            df.at[i,col] = value
            if required and pd.notna(value):
                needs_previous_date.at[i] = True
        if dates is not None:
            dependencies = [dates.at[i], pd.Timestamp(row.get("basis_available_at",dates.at[i]))]
            if needs_previous_date.at[i]:
                dependencies.append(pd.Timestamp(prev.get("basis_available_at",prev["source_available_at"])))
                if release is not None:
                    dependencies.append(release)
            df.at[i,"available_at"] = max(dependencies).strftime("%Y-%m-%d %H:%M:%S") if all(pd.notna(d) for d in dependencies) else None
    df.drop(columns=[raw for _,_,raw in is_flow_items if raw in df], inplace=True)
    return df, quarter_methods


def select_source_files(paths, by_disc_idx):
    """Choose the earliest dated file, not the lexicographically largest revision."""
    file_map: dict[tuple[str, int, int], Path] = {}
    ranks = {}
    for fp in sorted(paths):
        m = re.match(r"^([A-Z0-9]+)_(\d{4})_Q([1-4])(?:_(\d+))?\.xls$", fp.name)
        if m:
            t, y, q, index = m.groups()
            if t in SELECTED_COMPANIES:
                key = (t, int(y), int(q))
                date = by_disc_idx.get(index, "")
                rank = (not bool(date), date, fp.name)
                if key not in ranks or rank < ranks[key]:
                    ranks[key] = rank
                    file_map[key] = fp
    return file_map


def build_dataset(*, return_quality=False, start_year=2010, end_year=2020, end_quarter=4):
    basis_evidence = json.loads(BASIS_PATH.read_text())
    cat_dates, by_disc_idx = load_catalog_dates()
    file_map = select_source_files(KAP_RAW_DIR.glob("*.xls"), by_disc_idx)

    records: list[dict[str, Any]] = []
    report_audits = {}
    missing_reports = []
    quarter_methods = {}
    for ticker, comp_info in SELECTED_COMPANIES.items():
        for yr in range(start_year, end_year+1):
            for q in [1, 2, 3, 4]:
                if yr == end_year and q > end_quarter:
                    continue
                fp = file_map.get((ticker, yr, q))
                if not fp or not fp.is_file():
                    missing_reports.append(f"{ticker}:{yr}Q{q}")
                    continue
                period_end = f"{yr}-{QUARTER_END_DATES[q]}"
                row_data: dict[str, Any] = {
                    "ticker": ticker,
                    "company_name": comp_info["title"],
                    "sector_group": comp_info["sector_group"],
                    "C01_kap_main_sector": comp_info["kap_main_sector"],
                    "C01_kap_sub_sector": comp_info["kap_sub_sector"],
                    "year": yr,
                    "quarter": q,
                    "observation_period": f"{yr}Q{q}",
                    "period_end_date": period_end,
                    "first_published_at": "",
                    "disclosure_index": "",
                    "consolidation": "",
                    "original_unit": "",
                    "currency": "TRY",
                    "source_file": "",
                    "source_sha256": "",
                    "unit_multiplier": None,
                    "report_available_at": "",
                    "source_available_at": "",
                    "earliest_known_publication_at": "",
                    "publication_status": "unknown",
                    "qa_flags": "",
                }

                if fp and fp.is_file():
                    head = fp.read_bytes()[:16]
                    if head.startswith(b"\xd0\xcf\x11\xe0"):
                        meta, rows = extract_rows_from_biff8(fp)
                    else:
                        meta, rows = extract_rows_from_html_xls(fp)

                    orig_unit, mult = detect_unit_multiplier(meta.get("original_unit", "TL"))
                    manual_unit_override = False
                    unit_correction_evidence_at = ""
                    # KAP ham Excel'inde Raporlama Birimi 'TL' yazılıp gerçekte Bin TL veya Milyon TL girilen (veya tersi) raporların düzeltmesi:
                    if (ticker, yr, q) in (("THYAO", 2015, 4), ("THYAO", 2016, 1)):
                        orig_unit, mult = "1.000.000 TL (Ham: TL)", 1_000_000.0
                        manual_unit_override = True
                    elif (ticker, yr, q) in (("TOASO", 2013, 1), ("TOASO", 2014, 3)):
                        orig_unit, mult = "1.000 TL (Ham: TL)", 1_000.0
                        manual_unit_override = True
                    elif (ticker, yr, q) == ("SARKY", 2017, 2):
                        orig_unit, mult = "TL (İlk bildirim 626777 birim düzeltmesi: 626866)", 1.0
                        manual_unit_override = True
                        unit_correction_evidence_at = by_disc_idx.get("626866", "2017-08-21 20:29:20")

                    report_audit = {}
                    fin = parse_financial_rows(rows, mult, report_audit)
                    if (ticker, yr, q) == ("THYAO", 2013, 4) and fin["F16_ar_ge_giderleri_ytd"] == 230_555_047.0:
                        fin["F16_ar_ge_giderleri_ytd"] = None
                        fin["F16_ar_ge_giderleri_3m_raw"] = None
                        report_audit["flags"].append("raw_source_row_shift_ar_ge")
                        report_audit["fields"]["F16_ar_ge_giderleri_ytd"] = {
                            "status": "source_value_unavailable",
                            "source_label": "Araştırma ve Geliştirme Giderleri (-)",
                            "raw_value": 230_555_047.0,
                            "value": None,
                            "note": "Raw KAP row-shift error: +230,555,047 is Esas Faaliyetlerden Diger Gelirler shifted up by 1 row.",
                        }
                    if ticker == "GSDDE" and yr in (2010, 2011):
                        report_audit["flags"].append("non_standard_financial_leasing_bs_schema")
                    if manual_unit_override:
                        report_audit["flags"].append("manual_unit_override")
                    if unit_correction_evidence_at:
                        report_audit["unit_correction_evidence"] = {
                            "disclosure_index": "626866",
                            "evidence_available_at": unit_correction_evidence_at,
                        }
                    if "contexts" in meta:
                        report_audit["raw_contexts"] = meta["contexts"]
                    report_audit["embedded_csv_rows_recovered"] = meta.get("embedded_csv_rows_recovered", 0)
                    row_data["source_file"] = str(fp.relative_to(ROOT_DIR))
                    row_data["source_sha256"] = sha256(fp)
                    row_data["unit_multiplier"] = mult
                    # KAREL 2012Q1 ham BIFF8 dosyasındaki bozuk kayan nokta hücrelerinin (115.28 trilyon -> 11,528,269 TL) düzeltmesi:
                    if (ticker, yr, q) == ("KAREL", 2012, 1):
                        corrections = {
                            "T15_isletme_nakit_akisi_ytd": (115282692945205.0, 11528269.0),
                            "T16_yatirim_nakit_akisi_ytd": (-477891329452055.0, -4778913.0),
                        }
                        for field, (expected_raw, verified_amount) in corrections.items():
                            if fin[field] not in (expected_raw, verified_amount):
                                raise ValueError(f"Unrecognized KAREL correction source: {field}={fin[field]}; revalidate the original report")
                            fin[field] = verified_amount
                        report_audit["correction_evidence"] = {
                            "source_file": "data/kap_raw_xls/KAREL_2013_Q1.xls",
                            "source_cells": {"CFO": "D181", "CFI": "D192"},
                            "evidence_available_at": "2013-05-03 14:07:20",
                            "note": "Later comparative confirms amounts; original first-release PDF is still required for PIT certification.",
                        }
                        report_audit["flags"].append("correction_uses_later_comparative")
                        for field in ("T15_isletme_nakit_akisi_ytd", "T16_yatirim_nakit_akisi_ytd"):
                            report_audit["fields"][field].update({"status": "corrected_from_comparative", "value": fin[field], "evidence_available_at": "2013-05-03 14:07:20"})

                    cat_pub, cat_idx = cat_dates.get((ticker, yr, q), ("", ""))
                    m_fn = re.match(r"^([A-Z0-9]+)_(\d{4})_Q([1-4])(?:_(\d+))?\.xls$", fp.name)
                    fn_idx = m_fn.group(4) if (m_fn and m_fn.group(4)) else ""
                    pub_by_idx = by_disc_idx.get(fn_idx, "") if fn_idx else ""

                    hdr_pub = meta.get("published_at_header", "")
                    selected_dates = [p for p in (pub_by_idx, meta.get("financial_report_published_at", "")) if p]
                    selected_pub = max(selected_dates) if selected_dates else ""
                    row_data.update(publication_metadata(selected_pub, cat_pub, hdr_pub))
                    row_data["source_available_at"] = max(
                        row_data["report_available_at"],
                        report_audit.get("correction_evidence", {}).get("evidence_available_at", ""),
                        report_audit.get("unit_correction_evidence", {}).get("evidence_available_at", ""),
                    )
                    if row_data["publication_status"] == "selected_version_later_than_earliest":
                        report_audit["flags"].append("selected_version_later_than_earliest")
                    row_data["qa_flags"] = "|".join(sorted(set(report_audit["flags"])))
                    row_data["disclosure_index"] = fn_idx or cat_idx
                    row_data["consolidation"] = meta.get("consolidation", "")
                    row_data["original_unit"] = orig_unit
                    row_data.update(fin)
                    report_audits[(ticker, yr, q)] = report_audit

                    row_data["verified_annual_3m"] = meta.get("verified_annual_3m", False)
                    if meta.get("date_columns"):
                        report_audit["date_columns"] = meta["date_columns"]
                        report_audit["flags"].append("date_columns_corrected")
                    if not re.search(r"\b(TL|TRY)\b|Türk Lirası", orig_unit, re.I):
                        row_data["currency"] = "unknown"
                    row_data.update(basis_for(row_data,basis_evidence))
                    if row_data["accounting_regime"] == "unknown" or row_data["currency"] != "TRY":
                        report_audit["flags"].append("unknown_basis")
                    if fn_idx and not pub_by_idx and hdr_pub:
                        row_data["publication_status"] = "header_only"
                        report_audit["flags"].append("first_version_unverified")
                    elif fn_idx and not pub_by_idx:
                        row_data["publication_status"] = "unknown_version_time"
                        row_data["source_available_at"] = ""
                        row_data["basis_available_at"] = ""
                        report_audit["flags"].append("unknown_version_time")
                    records.append(row_data)
    if not records:
        raise ValueError("No reports in requested interval")

    df = pd.DataFrame(records)
    df.sort_values(["ticker", "year", "quarter"], inplace=True)
    df.reset_index(drop=True, inplace=True)

    df, quarter_methods = derive_quarterly_flows(df)

    for i, row in df.iterrows():
        key = (row.ticker, row.year, row.quarter)
        flags = report_audits[key]["flags"]
        for code, field in (("T01","T01_hasilat_ceyrek"),("T07","T07_donem_net_kari_ceyrek")):
            if quarter_methods[key][field].get("review"):
                flags.append("quarter_review_"+code)
            if quarter_methods[key][field]["method"] == "incompatible_basis":
                flags.append("incompatible_basis_"+code)
            df.at[i,code+"_quarter_method"] = quarter_methods[key][field]["method"]
        df.at[i,"qa_flags"] = "|".join(sorted(set(flags)))
    df["F07_net_finansman_ytd"] = df["F07_finansman_geliri_ytd"] + df["T05_finansman_gideri_ytd"]
    df["F07_net_finansman_ceyrek"] = df["F07_finansman_geliri_ceyrek"] + df["T05_finansman_gideri_ceyrek"]

    # ---------------- HİSSE BAŞINA KÂR (HBK / EPS) ----------------
    # BIST'te 1 adet (lot) pay = 1 TL nominal ödenmiş sermayedir.
    paid_cap = df["odenmis_sermaye"].replace(0, np.nan)
    df["hisse_basina_kar_ytd"] = (df["T07_ana_ortaklik_net_kari_ytd"] / paid_cap).round(6)
    df["hisse_basina_kar_ceyrek"] = (df["T07_ana_ortaklik_net_kari_ceyrek"] / paid_cap).round(6)

    # ---------------- P0 FİNANSAL ORANLAR VE GECİKMELER (F01-F14) ----------------
    rev_q = df["T01_hasilat_ceyrek"].replace(0, np.nan)
    cogs_q_abs = df["T02_satislarin_maliyeti_ceyrek"].abs().replace(0, np.nan)
    assets = df["T11_toplam_varliklar"].replace(0, np.nan)

    df["F01_hasilat_qoq_buyume"] = df.groupby("ticker", group_keys=False)["T01_hasilat_ceyrek"].pct_change(1, fill_method=None)
    df["F01_hasilat_yoy_buyume"] = df.groupby("ticker", group_keys=False)["T01_hasilat_ceyrek"].pct_change(4, fill_method=None)
    for dist, suffix in [(1,"qoq"), (4,"yoy")]:
        lag = df.groupby("ticker")[["year","quarter","accounting_regime","consolidation","qa_flags"]].shift(dist)
        comparable = ((df.year*4+df.quarter-lag.year*4-lag.quarter == dist)
                      & df.accounting_regime.eq("nominal") & lag.accounting_regime.eq("nominal")
                      & df.consolidation.eq(lag.consolidation)
                      & ~df.qa_flags.str.contains("quarter_review_T01")
                      & ~lag.qa_flags.str.contains("quarter_review_T01",na=False))
        df.loc[~comparable,"F01_hasilat_"+suffix+"_buyume"] = np.nan
    df["F03_brut_kar_marji"] = df["T03_brut_kar_ceyrek"] / rev_q
    # Overall gross profit can include a finance business while Hasılat is the
    # commercial revenue line. Do not publish an ordinary gross margin for it.
    df.loc[df["qa_flags"].str.contains("mixed_activity_income_statement", na=False), "F03_brut_kar_marji"] = np.nan
    df["F04_esas_faaliyet_marji"] = df["T04_esas_faaliyet_kari_ceyrek"] / rev_q
    df["F05_net_kar_marji"] = df["T07_donem_net_kari_ceyrek"] / rev_q
    df["F06_cfo_aktif_orani"] = df["T15_isletme_nakit_akisi_ceyrek"] / assets
    df["F06_tahakkuk_aktif_orani"] = (df["T07_donem_net_kari_ceyrek"] - df["T15_isletme_nakit_akisi_ceyrek"]) / assets
    df["F09_nakit_aktif_orani"] = df["T08_nakit_ve_nakit_benzerleri"] / assets
    df["F10_alacak_satis_orani"] = df["T09_ticari_alacaklar"] / rev_q
    df["F11_stok_maliyet_orani"] = df["T10_stoklar"] / cogs_q_abs
    df["F12_ticari_borc_maliyet_orani"] = df["F12_ticari_borclar"] / cogs_q_abs
    df["F13_finansal_borc_aktif_orani"] = df["T12_finansal_borclar"] / assets
    df["F13_kisa_finansal_borc_aktif_orani"] = df["F13_kisa_vadeli_finansal_borclar"] / assets
    df["F13_net_borc"] = df["T12_finansal_borclar"] - df["T08_nakit_ve_nakit_benzerleri"]
    df["F14_ozkaynak_aktif_orani"] = df["T14_toplam_ozkaynaklar"] / assets
    positive_equity = df["T14_toplam_ozkaynaklar"].where(df["T14_toplam_ozkaynaklar"] > 0, np.nan)
    df["F14_borc_ozkaynak_orani"] = df["T13_toplam_yukumlulukler"] / positive_equity
    df["F15_maddi_duran_varlik_aktif_orani"] = df["F15_maddi_duran_varliklar"] / assets
    df["F15_capex_hasilat_orani"] = df["F15_capex_ceyrek"].abs() / rev_q
    df["F16_pazarlama_hasilat_orani"] = df["F16_pazarlama_giderleri_ceyrek"].abs() / rev_q
    df["F16_genel_yonetim_hasilat_orani"] = df["F16_genel_yonetim_giderleri_ceyrek"].abs() / rev_q
    df["F18_ertelenmis_gelir_kisa_aktif_orani"] = df["F18_kisa_vadeli_ertelenmis_gelir_ve_avanslar"] / assets

    # ---------------- DIŞSAL MAKRO VE KÜRESEL RİSK SERİLERİNİ BİRLEŞTİRME ----------------
    df = merge_external_macro_and_risk(df)

    # ---------------- ETKİLEŞİM DEĞİŞKENLERİ (X02 & X03) ----------------
    df["X02_faiz_degisimi_x_finansal_borc_aktif"] = (
        df["M03_Faiz_3Aylik_Degisim"] * df["F13_finansal_borc_aktif_orani"]
    )
    df["X03_ofr_fsi_x_kisa_borc_aktif"] = (
        df["R03_OFR_FSI_60d_mean"] * df["F13_kisa_finansal_borc_aktif_orani"]
    )

    df.drop(columns="verified_annual_3m",inplace=True)
    numeric = df.select_dtypes(include="number").columns
    df[numeric] = df[numeric].replace([np.inf, -np.inf], np.nan)
    missing = missing_details(df, report_audits, quarter_methods)
    quality = {
        "reports": [{"ticker": key[0], "year": key[1], "quarter": key[2], **value,
                     "quarter_methods": quarter_methods.get(key, {})} for key, value in report_audits.items()],
        "missing_values": missing,
        "missing_reports": missing_reports,
    }
    return (df, quality) if return_quality else df


def merge_external_macro_and_risk(df: pd.DataFrame) -> pd.DataFrame:
    """
    Dis serileri acik takvim/gecikme varsayimlariyla esler. Tarihsel yayin/vintage
    arsivleri olmadan gercek point-in-time dogrulugu iddia etmez:
    - Aylik GPR, GPRT, GPRA, GEPU_ppp, TUFE, YI-UFE: ay bittikten sonra yayinlandigi icin
      t0 aninda bilinen son tamamlanmis ve yayinlanmis ay (m - 1) eslenir.
    - Aylik Sanayi Uretimi (M06): ~45 gun gecikmeyle yayinlandigi icin (m - 2) eslenir.
    - OFR FSI: gercek gozlemler uzerinde 60 gozlem ortalamasi ve ABD federal
      tatil takviminde 2 is gunu yayin gecikmesi varsayimi.
    """
    monthly_path = EXTERNAL_DIR / "monthly_macro_and_risk.csv"
    daily_path = EXTERNAL_DIR / "daily_fx_and_fsi.csv"

    if monthly_path.is_file():
        m_df = pd.read_csv(monthly_path).drop_duplicates(subset=["ym"]).sort_values("ym").reset_index(drop=True)
        # m_df['ym'] gözlem ayıdır.
        # 1 ay gecikmeli yayınlanan seriler (GPR, GEPU, TÜFE, Yİ-ÜFE, Faiz): gözlem ayı m olan veri (m+1) sonundaki t0'da bilinir
        m_df["ym_lag1"] = (pd.PeriodIndex(m_df["ym"], freq="M") + 1).strftime("%Y-%m")
        # 2 ay gecikmeli yayınlanan seri (Sanayi Üretimi): gözlem ayı m olan veri (m+2) sonundaki t0'da bilinir
        m_df["ym_lag2"] = (pd.PeriodIndex(m_df["ym"], freq="M") + 2).strftime("%Y-%m")

        df["t0_ym"] = df["period_end_date"].str.slice(0, 7)
        df["macro_observation_month"] = (pd.PeriodIndex(df["t0_ym"], freq="M") - 1).strftime("%Y-%m")
        df["industrial_production_observation_month"] = (pd.PeriodIndex(df["t0_ym"], freq="M") - 2).strftime("%Y-%m")

        lag1_cols = [
            "M03_Faiz_Orani",
            "M03_Faiz_3Aylik_Degisim",
            "M04_TUFE_YoY",
            "M05_YIUFE_YoY",
            "GPR",
            "GPRC_TUR",
            "GPRT",
            "GPRA",
            "GEPU_ppp",
        ]
        m_lag1 = m_df[["ym_lag1"] + [c for c in lag1_cols if c in m_df.columns]].rename(columns={"ym_lag1": "t0_ym"})
        df = df.merge(m_lag1, on="t0_ym", how="left")

        if "M06_SanayiUretimi_YoY" in m_df.columns:
            m_lag2 = m_df[["ym_lag2", "M06_SanayiUretimi_YoY"]].rename(columns={"ym_lag2": "t0_ym"})
            df = df.merge(m_lag2, on="t0_ym", how="left")

        df.rename(
            columns={
                "GPR": "R01_GPR",
                "GPRC_TUR": "R01_GPRC_TUR",
                "GPRT": "R04_GPRT",
                "GPRA": "R04_GPRA",
                "GEPU_ppp": "R02_GEPU_ppp",
            },
            inplace=True,
        )
        df.drop(columns=["t0_ym"], inplace=True)

    if daily_path.is_file():
        d_df = pd.read_csv(daily_path)
        d_df["date"] = pd.to_datetime(d_df["date"])
        d_df.sort_values("date", inplace=True)
        d_df_fx = d_df[d_df["USDTRY_obs"].notna()].copy() if "USDTRY_obs" in d_df.columns else d_df.copy()
        d_df_fx["M01_USDTRY_seviye"] = d_df_fx["USDTRY"]
        d_df_fx["M02_EURTRY_seviye"] = d_df_fx["EURTRY"]
        for raw_col, target_col in (("USDTRY", "M01_USDTRY_90g_degisim_pct"), ("EURTRY", "M02_EURTRY_90g_degisim_pct")):
            changes = calendar_fx_change(d_df_fx, raw_col).rename(columns={"change": target_col})
            d_df_fx = d_df_fx.merge(changes, on="date", how="left")
        df["t0_dt"] = pd.to_datetime(df["period_end_date"])
        fx_cols = ["date", "M01_USDTRY_seviye", "M01_USDTRY_90g_degisim_pct", "M02_EURTRY_seviye", "M02_EURTRY_90g_degisim_pct"]
        merged = pd.merge_asof(df.sort_values("t0_dt"), d_df_fx[fx_cols].sort_values("date"), left_on="t0_dt", right_on="date", direction="backward", tolerance=pd.Timedelta(days=7))
        ofr = ofr_available_series(d_df)
        merged = pd.merge_asof(merged.sort_values("t0_dt"), ofr, left_on="t0_dt", right_on="ofr_assumed_available_at", direction="backward")
        for col in ("ofr_observation_date", "ofr_assumed_available_at"):
            merged[col] = merged[col].dt.strftime("%Y-%m-%d")
        if "GPRD" in d_df.columns:
            gprd = gprd_available_series(d_df)
            merged = pd.merge_asof(
                merged.sort_values("t0_dt"),
                gprd,
                left_on="t0_dt",
                right_on="gprd_assumed_available_at",
                direction="backward",
            )
            for col in ("gprd_observation_date", "gprd_assumed_available_at"):
                merged[col] = merged[col].dt.strftime("%Y-%m-%d")
        merged.drop(columns=["t0_dt", "date"], inplace=True)

        # Compute in-quarter trajectory features once per unique (year, quarter, period_end_date)
        unique_q = merged[["year", "quarter", "period_end_date"]].drop_duplicates().sort_values(["year", "quarter"])
        traj_rows = []
        for _, q_row in unique_q.iterrows():
            yr, q_num = int(q_row["year"]), int(q_row["quarter"])
            q_start_dt = pd.Timestamp(f"{yr}-{QUARTER_START_DATES[q_num]}")
            p_end_dt = pd.Timestamp(q_row["period_end_date"])
            traj = compute_in_quarter_trajectories(d_df, q_start_dt, p_end_dt, p_end_dt)
            traj["year"] = yr
            traj["quarter"] = q_num
            traj_rows.append(traj)
        traj_df = pd.DataFrame(traj_rows)
        merged = merged.merge(traj_df, on=["year", "quarter"], how="left")
        df = merged.sort_values(["ticker", "year", "quarter"]).reset_index(drop=True)
    df["macro_availability_policy"] = "assumed_month_lags_latest_vintage;ofr_us_federal_calendar_estimate;gprd_7d_weekly_lag"

    return df


def save_dataset(dataset, output_dir=None, *, quality):
    """Write one canonical CSV and diagnostics; publish the manifest last.

    os.replace failures preserve the existing canonical CSV and fail the build.
    Consumers must verify all hashes recorded in the completed manifest.
    """
    from collections import Counter

    paths = [OUTPUT_CSV] if output_dir is None else [Path(output_dir) / OUTPUT_CSV.name]
    quality_dir = (ROOT_DIR / "data" if output_dir is None else Path(output_dir)) / "quality"
    text = "\ufeff" + dataset.to_csv(index=False)
    for path in paths:
        atomic_text(path, text)
    save_jsonl_gzip(quality_dir / "financial_sources.jsonl.gz", quality["reports"])
    save_jsonl_gzip(quality_dir / "missing_values.jsonl.gz", quality["missing_values"])
    review_rows = []
    for report in quality["reports"]:
        for name, meta in report["quarter_methods"].items():
            if name in ("T01_hasilat_ceyrek","T07_donem_net_kari_ceyrek") and meta.get("review"):
                review_rows.append({"ticker":report["ticker"], "period":f"{report['year']}Q{report['quarter']}",
                                    "field":name,"reported":meta["reported"],"difference":meta["difference"]})
    save_json(quality_dir/"quarter_review.json", review_rows)
    summary = {
        "missing_reports": quality.get("missing_reports", []),
        "rows": len(dataset), "columns": len(dataset.columns),
        "missing_by_column": {c: int(dataset[c].isna().sum() + dataset[c].eq("").sum()) for c in dataset.columns if c != "qa_flags"},
        "missing_reason_counts": dict(Counter(r["reason"] for r in quality["missing_values"])),
        "flagged_reports": [{"ticker": r["ticker"], "year": r["year"], "quarter": r["quarter"], "flags": r["flags"]} for r in quality["reports"] if r["flags"]],
        "fully_point_in_time_verified": False,
        "known_limitations": [
            "CPI levels use archived tables, unverified release timestamps use next month end.",
            "Unresolved quarterly differences are excluded per target in the matrix.",
            "Monthly macro publication dates and historical vintages are not reconstructed.",
            "OFR availability uses a declared US federal calendar estimate, not historical release timestamps.",
            "Mixed financial/commercial income statement scopes need separate validation.",
            "Later comparative KAREL correction requires original first-release evidence for PIT use.",
            "M03 is the OECD overnight interbank proxy, not a commercial loan rate.",
        ],
    }
    save_json(quality_dir / "summary.json", summary)
    manifest = {
        "schema_version": 3,
        "inflation_sha256": sha256(Path(__file__).with_name("inflation_adjustments.py")),
        "basis_sha256": sha256(BASIS_PATH),
        "timestamp_timezone": "Europe/Istanbul for KAP timestamps; daily market series retain source date conventions",
        "csv_files": [{"path": str(path.relative_to(ROOT_DIR)) if path.is_relative_to(ROOT_DIR) else str(path), "sha256": sha256(path)} for path in paths],
        "parser_sha256": sha256(Path(__file__)),
        "quality_code_sha256": sha256(Path(__file__).with_name("financial_quality.py")),
        "catalog_versions": {f.name:sha256(f) for f in (ROOT_DIR/"data/kap_catalog_versions").glob("*.json")},
        "catalog_sha256": sha256(ROOT_DIR / "data/kap_fr_catalog_2010_2020.json"),
        "external_sha256": {name: sha256(EXTERNAL_DIR / name) for name in ("monthly_macro_and_risk.csv", "daily_fx_and_fsi.csv", "cpi_levels.csv")},
        "diagnostics_sha256": {name: sha256(quality_dir / name) for name in ("financial_sources.jsonl.gz", "missing_values.jsonl.gz", "summary.json", "quarter_review.json")},
    }
    save_json(quality_dir / "manifest.json", manifest)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build financial observations and source/missingness diagnostics; does not train a model.")
    parser.add_argument("--start-year",type=int,default=2010)
    parser.add_argument("--end-year",type=int,default=2020)
    parser.add_argument("--end-quarter",type=int,choices=range(1,5),default=4)
    parser.add_argument("--output-dir", type=Path, help="Build into a separate directory instead of replacing the canonical copies.")
    args = parser.parse_args()
    print("Veri seti ve kaynak/eksiklik denetimi olusturuluyor...", flush=True)
    if (args.start_year,args.end_year,args.end_quarter) != (2010,2020,4):
        OUTPUT_CSV = ROOT_DIR / "data" / f"bist_bilanco_tahmini_{args.start_year}_{args.end_year}.csv"
        if args.output_dir is None:
            parser.error("Use a separate --output-dir for extended or partial releases")
    dataset, quality = build_dataset(return_quality=True,start_year=args.start_year,end_year=args.end_year,end_quarter=args.end_quarter)
    summary = save_dataset(dataset, args.output_dir, quality=quality)
    print(f"Uretildi: {summary['rows']} satir, {summary['columns']} sutun. Eksiklik nedenleri: {summary['missing_reason_counts']}")
    print("Bu cikti otomatik olarak PIT-dogrulanmis veya egitime hazir sayilmaz; quality/summary.json dosyasini inceleyin.")
