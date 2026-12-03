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


if __name__ == "__main__":
    unittest.main()
