"""Independent source examples. Amounts in the reports' presentation units."""
import math
from pathlib import Path
import sys
import unittest

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
import inflation_adjustments as ia
from parse_and_build_dataset import derive_quarterly_flows, parse_financial_rows


def report(q, value, regime="tms29", year=2024):
    period = pd.Period(f"{year}Q{q}")
    date = period.end_time.strftime("%Y-%m-%d")
    return dict(ticker="ASELS", year=year, quarter=q, consolidation="Konsolide",
                accounting_regime=regime, functional_currency="TRY", presentation_currency="TRY",
                price_level_date=date, period_end_date=date,
                source_available_at=(period.end_time+pd.Timedelta(days=45)).isoformat(),
                T01_hasilat_ytd=value, unit_multiplier=1)


class InflationTests(unittest.TestCase):
    def test_published_pairs(self):
        # Sources and units in docs/model_oncesi/TMS29.md
        for h1, ytd, actual in [(35718695,60715973,21811334),(221742860,367459491,125938187)]:
            with self.subTest(ytd=ytd):
                df, _ = derive_quarterly_flows(pd.DataFrame([report(2,h1),report(3,ytd)]))
                self.assertAlmostEqual(df.loc[1,"T01_hasilat_ceyrek"],actual,delta=1)

    def test_tuprs_discrepancy_is_preserved_and_flagged(self):
        q3 = dict(report(3,599332001), T01_hasilat_3m_raw=196222650)
        df, methods = derive_quarterly_flows(pd.DataFrame([report(2,370096723),q3]))
        self.assertEqual(df.loc[1,"T01_hasilat_ceyrek"],196222650)
        self.assertTrue(methods["ASELS",2024,3]["T01_hasilat_ceyrek"]["review"])

    def test_tuprs_rounding_requires_two_independent_lines(self):
        from parse_and_build_dataset import KAP_RAW_DIR, extract_rows_from_html_xls
        rows = []
        for q in (2,3):
            _, raw = extract_rows_from_html_xls(next(KAP_RAW_DIR.glob(f"TUPRS_2024_Q{q}_*.xls")))
            values = parse_financial_rows(raw, 1)
            rows.append(dict(report(q,0), **values))
        df, methods = derive_quarterly_flows(pd.DataFrame(rows))
        audit = methods["ASELS",2024,3]["T01_hasilat_ceyrek"]
        self.assertEqual(df.loc[1,"T01_hasilat_ceyrek"],196222650)
        self.assertEqual(audit["reconciliation"],"rounded_factor_5dp")
        self.assertAlmostEqual(audit["factor"],1.08920)
        rows[1]["T07_donem_net_kari_3m_raw"] += 10
        _, methods = derive_quarterly_flows(pd.DataFrame(rows))
        self.assertTrue(methods["ASELS",2024,3]["T01_hasilat_ceyrek"]["review"])

    def test_transition_and_missing_quarter_block_difference(self):
        for prev in (report(3,32066743,"nominal",2023), report(2,100,"tms29",2023)):
            df, _ = derive_quarterly_flows(pd.DataFrame([prev,report(4,73592774,"tms29",2023)]))
            self.assertTrue(pd.isna(df.loc[1,"T01_hasilat_ceyrek"]))
            self.assertEqual(df.loc[1,"T01_hasilat_ytd"],73592774)

    def test_translation_does_not_trigger_turkish_cpi(self):
        rows = [report(2,585069,"translated",2026),report(3,981030,"translated",2026)]
        for row in rows:
            row["functional_currency"]="USD"
        rows[1]["T01_hasilat_3m_raw"]=395961
        data,_ = derive_quarterly_flows(pd.DataFrame(rows))
        self.assertEqual(data.loc[1,"T01_hasilat_ceyrek"],395961)
        self.assertTrue(math.isnan(ia.factor(rows[1],rows[0],ia.price_levels())[0]))

    def test_monetary_lines_separate(self):
        data = parse_financial_rows([("Gelir Tablosu",None,None),("Net Parasal Pozisyon Kazançları (Kayıpları)",-100,-25),
                                    ("Nakit Akış Tablosu",None,None),("Nakit ve Nakit Benzerleri Üzerindeki Enflasyon Etkisi",-15,None)],1000)
        self.assertEqual(data["net_monetary_gain_loss_3m_raw"],-25000)
        self.assertEqual(data["cash_inflation_effect_ytd"],-15000)

    def test_price_base_and_future_release(self):
        levels=ia.price_levels()
        self.assertAlmostEqual(levels["2026-09"][0]/levels["2025-12"][0],137.23/110.39)
        row=dict(report(3,100),available_at_dt=pd.Timestamp("2024-10-01"),T01_hasilat_ceyrek=100)
        self.assertTrue(math.isnan(ia.real_value(row,ia.TARGETS["T01"],pd.Timestamp("2024-10-02"),levels)))
        self.assertAlmostEqual(ia.real_value(row,ia.TARGETS["T01"],pd.Timestamp("2024-11-01"),levels),10000/2526.16)

    def test_negative_and_zero_targets(self):
        for code in ("T07","T14"):
            for amount in (-170,0,205):
                self.assertAlmostEqual(ia.to_tl(code,amount/120,120),amount)
        self.assertAlmostEqual(ia.to_tl("T11",math.log(220/120),120),220)

    def test_actual_comparatives_remain_separate(self):
        from compare_tms29 import compare
        result = compare().set_index(["ticker","target"])
        a = result.loc[("ASELS","T01")]
        self.assertEqual(a.original_tl,13999863000)
        self.assertEqual(a.comparative_tl,17125778000)
        self.assertGreater(a.comparative_at,a.original_at)
        z = result.loc[("ZOREN","T07")]
        self.assertGreater(z.original_tl,0)
        self.assertLess(z.comparative_tl,0)

    def test_download_diagnostics(self):
        import socket
        from urllib.error import URLError
        from unittest.mock import patch
        import download_data
        with patch.dict("os.environ", {"CODEX_SANDBOX_NETWORK_DISABLED":"1"}):
            with self.assertRaisesRegex(SystemExit,"ağ kapalı"):
                download_data.require_network()
        with patch("download_data.urlopen",side_effect=URLError(socket.gaierror(8,"unresolved"))):
            self.assertEqual(download_data.diagnose("https://example.com"),("DNS hatası: [Errno 8] unresolved",False))

    def test_archive_resume_and_backoff(self):
        import fetch_kap_financials_2010_2020 as fetch
        from unittest.mock import patch
        self.assertEqual(fetch.retry_delay(0,"120"),125)
        self.assertGreater(fetch.retry_delay(2,None),fetch.retry_delay(1,None))
        with patch.object(fetch,"kap_get_with_retry",side_effect=AssertionError("duplicate download")):
            fetch.download_all_quarters(2023,2023,3)

    def test_scaler_fit_on_training_only(self):
        from evaluate_transformations import design
        train = pd.DataFrame(dict(x=[10.,20.,30.],blank=[None]*3))
        test = pd.DataFrame(dict(x=[None,1e6],blank=[1.,2.]))
        x, z = design(train,test,["x","blank"])
        self.assertEqual(x.shape,(3,1))
        self.assertEqual(z[0,0],0)
        self.assertGreater(z[1,0],10000)
