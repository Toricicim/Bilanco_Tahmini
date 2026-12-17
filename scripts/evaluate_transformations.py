"""Exploratory expanding-window comparison. Never a certification of point-in-time quality."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

from inflation_adjustments import TARGETS, to_tl

RATIOS = ["last_known_net_kar_marji", "last_known_nakit_aktif_orani",
          "last_known_ozkaynak_aktif_orani", "last_known_finansal_borc_aktif_orani",
          "inventory_to_assets", "last_known_lag_quarters", "quarter"]
REAL = ["log_real_assets", "log_real_revenue", "real_revenue_growth_qoq",
        "real_revenue_growth_yoy", "last_known_tms29", "last_known_scale_age_days",
        "M04_TUFE_YoY", "inflation_x_inventory", "inflation_x_monetary_exposure",
        "last_known_monetary_gain_assets"]


def design(train, test, columns):
    x = train[columns].dropna(axis=1, how="all")
    med = x.median()
    x = x.fillna(med)
    std = x.std(ddof=0).replace(0,1)
    return ((x-x.mean())/std).to_numpy(), ((test[x.columns].fillna(med)-x.mean())/std).to_numpy()


def compare(frame, year, forest=False):
    if not frame.year.eq(year).any():
        raise ValueError(f"No reports for {year}")
    frame = frame.copy()
    frame["released"] = pd.to_datetime(frame.target_available_at)
    frame["period"] = frame.year*4+frame.quarter
    results = []
    for code, field in TARGETS.items():
        target = "target_"+field
        last, seasonal = ["last_known_"+field[4:], "lag4_"+field[4:]]
        rows = frame.loc[frame["eligible_"+code] & frame.qa_flags.isna()]
        for (h, period), test in rows.loc[rows.year==year].groupby(["horizon_days","period"]):
            cutoff = pd.Timestamp(test.t0_date.min()) + pd.Timedelta(days=1)
            train = rows.loc[(rows.horizon_days==h) & (rows.period<period) & (rows.released<cutoff)]
            test = test.dropna(subset=[last,seasonal])
            if test.empty or len(train)<50:
                continue
            if (test.released < cutoff).any():
                raise ValueError("Already published target")
            estimates = {"last":test[last], "seasonal":test[seasonal]}
            for name, columns in [("raw",[last,seasonal,"last_known_scale","quarter"]),
                                  ("ratio",RATIOS), ("combined",RATIOS+REAL)]:
                x, z = design(train, test, columns)
                y = train[target if name=="raw" else "scaled_"+code].to_numpy()
                beta = np.linalg.solve(x.T@x + np.eye(x.shape[1]), x.T@(y-y.mean()))
                preds = {"ridge":y.mean()+z@beta}
                if forest:
                    from sklearn.ensemble import RandomForestRegressor
                    model = RandomForestRegressor(n_estimators=100,max_depth=4,min_samples_leaf=10,random_state=29)
                    preds["rf"] = model.fit(x,y).predict(z)
                for kind, pred in preds.items():
                    estimates[kind+"_"+name] = pred if name=="raw" else to_tl(code,pred,test.last_known_scale)
            for name, estimate in estimates.items():
                err = (test[target]-estimate).abs()
                results.append(pd.DataFrame(dict(target=code,horizon=h,method=name,
                    mae_tl=err,scaled_mae=err/test.last_known_scale)))
    if not results:
        raise ValueError("No comparable evaluation folds")
    table = pd.concat(results).groupby(["target","horizon","method"]).agg(
        n=("mae_tl","size"),mae_tl=("mae_tl","mean"),scaled_mae=("scaled_mae","mean"))
    base = table.xs("seasonal",level="method").mae_tl
    table["gain_vs_seasonal"] = 1-table.mae_tl/base.replace(0,np.nan)
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix",type=Path)
    parser.add_argument("--test-year",type=int,required=True)
    parser.add_argument("--forest",action="store_true")
    parser.add_argument("--output",type=Path,help="Optional exploratory result CSV")
    args = parser.parse_args()
    print("Keşif deneyi. Yayın sürümleri doğrulanmadı. Üretim performansı değildir.")
    result = compare(pd.read_csv(args.matrix),args.test_year,args.forest)
    result.insert(0,"test_year",args.test_year)
    if args.output:
        from financial_quality import atomic_text
        if args.output.resolve() == args.matrix.resolve():
            parser.error("Choose a separate file for results")
        atomic_text(args.output,result.to_csv())
    else:
        print(result.to_csv())
