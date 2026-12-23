"""Stock monitoring and reorder alerts for a fictional distributor (synthetic data).

Reads month-end stock and sales lines, validates them, works out which branch/product
lines will run out inside the supplier lead time, and writes an action list, an HTML
digest and an unsent email. Standard library only.
"""
import argparse, csv, datetime as dt, html, json, logging, math, statistics, sys
from collections import defaultdict
from email.message import EmailMessage
from pathlib import Path

LOG = logging.getLogger("stock_alerts")

SCHEMA = {
    "dim_branch.csv": ["branch_id", "branch"],
    "dim_product.csv": ["product_id", "sku", "product_name", "category", "supplier",
                        "unit_cost", "reorder_level", "lead_time_days"],
    "fact_stock_snapshot.csv": ["snapshot_date", "branch_id", "product_id", "units_on_hand"],
    "fact_sales.csv": ["order_date", "branch_id", "product_id", "quantity"],
}


class InputError(Exception):
    """The run cannot produce trustworthy results."""


def read_table(folder, name):
    path = Path(folder) / name
    if not path.is_file():
        raise InputError(f"missing input file: {path}")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in SCHEMA[name] if c not in (reader.fieldnames or [])]
        if missing:
            raise InputError(f"{name}: missing column(s) {', '.join(missing)}")
        rows = list(reader)
    if not rows:
        raise InputError(f"{name}: no data rows")
    return rows


def whole_number(text):
    value = int(text)
    if value < 0:
        raise ValueError("negative")
    return value


def load(folder, max_reject_share=0.01):
    """Return clean data plus the rejected rows. Too many rejects stops the run."""
    rejects = []

    def reject(table, line, reason):
        rejects.append({"table": table, "line": line, "reason": reason})

    branches = {r["branch_id"]: r["branch"] for r in read_table(folder, "dim_branch.csv")}
    products = {}
    for line, r in enumerate(read_table(folder, "dim_product.csv"), 2):
        try:
            products[r["product_id"]] = dict(
                r, unit_cost=float(r["unit_cost"]), reorder_level=whole_number(r["reorder_level"]),
                lead_time_days=whole_number(r["lead_time_days"]))
        except (ValueError, TypeError) as error:
            reject("dim_product", line, f"bad number: {error}")

    def keys_ok(table, line, r):
        if r["branch_id"] not in branches:
            reject(table, line, f"unknown branch_id {r['branch_id']!r}")
        elif r["product_id"] not in products:
            reject(table, line, f"unknown product_id {r['product_id']!r}")
        else:
            return True
        return False

    stock, seen = {}, set()
    stock_rows = read_table(folder, "fact_stock_snapshot.csv")
    for line, r in enumerate(stock_rows, 2):
        if not keys_ok("fact_stock_snapshot", line, r):
            continue
        try:
            date = dt.date.fromisoformat(r["snapshot_date"])
            units = whole_number(r["units_on_hand"])
        except (ValueError, TypeError) as error:
            reject("fact_stock_snapshot", line, f"bad value: {error}")
            continue
        key = (date, r["branch_id"], r["product_id"])
        if key in seen:
            reject("fact_stock_snapshot", line, "duplicate snapshot row")
            continue
        seen.add(key)
        stock[key] = units

    sales = []
    sales_rows = read_table(folder, "fact_sales.csv")
    for line, r in enumerate(sales_rows, 2):
        if not keys_ok("fact_sales", line, r):
            continue
        try:
            sales.append((dt.date.fromisoformat(r["order_date"]), r["branch_id"],
                          r["product_id"], whole_number(r["quantity"])))
        except (ValueError, TypeError) as error:
            reject("fact_sales", line, f"bad value: {error}")

    total = len(stock_rows) + len(sales_rows)
    if len(rejects) > total * max_reject_share:
        raise InputError(f"{len(rejects)} of {total} rows rejected, above the "
                         f"{max_reject_share:.0%} limit. First: {rejects[0]}")
    if not stock or not sales:
        raise InputError("no usable stock or sales rows")
    return branches, products, stock, sales, rejects


def analyse(branches, products, stock, sales, window_days=90, service_z=1.65,
            cover_days=30, surplus_days=180):
    """One result per branch/product in the latest snapshot."""
    as_of = max(d for d, _, _ in stock)
    start = as_of - dt.timedelta(days=window_days - 1)
    daily = defaultdict(lambda: defaultdict(int))
    for date, branch, product, qty in sales:
        if start <= date <= as_of:
            daily[(branch, product)][date] += qty

    lines = []
    for (date, branch, product), on_hand in stock.items():
        if date != as_of:
            continue
        item = products[product]
        series = daily.get((branch, product), {})
        values = list(series.values()) + [0] * (window_days - len(series))
        rate = sum(values) / window_days
        lead = item["lead_time_days"]
        safety = service_z * statistics.pstdev(values) * math.sqrt(lead)
        reorder_point = math.ceil(rate * lead + safety)
        cover = on_hand / rate if rate else None
        lines.append(dict(
            branch_id=branch, branch=branches[branch], product_id=product, sku=item["sku"],
            product=item["product_name"], supplier=item["supplier"], on_hand=on_hand,
            daily_demand=round(rate, 2), lead_time_days=lead, reorder_point=reorder_point,
            days_of_cover=None if cover is None else round(cover, 1), unit_cost=item["unit_cost"],
            target=math.ceil(rate * (lead + cover_days) + safety), rate=rate,
            status="ok", transfer_from="", transfer_qty=0, order_qty=0))

    # Stock a branch can give away: anything above `surplus_days` of its own demand.
    spare = defaultdict(list)
    for x in lines:
        keep = math.ceil(max(x["rate"] * surplus_days, x["reorder_point"]))
        if x["rate"] and x["on_hand"] > keep:
            spare[x["product_id"]].append([x["on_hand"] - keep, x["branch"]])

    at_risk = [x for x in lines if x["rate"] and x["on_hand"] <= x["reorder_point"]]
    at_risk.sort(key=lambda x: (x["days_of_cover"] - x["lead_time_days"], x["sku"], x["branch"]))
    for x in at_risk:  # most urgent first, so it gets first call on spare stock
        x["status"] = "urgent" if x["days_of_cover"] < x["lead_time_days"] else "reorder"
        need = x["target"] - x["on_hand"]
        donors = sorted(spare.get(x["product_id"], []), reverse=True)
        if donors and need > 0:
            moved = min(need, donors[0][0])
            donors[0][0] -= moved
            x["transfer_from"], x["transfer_qty"] = donors[0][1], moved
            need -= moved
        x["order_qty"] = max(need, 0)
    for x in lines:
        x["order_value"] = round(x["order_qty"] * x["unit_cost"], 2)
        x["transfer_value"] = round(x["transfer_qty"] * x["unit_cost"], 2)
    return as_of, lines, at_risk


def compare(previous, at_risk):
    """Label each alert new or ongoing, and list what cleared since the last run."""
    current = {f"{x['branch_id']}:{x['product_id']}": x for x in at_risk}
    for key, x in current.items():
        x["change"] = "ongoing" if key in previous else "new"
    return current, sorted(k for k in previous if k not in current)


FIELDS = ["status", "change", "branch", "sku", "product", "supplier", "on_hand", "daily_demand",
          "days_of_cover", "lead_time_days", "reorder_point", "transfer_from", "transfer_qty",
          "order_qty", "order_value"]


def render(as_of, at_risk, resolved, rejects):
    esc = lambda v: html.escape(str(v))
    urgent = sum(x["status"] == "urgent" for x in at_risk)
    buy = sum(x["order_value"] for x in at_risk)
    moved = sum(x["transfer_value"] for x in at_risk)
    head = ["Status", "Branch", "Product", "On hand", "Days left", "Lead time", "Move in", "Order"]
    body = "".join(
        f"<tr class='{x['status']}'><td>{x['status'].title()}{' (new)' if x['change'] == 'new' else ''}</td>"
        f"<td>{esc(x['branch'])}</td><td>{esc(x['product'])} <small>{esc(x['sku'])}</small></td>"
        f"<td>{x['on_hand']}</td><td>{x['days_of_cover']}</td><td>{x['lead_time_days']}</td>"
        f"<td>{(str(x['transfer_qty']) + ' from ' + esc(x['transfer_from'])) if x['transfer_qty'] else ''}</td>"
        f"<td>{x['order_qty'] or ''}</td></tr>" for x in at_risk)
    return f"""<!doctype html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Stock actions, {as_of}</title>
<style>body{{font:15px/1.45 system-ui,sans-serif;color:#17242b;margin:2rem auto;max-width:70rem;padding:0 1rem}}
h1{{font-size:1.7rem;margin:0 0 .3rem}}.note{{color:#4c5b63}}.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;margin-top:1.2rem}}th,td{{text-align:left;padding:.45rem .7rem;border-bottom:1px solid #d5dcdf}}
td:nth-child(n+4):nth-child(-n+6),td:last-child{{font-variant-numeric:tabular-nums}}
.urgent td:first-child{{color:#a1271b;font-weight:700}}small{{color:#4c5b63}}</style></head><body><main>
<h1>Stock actions for {as_of:%d %B %Y}</h1>
<p>{len(at_risk)} lines need action, {urgent} of them would run out before a new delivery arrives.
Suggested purchases: EUR {buy:,.0f}. Stock that can be moved between branches instead: EUR {moved:,.0f} at cost.</p>
<p class="note">Synthetic data for a fictional company. {len(resolved)} alert(s) cleared since the last run. {len(rejects)} input row(s) rejected.</p>
<div class="scroll" tabindex="0" role="region" aria-label="Table"><table><thead><tr>{''.join(f'<th>{h}</th>' for h in head)}</tr></thead><tbody>{body or '<tr><td colspan=8>Nothing needs ordering.</td></tr>'}</tbody></table></div>
</main></body></html>"""


def write_outputs(out, as_of, at_risk, resolved, rejects, recipient):
    out.mkdir(parents=True, exist_ok=True)
    with (out / "reorder_actions.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(at_risk)
    with (out / "rejected_rows.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, ["table", "line", "reason"])
        writer.writeheader()
        writer.writerows(rejects)
    page = render(as_of, at_risk, resolved, rejects)
    (out / "digest.html").write_text(page, encoding="utf-8")
    urgent = [x for x in at_risk if x["status"] == "urgent"]
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = f"Stock actions {as_of}: {len(urgent)} urgent, {len(at_risk)} in total"
    message.set_content("\n".join(
        [f"{len(urgent)} lines would run out before delivery. The ten most urgent:", ""]
        + [f"- {x['branch']}: {x['product']} ({x['sku']}), {x['days_of_cover']} days left, "
           f"lead time {x['lead_time_days']} days" for x in urgent[:10]]
        + ["", "The full list is attached. This file was generated and has not been sent."]))
    message.add_attachment(page, subtype="html", filename="digest.html")
    (out / "alert_email.eml").write_bytes(bytes(message))


def run(data, out, max_age_days=None, today=None, recipient="buyer@example.com"):
    branches, products, stock, sales, rejects = load(data)
    as_of, _, at_risk = analyse(branches, products, stock, sales)
    if max_age_days is not None:
        age = ((today or dt.date.today()) - as_of).days
        if age > max_age_days:
            raise InputError(f"stock snapshot is {age} days old (limit {max_age_days})")
    state_path = out / "state.json"
    previous = {}
    if state_path.exists():
        try:
            previous = json.loads(state_path.read_text(encoding="utf-8"))["open"]
        except (ValueError, KeyError, TypeError):
            LOG.warning("state.json is unreadable, treating every alert as new")
    current, resolved = compare(previous, at_risk)
    write_outputs(out, as_of, at_risk, resolved, rejects, recipient)
    state_path.write_text(json.dumps({"as_of": as_of.isoformat(),
                                      "open": {k: x["status"] for k, x in current.items()}}), encoding="utf-8")
    LOG.info("as of %s: %d alerts, %d resolved, %d rows rejected", as_of, len(at_risk), len(resolved), len(rejects))
    return as_of, at_risk, resolved, rejects


def main(argv=None):
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=root / "data")
    parser.add_argument("--out", type=Path, default=root / "output")
    parser.add_argument("--max-age-days", type=int, help="fail if the latest snapshot is older than this")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run(args.data, args.out, args.max_age_days)
    except InputError as error:
        LOG.error("%s", error)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
