import unittest

from scripts import collect


class CollectTests(unittest.TestCase):
    def test_cpi_bases_not_confused(self):
        tables = [[
            ["Analogiczny miesiąc poprzedniego roku = 100"],
            [2024] + ["105,0"] * 12,
            [2025] + ["103,1"] * 12,
            ["Poprzedni miesiąc = 100"],
            [2024] + ["100,3"] * 12,
            [2025] + ["99,8"] * 12,
            ["Grudzień poprzedniego roku = 100"],
            [2025] + ["110,0"] * 12,
        ]]
        periods, values = collect.parse_cpi(tables)
        self.assertEqual(len(periods), 24)
        self.assertEqual(values["yoy"]["2025-12"], 3.1)
        self.assertEqual(values["mom"]["2025-12"], -0.2)

    def test_unemployment_footnote(self):
        tables = [[["rok/miesiąc", "styczeń", "luty", "marzec",
                    "kwiecień", "maj", "czerwiec", "lipiec", "sierpień",
                    "wrzesień", "październik", "listopad", "grudzień"],
                   [2024] + ["5,1*"] * 12, [2025] + ["5,8"] * 12]]
        records = collect.parse_unemployment(tables)
        self.assertEqual(records["2024-01"], 5.1)
        self.assertEqual(records["2025-12"], 5.8)

    def test_median_not_average(self):
        text = ("Przeciętne wynagrodzenie wyniosło 9100 zł. "
                "Mediana wynagrodzeń w gospodarce narodowej w czerwcu 2026 r. "
                "wyniosła 7 574,76 zł.")
        self.assertEqual(collect.median_from_text(text, "2026-06"), 7574.76)
        with self.assertRaises(ValueError):
            collect.median_from_text(text, "2026-05")

    def test_month_comparison(self):
        self.assertEqual(collect.previous("2026-01"), "2025-12")
        self.assertEqual(collect.previous("2026-01", 12), "2025-01")
        self.assertIsNone(collect.change([{"period":"2026-01","value":3}], "value", 1))
        self.assertEqual(collect.change([{"period":"2025-12","value":4},
                                         {"period":"2026-01","value":3.1}], "value", 1), -0.9)



    def test_statutory_minimum_wage_periods(self):
        from datetime import date
        from unittest.mock import patch
        with patch.object(collect, "TODAY", date(2026, 12, 3)):
            by_period = {r["period"]: r["minimum_gross_pln"] for r in collect.minimum_wage_rows()}
        self.assertEqual(by_period["2024-06"], 4242)
        self.assertEqual(by_period["2024-07"], 4300)
        self.assertEqual(by_period["2025-06"], 4666)
        self.assertEqual(by_period["2026-06"], 4806)
        self.assertNotIn("2027-01", by_period)
        with patch.object(collect, "TODAY", date(2027, 1, 1)):
            self.assertEqual(collect.minimum_wage_rows()[-1]["minimum_gross_pln"], 4950)
        with patch.object(collect, "TODAY", date(2028, 1, 1)):
            with self.assertRaises(ValueError):
                collect.minimum_wage_rows()

    def test_wage_relation_matches_period(self):
        from unittest.mock import patch
        data = {
            "median_wage.json": [{"period": "2026-06", "median_gross_pln": 7574.76, "source": "GUS"}],
            "minimum_wage.json": [
                {"period": "2026-06", "minimum_gross_pln": 4806, "source": "law"},
                {"period": "2027-01", "minimum_gross_pln": 4950, "source": "law"}
            ]
        }
        with patch.object(collect, "read_json", side_effect=lambda path, default: data[path.name]):
            row, = collect.wage_relation_rows()
        self.assertEqual(row["minimum_gross_pln"], 4806)
        self.assertAlmostEqual(row["median_to_minimum_pct"], 157.61, places=2)
        self.assertEqual(row["difference_pln"], 2768.76)



    def test_eia_brent_week_dates_and_missing_values(self):
        from datetime import date
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        sample = "<table><tr><td>2025 Dec-29 to Jan- 2</td><td>63.10</td><td>62.30</td><td>61.35</td><td></td><td>61.98</td></tr><tr><td>2026 Nov-30 to Dec- 4</td><td>99.13</td><td>98.28</td><td></td><td>NA</td><td>101.00</td></tr></table>"
        with patch.object(collect,"TODAY",date(2026,12,3)):
            rows = collect.parse_eia_brent(BeautifulSoup(sample,"html.parser"))
        self.assertEqual([r["period"] for r in rows],["2025-12-29","2025-12-30","2025-12-31","2026-01-02","2026-11-30","2026-12-01"])
        self.assertEqual(rows[-1]["usd_per_barrel"],98.28)

if __name__ == "__main__":
    unittest.main()
