"""Rebuild the separate 2010–2026 pilot from disk, preserving 2010–2020 outputs."""
from pathlib import Path
import subprocess
import sys

import pandas as pd
from financial_quality import atomic_text

ROOT = Path(__file__).resolve().parents[1]


def run(script, *args):
    return subprocess.run([sys.executable, "-B", ROOT/"scripts"/script, *args], cwd=ROOT).returncode


def review_tables(directory, csv, matrix):
    reports = pd.read_csv(ROOT/directory/csv)
    open_basis = reports.loc[reports.accounting_regime.eq("unknown"),
                             ["ticker","observation_period","vintage_id","report_available_at",
                              "original_unit","consolidation","disclosure_index"]].copy()
    open_basis["url"] = "https://www.kap.org.tr/tr/Bildirim/" + open_basis.disclosure_index.astype("Int64").astype(str)
    atomic_text(ROOT/directory/"quality/basis_review.csv", open_basis.to_csv(index=False))
    rows = pd.read_csv(ROOT/matrix)
    counts = rows.groupby(["year","horizon_days"])[["eligible_for_nowcast","eligible_T01","eligible_T07",
                                                     "eligible_T11","eligible_T14"]].sum()
    atomic_text(ROOT/directory/"quality/eligible_counts.csv", counts.to_csv())
    print(f"Rejim doğrulaması bekleyen rapor sayısı: {len(open_basis)}",flush=True)


if __name__ == "__main__":
    directory = Path("data/pilot")
    csv = "bist_bilanco_tahmini_2010_2026.csv"
    matrix = directory/"training_matrix.csv"
    for command in (
        ("parse_and_build_dataset.py", "--end-year", "2026", "--end-quarter", "3", "--output-dir",directory),
        ("build_training_matrix.py","--canonical", directory/csv,"--output", matrix),
        ("audit_dataset.py","--data-dir",directory,"--csv-name",csv,"--matrix",matrix),
    ):
        code = run(*command)
        if command[0] == "audit_dataset.py" and code in (0,2):
            review_tables(directory,csv,matrix)
        if code:
            raise SystemExit(code)
