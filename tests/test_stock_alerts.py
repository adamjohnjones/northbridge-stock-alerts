import csv, datetime as dt, shutil, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import stock_alerts as sa

AS_OF = dt.date(2026, 1, 31)


def product(lead=10, cost=2.0):
    return dict(sku="S1", product_name="Item", supplier="X", category="C",
                unit_cost=cost, reorder_level=10, lead_time_days=lead)


def steady(branch, per_day):
    return [(AS_OF - dt.timedelta(days=i), branch, "p", per_day) for i in range(90)]


class Rules(unittest.TestCase):
    def run_case(self, stock, sales):
        _, lines, at_risk = sa.analyse({"a": "A", "b": "B"}, {"p": product()},
                                       {(AS_OF, br, "p"): n for br, n in stock.items()}, sales)
        return {x["branch"]: x for x in lines}, at_risk

    def test_steady_demand_has_no_safety_stock(self):
        lines, _ = self.run_case({"a": 100}, steady("a", 4))
        self.assertEqual(lines["A"]["reorder_point"], 40)
        self.assertEqual(lines["A"]["status"], "ok")

    def test_urgent_when_cover_is_shorter_than_lead_time(self):
        lines, _ = self.run_case({"a": 20}, steady("a", 4))
        self.assertEqual(lines["A"]["status"], "urgent")
        self.assertEqual(lines["A"]["order_qty"], 4 * 40 - 20)

    def test_spare_stock_is_moved_before_buying(self):
        lines, _ = self.run_case({"a": 20, "b": 1000}, steady("a", 4) + steady("b", 1))
        self.assertEqual((lines["A"]["transfer_from"], lines["A"]["transfer_qty"]), ("B", 140))
        self.assertEqual(lines["A"]["order_qty"], 0)

    def test_no_demand_never_alerts(self):
        _, at_risk = self.run_case({"a": 0}, steady("b", 1))
        self.assertEqual(at_risk, [])


class BadInput(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for name in sa.SCHEMA:
            shutil.copy(ROOT / "data" / name, self.tmp / name)

    def append(self, name, row):
        with (self.tmp / name).open("a", newline="") as handle:
            csv.writer(handle).writerow(row)

    def test_bad_row_is_rejected_and_reported(self):
        self.append("fact_sales.csv", ["SO-x", "2026-11-30", 1, 1, "r", 1, -5, 1, 0, 1, 1, 1])
        rejects = sa.load(self.tmp)[4]
        self.assertEqual(len(rejects), 1)
        self.assertIn("negative", rejects[0]["reason"])

    def test_duplicate_snapshot_is_rejected(self):
        first = (self.tmp / "fact_stock_snapshot.csv").read_text().splitlines()[1].split(",")
        self.append("fact_stock_snapshot.csv", first)
        self.assertEqual(sa.load(self.tmp)[4][0]["reason"], "duplicate snapshot row")

    def test_missing_column_stops_the_run(self):
        (self.tmp / "dim_branch.csv").write_text("id,name\n1,x\n")
        with self.assertRaises(sa.InputError):
            sa.load(self.tmp)

    def test_mostly_broken_file_stops_the_run(self):
        (self.tmp / "fact_sales.csv").write_text("order_date,branch_id,product_id,quantity\n" + "x,1,1,1\n" * 5000)
        with self.assertRaises(sa.InputError):
            sa.load(self.tmp)

    def test_stale_data_stops_the_run(self):
        with self.assertRaises(sa.InputError):
            sa.run(self.tmp, self.tmp / "out", max_age_days=7, today=dt.date(2027, 6, 1))


class EndToEnd(unittest.TestCase):
    def test_second_run_reports_alerts_as_ongoing(self):
        with tempfile.TemporaryDirectory() as out:
            _, first, _, _ = sa.run(ROOT / "data", Path(out))
            _, second, resolved, _ = sa.run(ROOT / "data", Path(out))
            self.assertTrue(first)
            self.assertEqual({x["change"] for x in second}, {"ongoing"})
            self.assertEqual(resolved, [])
            self.assertTrue((Path(out) / "alert_email.eml").stat().st_size)


if __name__ == "__main__":
    unittest.main()
