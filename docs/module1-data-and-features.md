# Module 1: data cleaning and churn features

Two steps that everything else depends on: turn 1,067,371 raw rows into clean
sales, then turn those sales into one row per customer that a model can learn
from without seeing the future. Exact rules and counts are in the
[data contract](data-contract.md).

## Run it

```bash
python scripts/download_data.py
python -m insightos.cleaning --input data/raw/online_retail_II.xlsx
python -m insightos.features
```

Outputs go to `data/processed/` (git-ignored). Counts go to
`reports/cleaning_report.json` and `reports/churn_snapshots_report.json`.

## Part 1: cleaning (`src/insightos/cleaning.py`)

**Every row lands in exactly one bucket.** The rules run in a fixed order, and
the code stops with an error if the buckets do not add up to the input.

| Order | Bucket | Rows |
| --- | --- | --- |
| 1 | Exact duplicate of an earlier row | 34,335 |
| 2 | Cancellation (invoice starts with `C`) | 19,104 |
| 3 | Fee or admin line, such as postage | 4,511 |
| 4 | Quantity or price of zero or less | 5,987 |
| 5 | Sale | 1,003,434 |

**Why the order matters.** Cancellations have negative quantities. If the
quantity rule ran first, they would be thrown out as bad rows instead of being
kept as cancellations, which later steps use.

**Rows with no Customer ID stay in sales.** They are 226,838 real sales, so
removing them would understate revenue. The customer models skip them.

**Fee codes were checked by hand.** `PADS` looks like an admin code but is a
real product, so it is kept.

## Part 2: churn features (`src/insightos/features.py`)

The dataset has no churn column, so churn is defined here: **no purchase in the
90 days after a cutoff date.**

```
        features: only sales before the cutoff      label: the next 90 days
   |-------------------------------------------->|--------------------------|
 first sale                                    cutoff                 cutoff + 90
```

**Five snapshots.** The same calculation is repeated at five cutoffs, 90 days
apart. The first four are for training and the last is the test.

| Cutoff | Customers | Churned |
| --- | --- | --- |
| 2010-09-15 | 3,374 | 42.5% |
| 2010-12-14 | 4,295 | 69.8% |
| 2011-03-14 | 4,583 | 64.8% |
| 2011-06-12 | 4,951 | 67.7% |
| 2011-09-10 (test) | 5,256 | 56.5% |

The rate moves with the season, which is why a simple baseline is always
reported beside the model.

**The 11 features** cover how recently, how often and how much a customer buys,
how long they have been a customer, the last 90 days, product variety,
cancelled invoices and whether they are in the UK.

**One gap is left empty on purpose.** A customer with one order has no "average
days between orders". It is filled in later, inside the model pipeline, using
training data only.

## Tests that protect this

| Test | What it proves |
| --- | --- |
| `test_every_row_lands_in_exactly_one_bucket` | No row is lost or counted twice |
| `test_missing_customer_id_is_kept_as_sale` | Revenue without an ID is kept |
| `test_future_data_never_changes_features` | Changing sales after the cutoff changes no feature |
| `test_unobserved_label_window_raises` | A cutoff without 90 days of data after it is refused |

## Limits

- A sale that was later cancelled still counts in the features. Customer 12346
  looks valuable mainly because of a £77,184 order cancelled 16 minutes later.
- The same customer appears in several snapshots, so the training rows are not
  independent of each other.
- 90 days is a choice. A shop with rarer purchases would need a longer window.
- Totals such as spend and tenure grow as the history gets longer. See
  [drift monitoring](module5-drift.md).

## Interview points

- **How did you get a churn label?** By defining one: no purchase in the 90 days
  after a cutoff.
- **How do you know nothing leaks from the future?** Features use only sales
  before the cutoff, and a test changes the future data and checks that no
  feature moves.
- **Why not a random train/test split?** The model would learn from later dates
  and be tested on earlier ones, which cannot happen in real use.
- **Why keep rows with no Customer ID?** They are revenue, even though they
  cannot be tied to a person.
