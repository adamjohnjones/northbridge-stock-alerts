# Stock monitoring and reorder alerts

[![tests](https://github.com/adamjohnjones/northbridge-stock-alerts/actions/workflows/tests.yml/badge.svg)](https://github.com/adamjohnjones/northbridge-stock-alerts/actions/workflows/tests.yml)

Finds the lines that will run out before the supplier can deliver, and says whether to move stock from another branch or buy more. Built for **Northbridge Health Supply, a fictional distributor. All data is synthetic.**

![Stock actions digest](docs/digest.png)

## The problem
A fixed reorder level per product ignores how fast each branch actually sells and how long each supplier takes. Some branches run out while others hold months of the same item.

## How it works
```
CSV exports -> validation -> demand, safety stock, reorder point -> transfer or buy -> CSV, HTML digest, unsent email
                   |                                                                        |
             rejected_rows.csv                                              state.json (new / ongoing / cleared)
```
For each branch and product in the latest month-end snapshot:

- daily demand is the last 90 days of sales divided by 90;
- reorder point is demand x lead time, plus `1.65 x daily deviation x sqrt(lead time)` safety stock;
- **urgent** means stock runs out inside the lead time; **reorder** means it is at or below the reorder point;
- a branch holding more than 180 days of its own demand offers the excess before anything is bought.

## Run it
Python 3.10 or later, no other packages.
```
python src/stock_alerts.py
python -m unittest discover -s tests
```
Results go to `output/`. To run daily, point cron or Windows Task Scheduler at the first command with `--max-age-days 40`, so old data fails loudly (exit code 2). The email is written as `alert_email.eml` and is never sent.

The data is already in `data/`. `python generate_demo_data.py`, run inside that folder, recreates it from a fixed seed.

## Errors and data quality
Missing files or columns stop the run. Bad values, unknown ids and duplicate snapshots are set aside in `rejected_rows.csv`; above 1% of rows the run stops.

## Result on the sample data
57 lines need action, 15 urgently. 21 of them can be covered wholly or partly by moving stock. These figures are **illustrative**: they describe invented data, not a measured saving.

## Limitations
- Month-end snapshots are generated separately from sales, so stock does not roll forward between them.
- Averages ignore seasonality, promotions and open purchase orders.
- Transfer time and cost are not modelled, and only the largest donor branch is used for each line.
- The 1.65 factor assumes roughly normal demand; slow, lumpy lines break that.
