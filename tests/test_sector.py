import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX

sector = load("tools/sector", "sector")

CSV_FIXTURE = os.path.join(FIX, "india-sector", "ind_nifty500list-2026-12-18.csv")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sector.main(argv)
    return code, out.getvalue(), err.getvalue()


class ParseSectorList(unittest.TestCase):
    def test_real_fixture_has_500_symbols_and_the_known_sectors(self):
        with open(CSV_FIXTURE, encoding="utf-8") as fh:
            m = sector.parse_sector_list(fh.read())
        self.assertEqual(len(m), 500)
        self.assertEqual(m["RELIANCE"], "Oil Gas & Consumable Fuels")
        self.assertEqual(m["ONGC"], "Oil Gas & Consumable Fuels")
        self.assertEqual(m["INFY"], "Information Technology")
        self.assertEqual(m["TCS"], "Information Technology")
        self.assertNotIn("NOTASYMBOL", m)

    def test_wrong_shape_raises(self):
        with self.assertRaises(sector.SectorError):
            sector.parse_sector_list("Foo,Bar\n1,2\n")

    def test_blank_symbol_or_sector_is_skipped(self):
        text = "Company Name,Industry,Symbol,Series,ISIN Code\nX,,ABC,EQ,X\nY,Services,,EQ,Y\n"
        self.assertEqual(sector.parse_sector_list(text), {})


class BuildMap(unittest.TestCase):
    def test_offline_build_matches_the_fixture(self):
        report = sector.build_map(offline=CSV_FIXTURE, now=__import__("datetime").date(2026, 12, 18))
        self.assertEqual(report["fetched"], "2026-12-18")
        self.assertEqual(report["symbols"], 500)
        self.assertEqual(report["map"]["RELIANCE"], "Oil Gas & Consumable Fuels")
        self.assertIn("ind_nifty500list.csv", report["source"])


class LoadMap(unittest.TestCase):
    def test_missing_file_is_none(self):
        self.assertIsNone(sector.load_map("/no/such/file.json"))

    def test_round_trip_upper_cases_symbols(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sector_map.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"map": {"reliance": "Oil Gas & Consumable Fuels"}}, fh)
            self.assertEqual(sector.load_map(p), {"RELIANCE": "Oil Gas & Consumable Fuels"})

    def test_bad_json_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sector_map.json")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("not json")
            self.assertIsNone(sector.load_map(p))

    def test_no_map_key_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sector_map.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"fetched": "2026-12-18"}, fh)
            self.assertIsNone(sector.load_map(p))


class LoadPortfolioSymbols(unittest.TestCase):
    def test_missing_file_is_empty(self):
        self.assertEqual(sector.load_portfolio_symbols("/no/such/file.json"), {})

    def test_shares_field(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "portfolio.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"cash": 1000.0, "positions": [{"ticker": "reliance", "shares": 10}]}, fh)
            self.assertEqual(sector.load_portfolio_symbols(p), {"RELIANCE": 10.0})

    def test_lots_are_summed_when_shares_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "portfolio.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"positions": [{"ticker": "TCS",
                                           "lots": [{"shares": 5}, {"shares": 3}]}]}, fh)
            self.assertEqual(sector.load_portfolio_symbols(p), {"TCS": 8.0})

    def test_zero_or_negative_shares_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "portfolio.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"positions": [{"ticker": "TCS", "shares": 0},
                                          {"ticker": "INFY", "shares": -5}]}, fh)
            self.assertEqual(sector.load_portfolio_symbols(p), {})


class Concentration(unittest.TestCase):
    MAP = {"RELIANCE": "Oil Gas & Consumable Fuels", "ONGC": "Oil Gas & Consumable Fuels",
           "IOC": "Oil Gas & Consumable Fuels", "INFY": "Information Technology"}

    def test_no_map_never_blocks(self):
        res = sector.concentration(None, {"RELIANCE": 10}, "IOC", 2)
        self.assertEqual(res, {"sector": None, "reason": "no sector map", "mates": [], "at_cap": False})

    def test_symbol_outside_the_map(self):
        res = sector.concentration(self.MAP, {}, "WIPRO", 2)
        self.assertIsNone(res["sector"])
        self.assertIn("outside the NIFTY 500", res["reason"])
        self.assertFalse(res["at_cap"])

    def test_under_the_cap(self):
        res = sector.concentration(self.MAP, {"RELIANCE": 10}, "IOC", 2)
        self.assertEqual(res["sector"], "Oil Gas & Consumable Fuels")
        self.assertEqual(res["mates"], ["RELIANCE"])
        self.assertFalse(res["at_cap"])

    def test_at_the_cap(self):
        res = sector.concentration(self.MAP, {"RELIANCE": 10, "ONGC": 5}, "IOC", 2)
        self.assertEqual(res["mates"], ["ONGC", "RELIANCE"])
        self.assertTrue(res["at_cap"])

    def test_candidate_already_held_is_excluded_from_its_own_mates(self):
        res = sector.concentration(self.MAP, {"RELIANCE": 10, "ONGC": 5}, "RELIANCE", 2)
        self.assertEqual(res["mates"], ["ONGC"])
        self.assertFalse(res["at_cap"])

    def test_zero_cap_never_blocks(self):
        res = sector.concentration(self.MAP, {"RELIANCE": 10, "ONGC": 5}, "IOC", 0)
        self.assertFalse(res["at_cap"])


class Cli(unittest.TestCase):
    def test_build_offline_and_write(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "sector_map.json")
            code, text, err = run(["build", "--offline", CSV_FIXTURE, "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("500 symbols across 20 sectors", text)
            self.assertIn("Information Technology", text)
            self.assertIn("Wrote %s." % out, text)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(doc["symbols"], 500)
            self.assertEqual(doc["map"]["INFY"], "Information Technology")

    def test_check_under_the_cap(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "sector_map.json")
            run(["build", "--offline", CSV_FIXTURE, "--write", m])
            pf = os.path.join(d, "portfolio.json")
            with open(pf, "w", encoding="utf-8") as fh:
                json.dump({"positions": [{"ticker": "RELIANCE", "shares": 10}]}, fh)
            code, text, err = run(["check", "--symbol", "ongc", "--map", m, "--portfolio", pf])
            self.assertEqual(code, 0)
            self.assertIn("ONGC: Oil Gas & Consumable Fuels", text)
            self.assertIn("Already holding 1 position(s)", text)
            self.assertIn("under the cap (2 of 2)", text)

    def test_check_at_the_cap(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "sector_map.json")
            run(["build", "--offline", CSV_FIXTURE, "--write", m])
            pf = os.path.join(d, "portfolio.json")
            with open(pf, "w", encoding="utf-8") as fh:
                json.dump({"positions": [{"ticker": "RELIANCE", "shares": 10},
                                          {"ticker": "ONGC", "shares": 5}]}, fh)
            code, text, err = run(["check", "--symbol", "IOC", "--map", m, "--portfolio", pf])
            self.assertEqual(code, 0)
            self.assertIn("AT OR OVER the cap (3 of 2)", text)

    def test_check_symbol_outside_the_map(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "sector_map.json")
            run(["build", "--offline", CSV_FIXTURE, "--write", m])
            none = os.path.join(d, "none.json")
            code, text, err = run(["check", "--symbol", "NOTASYMBOL", "--map", m, "--portfolio", none])
            self.assertEqual(code, 0)
            self.assertIn("not in the sector map", text)
            self.assertIn("Sector concentration not checked", text)

    def test_check_with_no_map_at_all(self):
        with tempfile.TemporaryDirectory() as d:
            none = os.path.join(d, "none.json")
            code, text, err = run(["check", "--symbol", "RELIANCE", "--map", none, "--portfolio", none])
            self.assertEqual(code, 0)
            self.assertIn("no sector map", text)


if __name__ == "__main__":
    unittest.main()
