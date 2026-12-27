# Zippto Night Owl – India AI Open Round 2

## Project introduction

This analysis evaluates delivered-order performance, customer behavior, refunds, unit economics, and the free-delivery experiment for Zippto's night-service launch. The source data covers the 16-week order period and includes the customer, store, rider, experiment, and cost inputs supplied with the project.

## Methodology

- Read the original CSV and JSON files without modifying them. All outputs are written next to this script.
- Removed repeat rows by `order_id` after verifying repeated IDs had consistent customer, store, rider, status, test flag, amounts, delivery measures, normalized city, and IST timestamp to the minute. The first copy is retained after those checks.
- Excluded test orders and retained delivered orders for order-based metrics. The cleaned-delivered CSV retains the source timestamp and adds a timezone-aware `created_at_ist`, standardized city, local hour, date, and period.
- Standardized observed aliases (`Bangalore`/`BLR`, `Bombay`, `Gurgaon`, `Hyd`) and case/whitespace variants to Bengaluru, Mumbai, Gurugram, and Hyderabad.
- Parsed `app` clock strings as IST. Parsed `legacy_pos` timestamps as UTC and converted them to IST. Night is 00:00 inclusive to 04:00 exclusive IST; launch is 28 September 2026, inclusive.
- Matched refund rows by the observed `-R` suffix to the delivered original order. Negative refund GMV follows the original order's city and period; only refunds for originals since launch contribute to launch-period metrics.
- Calculated revenue as 22% of `(GMV - discount)` plus delivery fee; subtracted the hourly rider cost and INR 7 packaging cost. Night contribution also includes INR 2,300 per night-enabled store for every calendar night from launch through the last delivered-order date, including zero-order store-nights.
- Divided experiment night-order counts by every unique assigned customer in each group, including assigned users who placed no qualifying orders. Lift is relative to the control orders-per-user rate.
- Missing/invalid inputs and unmatched records are reported as visible warnings. A metric excludes invalid values only when it requires those values; ambiguous duplicate business records or inconsistent experiment assignments stop the analysis.

## Findings

### Answers to all 12 business questions

| Question | Calculation result |
|---:|---|
| 1 | 316,981 |
| 2 | 1. Bengaluru: INR 32,123,771.74; 2. Mumbai: INR 29,164,027.49; 3. Gurugram: INR 17,017,372.66; 4. Hyderabad: INR 16,815,852.52 |
| 3 | 16.89% |
| 4 | Night: INR 475.08; Day: INR 575.30 |
| 5 | Night: 80.31% (23,566/29,343); Day: 66.58% (96,136/144,383) |
| 6 | Night: INR -21.52; Day: INR 97.17 |
| 7 | Hyderabad: INR -52.14 per night order |
| 8 | 85.72% (7,687/8,968 customers) |
| 9 | Night: 2.72%; Day: 1.81% |
| 10 | 3,702 |
| 11 | 102,224 |
| 12 | Free delivery: 15,754/21,098 = 0.7467 orders/user; Control: 13,589/20,902 = 0.6501 orders/user; Lift: 14.85% |

### Net GMV by city since launch

| Rank | City | Net GMV |
|---:|---|---:|
| 1 | Bengaluru | INR 32,123,771.74 |
| 2 | Mumbai | INR 29,164,027.49 |
| 3 | Gurugram | INR 17,017,372.66 |
| 4 | Hyderabad | INR 16,815,852.52 |

## Data-quality and cost checks

- Clean delivered orders: **316,981**
- Duplicate order rows removed: **3,702**
- Raw rows explicitly stamped in UTC: **102,224**
- Unique refunds linked to clean delivered originals: **10,005**; launch-period linked refunds: **5,677**; pre-launch original refunds excluded from launch metrics: **4,328**
- Launch-period delivered-order window: **28 September 2026 through 2026-11-22 23:59:32 IST** (store-night costs accrue across **56** calendar nights).
- Night-enabled stores: **16**; charged store-nights: **896**; total night store cost: **INR 2,060,800.00**.

## Conclusion

The result table reports the measured night/day differences and the experiment's observed orders-per-assigned-user lift. Contribution margin includes the full night-store overhead across the launch observation window, rather than allocating cost only to nights with orders. The experiment comparison is descriptive; this analysis does not calculate statistical significance or independently establish causality.

The complete calculation rules and the corresponding result for each question are also available in `zippto_final_answers.csv`. The row-level cleaned deliveries are available in `cleaned_delivered_orders.csv`.
