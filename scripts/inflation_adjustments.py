"""TMS 29 mechanics and historical (latest-vintage) CPI proxies, kept separate."""
from pathlib import Path
import math
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CPI_PATH = ROOT / "data/external/cpi_levels.csv"
BASIS_PATH = ROOT / "data/report_basis.json"
TARGETS = {"T01": "T01_hasilat_ceyrek", "T07": "T07_donem_net_kari_ceyrek",
           "T11": "T11_toplam_varliklar", "T14": "T14_toplam_ozkaynaklar"}


def price_levels(path=CPI_PATH):
    """Chain 2025=100 to 2003=100 using the common Dec 2025 observation."""
    data = pd.read_csv(path, keep_default_na=False)
    if data.ym.duplicated().any() or not data.base_year.isin([2003, 2025]).all():
        raise ValueError("Duplicate CPI month or unsupported base")
    result = {}
    for r in data.itertuples():
        if not math.isfinite(r.index_level) or r.index_level <= 0:
            raise ValueError(f"Invalid CPI for {r.ym}")
        level = r.index_level * (3513.87 / 110.39 if r.base_year == 2025 else 1)
        # Missing releases are conservative estimates, never certified vintages.
        end = pd.Period(r.ym, freq="M").end_time
        known = pd.Timestamp(r.published_at) if r.published_at else end + pd.offsets.MonthEnd(1)
        if pd.isna(known) or known <= end:
            raise ValueError(f"Invalid CPI timestamp for {r.ym}")
        result[r.ym] = (level, known, bool(r.published_at))
    return result


def basis_for(row, evidence):
    """Never infer TMS 29 from presentation currency or the calendar alone."""
    period = row["observation_period"]
    key = f"{row['ticker']}:{period}:{row['disclosure_index']}"
    meta = evidence.get(key, {})
    regime = meta.get("regime", "nominal" if period < "2023Q4" else "unknown")
    if regime not in {"nominal", "tms29", "unknown", "translated"}:
        raise ValueError(f"Unknown reporting basis: {key}")
    if meta and not (meta.get("source") and meta.get("available_at") and meta.get("functional_currency")):
        raise ValueError(f"Missing basis evidence: {key}")
    if regime == "tms29" and meta["functional_currency"] != "TRY":
        raise ValueError(f"Check functional currency: {key}")
    return dict(accounting_regime=regime, functional_currency=meta.get("functional_currency","unknown"),
                presentation_currency=row["currency"], vintage_id=key,
                price_level_date=row["period_end_date"] if regime == "tms29" else "",
                basis_available_at=max(row["source_available_at"], meta.get("available_at","")))


def compatible(a, b):
    return (a["accounting_regime"] in ("nominal", "tms29")
            and a["presentation_currency"] == "TRY" and bool(a["consolidation"])
            and all(a[k] == b[k] for k in ("ticker", "accounting_regime", "functional_currency",
                                           "presentation_currency", "consolidation")))


def factor(a, b, levels):
    """Multiplier and latest CPI dependency for previous YTD, or no safe difference."""
    if not b or not compatible(a, b) or a["year"] != b["year"] or a["quarter"] != b["quarter"] + 1:
        return np.nan, None
    if a["accounting_regime"] == "nominal":
        return 1., None
    current = levels.get(str(a["price_level_date"])[:7])
    previous = levels.get(str(b["price_level_date"])[:7])
    if not current or not previous:
        return np.nan, None
    return current[0] / previous[0], max(current[1], previous[1])


def real_value(row, field, cutoff, levels):
    """Deflate a known TRY observation. Equal monthly flows are an explicit proxy."""
    if not row or row["presentation_currency"] != "TRY" or row["accounting_regime"] not in ("nominal","tms29"):
        return np.nan
    if pd.isna(row["available_at_dt"]) or row["available_at_dt"] > cutoff:
        return np.nan
    end = pd.Period(row["period_end_date"], freq="M")
    months = [end]
    if row["accounting_regime"] == "tms29":
        months = [pd.Period(row["price_level_date"], freq="M")]
    elif field.endswith("_ceyrek"):
        months = [end, end-1, end-2]
    prices = [levels.get(str(m)) for m in months]
    if any(p is None or p[1] > cutoff for p in prices):
        return np.nan
    return row[field] * sum(100 / p[0] for p in prices) / len(prices)


def to_tl(target, z, scale):
    return scale * (np.exp(z) if target == "T11" else z)


def pit_features(rec, history, target, cutoff, levels):
    # history is keyed by calendar quarter and contains only available reports.
    last = history[max(history)] if history else None
    scale_row = next((history[k] for k in sorted(history, reverse=True)
                      if history[k]["T11_toplam_varliklar"] > 0), None)
    scale = scale_row["T11_toplam_varliklar"] if scale_row else np.nan
    rec["last_known_scale"] = scale
    rec["scale_period"] = scale_row["observation_period"] if scale_row else ""
    rec["last_known_scale_age_days"] = (cutoff - pd.Timestamp(scale_row["period_end_date"])).days if scale_row else None
    rec["history_available_at"] = max((r["available_at_dt"] for r in history.values()), default=None)
    for code, field in TARGETS.items():
        value = target[field]
        valid = (rec["eligible_for_nowcast"] and pd.notna(value) and pd.notna(scale)
                 and pd.notna(target["available_at_dt"]) and target["presentation_currency"] == "TRY"
                 and target["accounting_regime"] != "unknown"
                 and target["publication_status"] == "selected_version_dated"
                 and (code != "T11" or value > 0))
        rec["eligible_" + code] = valid
        rec["scaled_" + code] = (math.log(value/scale) if code=="T11" else value/scale) if valid else np.nan
    if not last:
        return
    regime = last["accounting_regime"]
    rec["last_known_tms29"] = {"tms29":1, "nominal":0}.get(regime)
    revenue = real_value(last, TARGETS["T01"], cutoff, levels)
    assets = real_value(last, TARGETS["T11"], cutoff, levels)
    rec["log_real_revenue"] = math.log(revenue) if revenue > 0 else np.nan
    rec["log_real_assets"] = math.log(assets) if assets > 0 else np.nan
    for distance, suffix in [(1,"qoq"),(4,"yoy")]:
        past = history.get(max(history)-distance)
        prev = real_value(past, TARGETS["T01"], cutoff, levels)
        rec["real_revenue_growth_"+suffix] = revenue / prev - 1 if prev > 0 and compatible(last,past) else np.nan
    a = last["T11_toplam_varliklar"]
    if not a > 0:
        return
    rec["inventory_to_assets"] = last["T10_stoklar"]/a
    rec["monetary_exposure_proxy"] = (last["T08_nakit_ve_nakit_benzerleri"] + last["T09_ticari_alacaklar"]
        - last["T12_finansal_borclar"] - last["F12_ticari_borclar"])/a
    rec["last_known_monetary_gain_assets"] = last["net_monetary_gain_loss_ceyrek"]/a if regime == "tms29" else np.nan
    if pd.notna(rec["M04_TUFE_YoY"]):
        rate = rec["M04_TUFE_YoY"]/100
        rec["inflation_x_inventory"] = rate * rec["inventory_to_assets"]
        rec["inflation_x_monetary_exposure"] = rate * rec["monetary_exposure_proxy"]
