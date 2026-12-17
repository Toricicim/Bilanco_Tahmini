"""Compare 2023Q3 disclosures with 2024Q3 comparative cells. Never a PIT feature."""
from pathlib import Path
import json
import pandas as pd

from financial_quality import atomic_text
from inflation_adjustments import BASIS_PATH, TARGETS, price_levels, real_value
from parse_and_build_dataset import KAP_RAW_DIR, detect_unit_multiplier, extract_rows_from_html_xls

OUTPUT = KAP_RAW_DIR.parent / "quality" / "tms29_comparison_2023q3.csv"


def quarter_cells(fp, report_year, value_year):
    meta, _ = extract_rows_from_html_xls(fp)
    contexts = meta["contexts"]
    label = "Cari Dönem" if value_year == report_year else "Önceki Dönem"
    expected = f"{label} 3 Aylık 01.07.{value_year} - 30.09.{value_year}"
    headers = [h for h in contexts["headers"] if expected in h]
    if not headers or len(set(map(tuple, headers))) != 1:
        raise ValueError(f"Check header: {fp.name}")
    index = headers[0].index(expected)
    unit, mult = detect_unit_multiplier(meta["original_unit"])
    if not unit.endswith("TL") or not meta["published_at_header"]:
        raise ValueError(f"Missing unit/time: {fp.name}")
    values = {}
    for code, name in (("T01","Hasılat"), ("T07","DÖNEM KARI (ZARARI)")):
        cells = [v for role, title, v in contexts["rows"]
                 if role.startswith("31") and title == name and len(v) == len(headers[0])]
        if len(cells) != 1 or cells[0][index] is None:
            raise ValueError(f"Check {code}: {fp.name}")
        values[code] = cells[0][index]*mult
    return meta, values


def compare():
    basis = json.loads(BASIS_PATH.read_text())
    levels = price_levels()
    output = []
    for key, evidence in basis.items():
        ticker, period, index = key.split(":")
        if period != "2024Q3" or evidence["regime"] != "tms29":
            continue
        old, = KAP_RAW_DIR.glob(f"{ticker}_2023_Q3_*.xls")
        new = KAP_RAW_DIR / f"{ticker}_2024_Q3_{index}.xls"
        a, original = quarter_cells(old, 2023, 2023)
        b, comparative = quarter_cells(new, 2024, 2023)
        if not a["consolidation"] or a["consolidation"] != b["consolidation"]:
            raise ValueError(f"Check scope: {ticker}")
        for code, field in (("T01",TARGETS["T01"]),("T07",TARGETS["T07"])):
            record = {"presentation_currency":"TRY","accounting_regime":"nominal",
                      "period_end_date":"2023-09-30","available_at_dt":pd.Timestamp(a["published_at_header"]),
                      field:original[code]}
            cutoff = pd.Timestamp(b["published_at_header"])
            price, published, _ = levels["2024-09"]
            # This retrospective experiment uses the later price level only for comparison.
            estimate = real_value(record,field,max(cutoff,published),levels)*price/100
            actual = comparative[code]
            output.append(dict(ticker=ticker,target=code,original_tl=original[code],
                               cpi_estimate_tl=round(estimate,2),comparative_tl=actual,
                               absolute_pct_error=round(abs(estimate/actual-1)*100,3) if actual else None,
                               original_id=old.stem.split("_")[-1],original_at=a["published_at_header"],
                               comparative_id=index,comparative_at=b["published_at_header"]))
    return pd.DataFrame(output)


if __name__ == "__main__":
    table = compare()
    print(table.to_string(index=False))
    atomic_text(OUTPUT, table.to_csv(index=False))
