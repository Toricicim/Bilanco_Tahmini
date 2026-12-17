"""
fetch_kap_financials_2010_2020.py
=================================
Bilanco_Tahmini reposundaki (docs/model_oncesi/degiskenler.json ve DEGISKEN_LISTESI.md)
kurallara uygun olarak KAP'tan secilen yillar arasindaki (varsayilan 2021Q1–2026Q3) finansal raporlari
ceker ve secilen 6 farkli sektordeki 5'er sirketin (toplam 30 BIST sirketi) tablo verilerini
data/kap_raw_xls/ altina Arsivler.

Ayrica KAP /tr/api/disclosure/members/byCriteria servisi uzerinden her sirket-ceyrek
finansal raporunun ilk kamuya aciklanma tarihini (first_published_at) ve bildirim
numarasini (disclosure_index) dogrular.
"""

import argparse
import datetime
import io
import socket
import json
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
KAP_RAW_DIR = ROOT_DIR / "data" / "kap_raw_xls"
KAP_ZIPS_DIR = ROOT_DIR / "data" / "kap_zips"
KAP_RAW_DIR.mkdir(parents=True, exist_ok=True)
KAP_ZIPS_DIR.mkdir(parents=True, exist_ok=True)

# 6 Farkli Sektorden 5'er Sirket (Toplam 30 Sirket)
SELECTED_COMPANIES = {
    # 1. Teknoloji ve Savunma (TEKNOLOJİ)
    "ASELS": {
        "sector_group": "Teknoloji ve Savunma",
        "kap_main_sector": "TEKNOLOJİ",
        "kap_sub_sector": "SAVUNMA",
        "title": "ASELSAN ELEKTRONİK SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a1413b7ef401413bc2251e0047",
    },
    "LOGO": {
        "sector_group": "Teknoloji ve Savunma",
        "kap_main_sector": "TEKNOLOJİ",
        "kap_sub_sector": "BİLİŞİM",
        "title": "LOGO YAZILIM SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a14158e41e01415b41210a6e8c",
    },
    "NETAS": {
        "sector_group": "Teknoloji ve Savunma",
        "kap_main_sector": "TEKNOLOJİ",
        "kap_sub_sector": "BİLİŞİM",
        "title": "NETAŞ TELEKOMÜNİKASYON A.Ş.",
        "mkkMemberOid": "4028e4a240f2ef47014111d7df220232",
    },
    "ALCTL": {
        "sector_group": "Teknoloji ve Savunma",
        "kap_main_sector": "TEKNOLOJİ",
        "kap_sub_sector": "BİLİŞİM",
        "title": "ALCATEL LUCENT TELETAŞ TELEKOMÜNİKASYON A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed71014110e38acb01b5",
    },
    "KAREL": {
        "sector_group": "Teknoloji ve Savunma",
        "kap_main_sector": "TEKNOLOJİ",
        "kap_sub_sector": "BİLİŞİM",
        "title": "KAREL ELEKTRONİK SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a246b4c5a90147d42c754a6bba",
    },
    # 2. Enerji ve Rafineri (ELEKTRİK GAZ VE SU / RAFİNERİ)
    "TUPRS": {
        "sector_group": "Enerji ve Rafineri",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "KİMYA İLAÇ PETROL LASTİK VE PLASTİK ÜRÜNLER",
        "title": "TÜPRAŞ-TÜRKİYE PETROL RAFİNERİLERİ A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed720140f37f139c01bc",
    },
    "AYGAZ": {
        "sector_group": "Enerji ve Rafineri",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "KİMYA İLAÇ PETROL LASTİK VE PLASTİK ÜRÜNLER",
        "title": "AYGAZ A.Ş.",
        "mkkMemberOid": "4028e4a140e95be70140ee03bd6000e0",
    },
    "AKSEN": {
        "sector_group": "Enerji ve Rafineri",
        "kap_main_sector": "ELEKTRİK GAZ VE SU",
        "kap_sub_sector": "ELEKTRİK GAZ VE BUHAR",
        "title": "AKSA ENERJİ ÜRETİM A.Ş.",
        "mkkMemberOid": "4028e4a241733d42014179341a147ddb",
    },
    "ZOREN": {
        "sector_group": "Enerji ve Rafineri",
        "kap_main_sector": "ELEKTRİK GAZ VE SU",
        "kap_sub_sector": "ELEKTRİK GAZ VE BUHAR",
        "title": "ZORLU ENERJİ ELEKTRİK ÜRETİM A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed7201412c19687407a7",
    },
    "AKENR": {
        "sector_group": "Enerji ve Rafineri",
        "kap_main_sector": "ELEKTRİK GAZ VE SU",
        "kap_sub_sector": "ELEKTRİK GAZ VE BUHAR",
        "title": "AKENERJİ ELEKTRİK ÜRETİM A.Ş.",
        "mkkMemberOid": "4028e4a14184e9cf01419bffce0b5a69",
    },
    # 3. Ulaştırma ve Lojistik (ULAŞTIRMA VE DEPOLAMA)
    "THYAO": {
        "sector_group": "Ulaştırma ve Lojistik",
        "kap_main_sector": "ULAŞTIRMA VE DEPOLAMA",
        "kap_sub_sector": "ULAŞTIRMA VE DEPOLAMA",
        "title": "TÜRK HAVA YOLLARI A.O.",
        "mkkMemberOid": "4028e4a140f2ed720140f376bebb01a7",
    },
    "CLEBI": {
        "sector_group": "Ulaştırma ve Lojistik",
        "kap_main_sector": "ULAŞTIRMA VE DEPOLAMA",
        "kap_sub_sector": "ULAŞTIRMA VE DEPOLAMA",
        "title": "ÇELEBİ HAVA SERVİSİ A.Ş.",
        "mkkMemberOid": "4028e4a140ee84900140f1f1584c0015",
    },
    "RYSAS": {
        "sector_group": "Ulaştırma ve Lojistik",
        "kap_main_sector": "ULAŞTIRMA VE DEPOLAMA",
        "kap_sub_sector": "ULAŞTIRMA VE DEPOLAMA",
        "title": "REYSAŞ TAŞIMACILIK VE LOJİSTİK TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140ee847b0140f203980d0030",
    },
    "GSDDE": {
        "sector_group": "Ulaştırma ve Lojistik",
        "kap_main_sector": "ULAŞTIRMA VE DEPOLAMA",
        "kap_sub_sector": "ULAŞTIRMA VE DEPOLAMA",
        "title": "GSD DENİZCİLİK GAYRİMENKUL İNŞAAT SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140e95be70140ee2a7f39013b",
    },
    "TAVHL": {
        "sector_group": "Ulaştırma ve Lojistik",
        "kap_main_sector": "ULAŞTIRMA VE DEPOLAMA",
        "kap_sub_sector": "ULAŞTIRMA VE DEPOLAMA",
        "title": "TAV HAVALİMANLARI HOLDİNG A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed720140f31195ef010e",
    },
    # 4. Otomotiv ve Sanayi (METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI)
    "FROTO": {
        "sector_group": "Otomotiv ve Sanayi",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI",
        "title": "FORD OTOMOTİV SANAYİ A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed71014106890fae0138",
    },
    "TOASO": {
        "sector_group": "Otomotiv ve Sanayi",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI",
        "title": "TOFAŞ TÜRK OTOMOBİL FABRİKASI A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed710140f328bed700a5",
    },
    "TTRAK": {
        "sector_group": "Otomotiv ve Sanayi",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI",
        "title": "TÜRK TRAKTÖR VE ZİRAAT MAKİNELERİ A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed720140f3790d6a01ad",
    },
    "OTKAR": {
        "sector_group": "Otomotiv ve Sanayi",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI",
        "title": "OTOKAR OTOMOTİV VE SAVUNMA SANAYİ A.Ş.",
        "mkkMemberOid": "4028e4a140ee35c70140ee4316b3001d",
    },
    "ARCLK": {
        "sector_group": "Otomotiv ve Sanayi",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "METAL EŞYA MAKİNE ELEKTRİKLİ CİHAZLAR VE ULAŞIM ARAÇLARI",
        "title": "ARÇELİK A.Ş.",
        "mkkMemberOid": "4028e4a240e95dc90140ed55b43900cf",
    },
    # 5. Perakende ve Gıda (PERAKENDE TİCARET / GIDA İÇECEK)
    "BIMAS": {
        "sector_group": "Perakende ve Gıda",
        "kap_main_sector": "TOPTAN VE PERAKENDE TİCARET",
        "kap_sub_sector": "PERAKENDE TİCARET",
        "title": "BİM BİRLEŞİK MAĞAZALAR A.Ş.",
        "mkkMemberOid": "4028e4a140e95be70140ee1b7b030119",
    },
    "MGROS": {
        "sector_group": "Perakende ve Gıda",
        "kap_main_sector": "TOPTAN VE PERAKENDE TİCARET",
        "kap_sub_sector": "PERAKENDE TİCARET",
        "title": "MİGROS TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a141462df2014150162e1c3424",
    },
    "ULKER": {
        "sector_group": "Perakende ve Gıda",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "GIDA, İÇECEK VE TÜTÜN",
        "title": "ÜLKER BİSKÜVİ SANAYİ A.Ş.",
        "mkkMemberOid": "4028e4a14184e9c901419801438a422b",
    },
    "CCOLA": {
        "sector_group": "Perakende ve Gıda",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "GIDA, İÇECEK VE TÜTÜN",
        "title": "COCA-COLA İÇECEK A.Ş.",
        "mkkMemberOid": "4028e4a140ee35c00140ee586bdd0034",
    },
    "AEFES": {
        "sector_group": "Perakende ve Gıda",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "GIDA, İÇECEK VE TÜTÜN",
        "title": "ANADOLU EFES BİRACILIK VE MALT SANAYİİ A.Ş.",
        "mkkMemberOid": "4028e4a140e95bea0140ed2fde10009d",
    },
    # 6. Demir-Çelik ve Ana Metal (ANA METAL SANAYİ)
    "EREGL": {
        "sector_group": "Demir-Çelik ve Ana Metal",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "ANA METAL SANAYİ",
        "title": "EREĞLİ DEMİR VE ÇELİK FABRİKALARI T.A.Ş.",
        "mkkMemberOid": "4028e4a240e95dc90140ede4c12a0133",
    },
    "KRDMD": {
        "sector_group": "Demir-Çelik ve Ana Metal",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "ANA METAL SANAYİ",
        "title": "KARDEMİR KARABÜK DEMİR ÇELİK SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed7201412ace3ada0707",
    },
    "CEMTS": {
        "sector_group": "Demir-Çelik ve Ana Metal",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "ANA METAL SANAYİ",
        "title": "ÇEMTAŞ ÇELİK MAKİNA SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140ee84900140f1f334ce0025",
    },
    "BRSAN": {
        "sector_group": "Demir-Çelik ve Ana Metal",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "ANA METAL SANAYİ",
        "title": "BORUSAN BİRLEŞİK BORU FABRİKALARI SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed7201412ac9ca5d06e6",
    },
    "SARKY": {
        "sector_group": "Demir-Çelik ve Ana Metal",
        "kap_main_sector": "İMALAT",
        "kap_sub_sector": "ANA METAL SANAYİ",
        "title": "SARKUYSAN ELEKTROLİTİK BAKIR SANAYİ VE TİCARET A.Ş.",
        "mkkMemberOid": "4028e4a140f2ed7101410294f924012d",
    },
}


def retry_delay(attempt, header):
    """Respect Retry-After seconds and HTTP dates, back off when the service gives no delay."""
    from email.utils import parsedate_to_datetime
    delay = min(60 * 2**attempt, 600)
    if header:
        try:
            seconds = int(header) if header.isdigit() else parsedate_to_datetime(header).timestamp() - time.time()
            delay = max(delay, seconds + 5)
        except (TypeError, ValueError, OverflowError):
            pass
    return delay


def _kap_request(url, body=None, min_sleep=15):
    from download_data import require_network
    require_network()
    headers = {"User-Agent": "BilancoResearch/1.0", "Accept-Language": "tr",
               "Referer": "https://www.kap.org.tr/tr/finansal-tablolar"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers=headers)
    time.sleep(min_sleep)
    for attempt in range(6):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 5:
                raise
            delay = retry_delay(attempt, exc.headers.get("Retry-After"))
            print(f"[HTTP {exc.code}] {url}, {delay:.0f} sn bekleniyor.", flush=True)
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError) as exc:
            if isinstance(getattr(exc, "reason", None), socket.gaierror) or attempt == 5:
                raise
            time.sleep(retry_delay(attempt, None))


def kap_get_with_retry(url, min_sleep=15):
    return _kap_request(url, min_sleep=min_sleep)


def kap_post_with_retry(url, body, min_sleep=15):
    return _kap_request(url, body, min_sleep)


def complete_local_quarter(year, quarter):
    """Check all selected companies and KAP header dates before skipping a download."""
    found = set()
    for fp in KAP_RAW_DIR.glob(f"*_{year}_Q{quarter}_*.xls"):
        if fp.stat().st_size < 1000:
            continue
        with fp.open("rb") as stream:
            header = stream.read(10000).decode("utf-8", errors="ignore")
        if ("Gönderim Tarihi:" in header and f"Yıl:{year}" in header
                and f"Periyot:{quarter}" in header and "Bildirim Tipi:FR" in header):
            found.add(fp.name.split("_")[0])
    return set(SELECTED_COMPANIES).issubset(found)


def extract_archive_entries(zip_path: Path, raw_bytes: bytes) -> list[tuple[str, bytes]]:
    """Hem standart ZIP hem de KAP'in bazi donemlerde (orn. 2015 Q4) sundugu RAR arsivlerini acar."""
    if not raw_bytes.startswith(b"Rar!"):
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
            return [(name, zf.read(name)) for name in zf.namelist() if name.lower().endswith(".xls")]
        except zipfile.BadZipFile:
            pass
    # RAR veya farkli arsiv ise Windows bsdtar (tar.exe) ile gecici klasore ac
    entries: list[tuple[str, bytes]] = []
    tmp_dir = Path(tempfile.mkdtemp(prefix="kap_rar_"))
    try:
        subprocess.run(["tar", "-xf", str(zip_path), "-C", str(tmp_dir)], check=False, capture_output=True)
        for fp in tmp_dir.rglob("*.xls"):
            entries.append((fp.name, fp.read_bytes()))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return entries


def download_all_quarters(start_year=2010, end_year=2020, end_quarter=4):
    for yr in range(start_year, end_year+1):
        for per in [1, 2, 3, 4]:
            if yr == end_year and per > end_quarter:
                break
            if yr >= 2021 and complete_local_quarter(yr, per):
                print(f"  -> {yr} Q{per}: 30/30 yerel rapor mevcut, atlandı.", flush=True)
                continue
            zip_path = KAP_ZIPS_DIR / f"kap_{yr}_Q{per}.zip"
            if zip_path.is_file() and zip_path.stat().st_size > 1000:
                raw_zip = zip_path.read_bytes()
            else:
                url = f"https://www.kap.org.tr/tr/api/financialTable/download/{yr}/{per}"
                print(f"[KAP ZIP] {yr} Q{per} indiriliyor...", flush=True)
                raw_zip = kap_get_with_retry(url)
                if raw_zip[:2] not in (b"PK",b"Ra"):
                    raise ValueError(f"Unexpected archive format {yr}Q{per}")
                temp_path = zip_path.with_suffix(".part")
                temp_path.write_bytes(raw_zip)
                temp_path.replace(zip_path)

            entries = extract_archive_entries(zip_path, raw_zip)
            store_reports(yr, per, entries)


def store_reports(yr, per, entries):
    tickers = set(SELECTED_COMPANIES)
    alias_map = {"KRDMA": "KRDMD", "KRDMB": "KRDMD", "KRDMD": "KRDMD"}
    extracted = 0
    for name, file_bytes in entries:
        # Filename format:
        # 2010-2015: MT_ASELS.xls or MT_KRDMA.xls
        # 2016-2020: ASELS_884518_2020_3.xls or KRDMA, KRDMB, KRDMD_884518_2020_3.xls
        matched_ticker = None
        stem = Path(name).stem
        if stem.startswith("MT_"):
            code_part = stem[3:]
            codes = [c.strip() for c in re.split(r"[, \-]+", code_part) if c.strip()]
            for c in codes:
                mapped = alias_map.get(c, c)
                if mapped in tickers:
                    matched_ticker = mapped
                    break
        else:
            parts = stem.split("_")
            first_part = parts[0] if parts else ""
            codes = [c.strip() for c in re.split(r"[, \-]+", first_part) if c.strip()]
            for c in codes:
                mapped = alias_map.get(c, c)
                if mapped in tickers:
                    matched_ticker = mapped
                    break

        if matched_ticker:
            if yr >= 2021 and not re.fullmatch(r".+_\d+_"+str(yr)+"_"+str(per), stem):
                raise ValueError(f"Unexpected file or period: {name}")
            disc_idx = ""
            if not stem.startswith("MT_"):
                parts = stem.split("_")
                if len(parts) >= 2 and parts[1].isdigit():
                    disc_idx = parts[1]
            out_file = KAP_RAW_DIR / f"{matched_ticker}_{yr}_Q{per}{('_' + disc_idx) if disc_idx else ''}.xls"
            if not out_file.is_file():
                out_file.write_bytes(file_bytes)
            elif out_file.read_bytes() != file_bytes:
                raise ValueError(f"Conflicting source version: {out_file}")
            extracted += 1
    print(f"  -> {yr} Q{per}: {extracted}/30 sirket dosyasi hazir.", flush=True)


def import_download(directory):
    """Accept KAP browser downloads, checking each disclosure's period before import."""
    match = re.fullmatch(r"(20\d{2})-(3|6|9|12) Ayl[iı]k|(?:20\d{2})-Y[iı]ll[iı]k", directory.name)
    if not match or not directory.is_dir():
        raise ValueError(f"Expected an unpacked KAP directory such as 2024-9 Aylik: {directory}")
    year, quarter = int(directory.name[:4]), int(match[2] or 12)//3
    files = sorted(directory.glob("*.xls"))
    if not files:
        raise ValueError(f"No reports: {directory}")
    store_reports(year, quarter, ((fp.name,fp.read_bytes()) for fp in files if not fp.is_symlink()))


def fetch_publication_dates(start_year, end_year, refresh=False):
    from financial_quality import save_json
    root = ROOT_DIR / "data"
    all_oids = [v["mkkMemberOid"] for v in SELECTED_COMPANIES.values()]
    url = "https://www.kap.org.tr/tr/api/disclosure/members/byCriteria"
    today = datetime.date.today()
    for yr in range(start_year, min(end_year+1,today.year)+1):
        to_date = min(today, datetime.date(yr,12,31)).isoformat()
        directory = root / "kap_catalog_versions"
        directory.mkdir(exist_ok=True)
        snapshot = directory / f"{yr}_{to_date}.json"
        if snapshot.exists() and not refresh:
            continue
        body = {
            "fromDate": f"{yr}-01-01",
            "toDate": to_date,
            "mkkMemberOidList": all_oids,
            "disclosureClass": "FR",
            "subjectList": [],
        }
        print(f"[KAP] {yr} yayın takvimi alınıyor...", flush=True)
        raw = kap_post_with_retry(url, body)
        rows = json.loads(raw.decode("utf-8"))
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Invalid KAP catalog response for {yr}")
        if snapshot.exists():
            snapshot = directory / f"{yr}_{to_date}_{time.time_ns()}.json"
        save_json(snapshot, {"disclosures": rows, "through": to_date})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-year", type=int, default=2021)
    parser.add_argument("--end-year", type=int, default=2026)
    parser.add_argument("--end-quarter",type=int, choices=range(1,5), default=3)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archives-only", action="store_true")
    mode.add_argument("--catalog-only", action="store_true")
    parser.add_argument("--refresh-catalog", action="store_true")
    parser.add_argument("--import-folders", type=Path, nargs="+", help="Offline import of unpacked KAP archives")
    args = parser.parse_args()
    if args.import_folders:
        for directory in args.import_folders:
            import_download(directory)
        raise SystemExit(0)
    if not 2010 <= args.start_year <= args.end_year <= datetime.date.today().year:
        parser.error("Invalid year range")
    if not args.archives_only:
        fetch_publication_dates(args.start_year, args.end_year, args.refresh_catalog)
    if not args.catalog_only:
        download_all_quarters(args.start_year, args.end_year, args.end_quarter)
