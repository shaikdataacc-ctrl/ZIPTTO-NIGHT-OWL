# Zippto Night Owl dataset (v1.1)

India AI Open, Round 2, Data Analyst (Build).

- `orders.csv`: about 340,000 raw order rows over 16 weeks (from 3 August 2026), with promo codes, delivery fees, promised and delivered minutes, refunds (negative rows, status REFUNDED) and real-world mess: duplicates, city spellings, UTC and IST timestamps mixed (`source_system`), test orders.
- `customers.csv`, `stores.csv`, `riders.csv`: dimensions.
- `experiment_assignment.csv`: each customer's group (`free_delivery` or `control`) for the night free-delivery experiment.
- `cost_sheet.json`, `cost_rider_by_hour.csv`: margin, packaging, night store and rider costs.
- `questions.md`: the 12 business questions and the definitions to use.

v1.1 adds `questions.md` and this README. The data files are unchanged from v1.

## Run the analysis

From this folder in the VS Code terminal, run:

```powershell
python .\cost_analysis.py
```

The script uses Python and Pandas, reads the supplied CSV and JSON files, and
creates or refreshes:

- `zippto_final_answers.csv` — one row for each of the 12 questions, with the
  calculation result, interpretation, and calculation rule.
- `cleaned_delivered_orders.csv` — deduplicated, non-test delivered orders with
  standardized cities and IST timestamps.
- `project_summary.md` — methodology, findings, data checks, and conclusion.

The original input files are read-only to the analysis; they are not overwritten.
Cleaning rules and metric definitions follow `questions.md` and the cost inputs.
