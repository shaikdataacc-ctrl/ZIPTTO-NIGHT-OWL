"""Clean the Zippto Night Owl data and answer the 12 business questions."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
LAUNCH_DATE = pd.Timestamp("2026-09-28 00:00:00", tz="Asia/Kolkata")
IST = "Asia/Kolkata"

CITY_NAMES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
}

NUMERIC_ORDER_COLUMNS = [
    "gmv",
    "discount",
    "delivery_fee",
    "promised_minutes",
    "delivered_minutes",
]


def warn(message: str) -> None:
    """Print a visible data-quality warning without hiding the issue."""
    print(f"WARNING: {message}")


def require_columns(
    frame: pd.DataFrame, required: set[str], file_name: str
) -> None:
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"{file_name} is missing required columns: {sorted(missing)}"
        )


def load_inputs() -> dict[str, Any]:
    """Read source files without changing any original input."""
    csv_files = {
        "orders": "orders.csv",
        "customers": "customers.csv",
        "stores": "stores.csv",
        "riders": "riders.csv",
        "experiment": "experiment_assignment.csv",
        "rider_costs": "cost_rider_by_hour.csv",
    }
    data: dict[str, Any] = {}
    for key, file_name in csv_files.items():
        file_path = BASE_DIR / file_name
        if not file_path.is_file():
            raise FileNotFoundError(f"Required input file not found: {file_path}")
        data[key] = pd.read_csv(
            file_path, dtype=str, keep_default_na=False
        )

    cost_path = BASE_DIR / "cost_sheet.json"
    if not cost_path.is_file():
        raise FileNotFoundError(f"Required input file not found: {cost_path}")
    with cost_path.open("r", encoding="utf-8") as file:
        data["cost_sheet"] = json.load(file)

    require_columns(
        data["orders"],
        {
            "order_id",
            "customer_id",
            "store_id",
            "rider_id",
            "city",
            "created_at",
            "source_system",
            "status",
            "gmv",
            "discount",
            "delivery_fee",
            "promised_minutes",
            "delivered_minutes",
            "is_test",
        },
        "orders.csv",
    )
    require_columns(data["customers"], {"customer_id", "city"}, "customers.csv")
    require_columns(data["stores"], {"store_id", "city", "night_enabled"}, "stores.csv")
    require_columns(data["riders"], {"rider_id", "city"}, "riders.csv")
    require_columns(
        data["experiment"],
        {"customer_id", "experiment_group", "assigned_at"},
        "experiment_assignment.csv",
    )
    require_columns(
        data["rider_costs"],
        {"hour", "rider_cost_per_order"},
        "cost_rider_by_hour.csv",
    )
    return data


def standardize_city(city: pd.Series) -> pd.Series:
    """Map observed city spelling and abbreviation variants to canonical names."""
    normalized = city.astype("string").str.strip().str.lower()
    return normalized.map(CITY_NAMES)


def parse_order_timestamps(orders: pd.DataFrame) -> pd.DataFrame:
    """Convert app local times and legacy POS UTC times to timezone-aware IST."""
    orders = orders.copy()
    orders["source_system"] = (
        orders["source_system"].astype("string").str.strip().str.lower()
    )
    orders["created_at_ist"] = pd.Series(
        pd.NaT,
        index=orders.index,
        dtype=f"datetime64[ns, {IST}]",
    )

    app_mask = orders["source_system"].eq("app")
    legacy_mask = orders["source_system"].eq("legacy_pos")
    unknown_source_count = int((~(app_mask | legacy_mask)).sum())
    if unknown_source_count:
        warn(
            f"{unknown_source_count:,} rows have an unrecognized source_system; "
            "their timestamps will not be used in time-based metrics."
        )

    app_times = pd.to_datetime(
        orders.loc[app_mask, "created_at"].str.strip(),
        format="%m/%d/%y %I:%M %p",
        errors="coerce",
    )
    orders.loc[app_mask, "created_at_ist"] = app_times.dt.tz_localize(IST)

    legacy_times = pd.to_datetime(
        orders.loc[legacy_mask, "created_at"].str.strip(),
        errors="coerce",
        utc=True,
    )
    orders.loc[legacy_mask, "created_at_ist"] = legacy_times.dt.tz_convert(IST)

    invalid_timestamp_count = int(orders["created_at_ist"].isna().sum())
    if invalid_timestamp_count:
        warn(
            f"{invalid_timestamp_count:,} rows have missing, unsupported, or "
            "invalid timestamps; they are excluded from time-based metrics."
        )
    return orders


def validate_duplicate_records(orders: pd.DataFrame) -> None:
    """Ensure repeated IDs agree on measures before one row is retained."""
    duplicate_rows = orders.loc[
        orders["order_id"].duplicated(keep=False)
    ]
    if duplicate_rows.empty:
        return

    stable_columns = [
        "customer_id",
        "store_id",
        "rider_id",
        "status",
        "gmv",
        "discount",
        "delivery_fee",
        "promo_code",
        "promised_minutes",
        "delivered_minutes",
        "is_test",
        "city",
    ]
    inconsistent_columns = []
    for column in stable_columns:
        counts = duplicate_rows.groupby("order_id")[column].nunique(
            dropna=False
        )
        if counts.gt(1).any():
            inconsistent_columns.append(column)

    minute_counts = duplicate_rows.groupby("order_id")[
        "created_at_ist"
    ].agg(lambda values: values.dt.floor("min").nunique(dropna=False))
    if minute_counts.gt(1).any():
        inconsistent_columns.append("created_at_ist (minute)")

    if inconsistent_columns:
        raise ValueError(
            "Repeated order IDs have conflicting business data in "
            f"{sorted(set(inconsistent_columns))}; resolve these rows before "
            "calculating answers."
        )


def clean_orders(
    raw_orders: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, int, int]:
    """Normalize and deduplicate raw rows, then return clean deliveries."""
    raw_utc_count = int(
        raw_orders["created_at"]
        .astype("string")
        .str.strip()
        .str.contains(r"(?:Z|[+-]00:?00)$", case=False, regex=True)
        .sum()
    )

    orders = raw_orders.copy()
    orders["order_id"] = orders["order_id"].astype("string").str.strip()
    missing_id = orders["order_id"].isna() | orders["order_id"].eq("")
    if missing_id.any():
        warn(
            f"{int(missing_id.sum()):,} rows have no order_id and cannot be "
            "included in order-level results."
        )
        orders = orders.loc[~missing_id].copy()

    orders["status"] = orders["status"].astype("string").str.strip().str.upper()
    orders["is_test"] = orders["is_test"].astype("string").str.strip().str.upper()
    orders["city"] = standardize_city(orders["city"])
    unknown_cities = int(orders["city"].isna().sum())
    if unknown_cities:
        warn(
            f"{unknown_cities:,} rows have blank or unrecognized city names; "
            "they are excluded from city-level results."
        )

    orders = parse_order_timestamps(orders)

    for column in NUMERIC_ORDER_COLUMNS:
        raw_values = orders[column].astype("string").str.strip()
        orders[column] = pd.to_numeric(raw_values, errors="coerce")
        invalid_values = int(
            (raw_values.ne("") & orders[column].isna()).sum()
        )
        if invalid_values:
            warn(
                f"{invalid_values:,} rows have invalid {column} values; "
                "metrics requiring that value will exclude them."
            )

    invalid_test_flags = ~orders["is_test"].isin(["TRUE", "FALSE"])
    if invalid_test_flags.any():
        warn(
            f"{int(invalid_test_flags.sum()):,} rows have an invalid is_test "
            "flag and will be excluded from delivered-order analysis."
        )

    validate_duplicate_records(orders)
    duplicate_rows_removed = int(orders["order_id"].duplicated().sum())
    orders = orders.drop_duplicates(subset="order_id", keep="first").copy()

    delivered = orders.loc[
        orders["status"].eq("DELIVERED") & orders["is_test"].eq("FALSE")
    ].copy()
    delivered["hour"] = delivered["created_at_ist"].dt.hour.astype("Int64")
    delivered["order_date"] = delivered["created_at_ist"].dt.date
    delivered["period"] = pd.Series(
        pd.NA, index=delivered.index, dtype="string"
    )
    valid_hour = delivered["hour"].notna()
    delivered.loc[valid_hour, "period"] = (
        delivered.loc[valid_hour, "hour"].lt(4).map(
            {True: "Night", False: "Day"}
        )
    )

    return orders, delivered, duplicate_rows_removed, raw_utc_count


def validate_dimensions(data: dict[str, Any], delivered: pd.DataFrame) -> None:
    """Check key uniqueness and whether delivered orders reference known IDs."""
    customers = data["customers"]
    stores = data["stores"].copy()
    riders = data["riders"]

    for frame, key, name in [
        (customers, "customer_id", "customers.csv"),
        (stores, "store_id", "stores.csv"),
        (riders, "rider_id", "riders.csv"),
    ]:
        if frame[key].duplicated().any():
            raise ValueError(f"{name} contains duplicate {key} values.")

    stores["city_standardized"] = standardize_city(stores["city"])
    if stores["city_standardized"].isna().any():
        warn(
            f"{int(stores['city_standardized'].isna().sum()):,} stores have "
            "unrecognized cities and cannot receive city-level store costs."
        )

    for field, dimension, dimension_key in [
        ("customer_id", customers, "customer_id"),
        ("store_id", stores, "store_id"),
        ("rider_id", riders, "rider_id"),
    ]:
        known_ids = set(dimension[dimension_key].astype(str))
        unknown_count = int(
            (~delivered[field].astype(str).isin(known_ids)).sum()
        )
        if unknown_count:
            warn(
                f"{unknown_count:,} clean delivered orders reference an "
                f"unknown {field}; those records remain in non-join metrics."
            )

    store_cities = stores.set_index("store_id")["city_standardized"]
    expected_cities = delivered["store_id"].map(store_cities)
    mismatch = (
        expected_cities.notna()
        & delivered["city"].notna()
        & expected_cities.ne(delivered["city"])
    )
    if mismatch.any():
        warn(
            f"{int(mismatch.sum()):,} delivered orders have a city that differs "
            "from the store dimension; order city is used for sales reporting."
        )


def load_rider_costs(costs: pd.DataFrame) -> dict[int, float]:
    """Validate hourly rider-cost coverage and return an hour-to-cost map."""
    hours = pd.to_numeric(costs["hour"], errors="coerce")
    values = pd.to_numeric(costs["rider_cost_per_order"], errors="coerce")
    if hours.isna().any() or values.isna().any():
        raise ValueError("Rider cost file contains invalid hours or cost values.")
    if hours.duplicated().any():
        raise ValueError("Rider cost file contains duplicate hour entries.")
    cost_map = dict(zip(hours.astype(int), values.astype(float)))
    expected_hours = set(range(24))
    missing_hours = expected_hours.difference(cost_map)
    unexpected_hours = set(cost_map).difference(expected_hours)
    if missing_hours or unexpected_hours:
        raise ValueError(
            "Rider cost file must contain exactly one entry for every hour "
            f"0-23. Missing={sorted(missing_hours)}, "
            f"unexpected={sorted(unexpected_hours)}."
        )
    return cost_map


def load_night_stores(
    stores: pd.DataFrame,
) -> pd.DataFrame:
    night_stores = stores.copy()
    night_stores["city"] = standardize_city(night_stores["city"])
    enabled = night_stores["night_enabled"].astype("string").str.strip().str.upper()
    invalid_flags = ~enabled.isin(["TRUE", "FALSE"])
    if invalid_flags.any():
        warn(
            f"{int(invalid_flags.sum()):,} stores have invalid night_enabled "
            "values and are not assigned night store costs."
        )
    return night_stores.loc[enabled.eq("TRUE")].copy()


def build_refund_links(
    clean_orders: pd.DataFrame, delivered: pd.DataFrame
) -> pd.DataFrame:
    """Link negative refund rows to their delivered originals using -R IDs."""
    refunds = clean_orders.loc[clean_orders["status"].eq("REFUNDED")].copy()
    refunds["original_order_id"] = refunds["order_id"].str.replace(
        r"-R$", "", regex=True
    )
    malformed_ids = refunds["original_order_id"].eq(refunds["order_id"])
    if malformed_ids.any():
        warn(
            f"{int(malformed_ids.sum()):,} refund rows do not use the observed "
            "-R suffix and will not be linked."
        )
        refunds = refunds.loc[~malformed_ids].copy()

    if refunds["gmv"].isna().any():
        warn(
            f"{int(refunds['gmv'].isna().sum()):,} refunds have invalid GMV "
            "and are excluded from refund-value metrics."
        )
    nonnegative_refunds = refunds["gmv"].ge(0)
    if nonnegative_refunds.any():
        warn(
            f"{int(nonnegative_refunds.sum()):,} refund rows are not negative "
            "GMV and are excluded because the refund sign is ambiguous."
        )
        refunds = refunds.loc[~nonnegative_refunds].copy()

    original_fields = delivered[
        ["order_id", "city", "created_at_ist", "period"]
    ].rename(
        columns={
            "order_id": "original_order_id",
            "city": "original_city",
            "created_at_ist": "original_created_at_ist",
            "period": "original_period",
        }
    )
    refunds = refunds.merge(
        original_fields,
        on="original_order_id",
        how="left",
        validate="many_to_one",
    )
    unlinked = refunds["original_created_at_ist"].isna()
    if unlinked.any():
        warn(
            f"{int(unlinked.sum()):,} refund rows do not match a clean "
            "delivered order and are excluded from refund metrics."
        )
    return refunds.loc[~unlinked].copy()


def safe_divide(numerator: float, denominator: int | float) -> float | None:
    if denominator == 0 or pd.isna(denominator):
        return None
    return float(numerator / denominator)


def format_currency(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "Not calculable"
    return f"INR {value:,.2f}"


def format_percent(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "Not calculable"
    return f"{value:.2f}%"


def analysis_values(data: dict[str, Any]) -> dict[str, Any]:
    raw_orders = data["orders"]
    deduplicated_orders, delivered, duplicates_removed, utc_rows = clean_orders(
        raw_orders
    )
    validate_dimensions(data, delivered)

    for field in ("gross_margin_on_goods", "packaging_cost_per_order",
                  "night_store_cost_per_store_per_night_inr"):
        if field not in data["cost_sheet"]:
            raise ValueError(f"cost_sheet.json is missing {field!r}.")
        value = float(data["cost_sheet"][field])
        if not math.isfinite(value):
            raise ValueError(f"cost_sheet.json has an invalid {field!r} value.")

    rider_cost_map = load_rider_costs(data["rider_costs"])
    night_stores = load_night_stores(data["stores"])

    invalid_delivered_timestamps = int(delivered["created_at_ist"].isna().sum())
    if invalid_delivered_timestamps:
        warn(
            f"{invalid_delivered_timestamps:,} clean delivered orders have no "
            "valid IST timestamp and cannot be included in launch-period metrics."
        )
    since_launch = delivered.loc[
        delivered["created_at_ist"].ge(LAUNCH_DATE)
    ].copy()

    invalid_gmv = int(since_launch["gmv"].isna().sum())
    invalid_customer_ids = int(
        since_launch["customer_id"].astype("string").str.strip().eq("").sum()
    )
    if invalid_gmv:
        warn(
            f"{invalid_gmv:,} launch-period delivered orders have invalid GMV; "
            "GMV metrics exclude them."
        )
    if invalid_customer_ids:
        warn(
            f"{invalid_customer_ids:,} launch-period orders have no customer_id; "
            "customer-repeat and experiment metrics exclude them."
        )

    since_launch["hour"] = since_launch["created_at_ist"].dt.hour.astype("Int64")
    since_launch["period"] = since_launch["hour"].lt(4).map(
        {True: "Night", False: "Day"}
    )
    night = since_launch.loc[since_launch["period"].eq("Night")].copy()
    day = since_launch.loc[since_launch["period"].eq("Day")].copy()

    valid_city_gmv = since_launch.dropna(subset=["city", "gmv"])
    refunds = build_refund_links(deduplicated_orders, delivered)
    launch_refunds = refunds.loc[
        refunds["original_created_at_ist"].ge(LAUNCH_DATE)
    ].copy()

    city_gmv = (
        valid_city_gmv.groupby("city")["gmv"]
        .sum()
        .rename("delivered_gmv")
        .to_frame()
    )
    city_refunds = (
        launch_refunds.dropna(subset=["original_city"])
        .groupby("original_city")["gmv"]
        .sum()
        .rename("refund_gmv")
    )
    city_gmv = city_gmv.join(city_refunds, how="outer").fillna(0)
    city_gmv["net_gmv"] = city_gmv["delivered_gmv"] + city_gmv["refund_gmv"]
    city_gmv = city_gmv.sort_values("net_gmv", ascending=False)

    launch_order_count = int(since_launch["order_id"].nunique())
    night_order_count = int(night["order_id"].nunique())
    night_share = safe_divide(night_order_count * 100, launch_order_count)

    night_aov = night["gmv"].mean()
    day_aov = day["gmv"].mean()

    def on_time_percentage(frame: pd.DataFrame, label: str) -> tuple[float | None, int, int]:
        complete = frame.dropna(
            subset=["promised_minutes", "delivered_minutes"]
        )
        missing_count = len(frame) - len(complete)
        if missing_count:
            warn(
                f"{missing_count:,} {label.lower()} orders lack promised or "
                "delivered minutes and are excluded from on-time percentages."
            )
        on_time_count = int(
            complete["delivered_minutes"].le(complete["promised_minutes"]).sum()
        )
        return (
            safe_divide(on_time_count * 100, len(complete)),
            on_time_count,
            len(complete),
        )

    night_ontime, night_ontime_count, night_ontime_denominator = (
        on_time_percentage(night, "Night")
    )
    day_ontime, day_ontime_count, day_ontime_denominator = (
        on_time_percentage(day, "Day")
    )

    gross_margin = float(data["cost_sheet"]["gross_margin_on_goods"])
    packaging_cost = float(data["cost_sheet"]["packaging_cost_per_order"])
    store_cost_per_night = float(
        data["cost_sheet"]["night_store_cost_per_store_per_night_inr"]
    )
    since_launch["rider_cost"] = since_launch["hour"].map(rider_cost_map)
    missing_rider_cost = int(since_launch["rider_cost"].isna().sum())
    if missing_rider_cost:
        warn(
            f"{missing_rider_cost:,} launch-period orders lack an hourly "
            "rider cost and are excluded from contribution calculations."
        )

    metric_rows = since_launch.dropna(
        subset=["gmv", "discount", "delivery_fee", "rider_cost"]
    ).copy()
    metric_rows["net_revenue"] = (
        gross_margin * (metric_rows["gmv"] - metric_rows["discount"])
        + metric_rows["delivery_fee"]
    )
    metric_rows["variable_contribution"] = (
        metric_rows["net_revenue"]
        - metric_rows["rider_cost"]
        - packaging_cost
    )
    night_margin_rows = metric_rows.loc[
        metric_rows["period"].eq("Night")
    ].copy()
    day_margin_rows = metric_rows.loc[
        metric_rows["period"].eq("Day")
    ].copy()

    latest_delivered_timestamp = since_launch["created_at_ist"].max()
    if pd.isna(latest_delivered_timestamp):
        calendar_nights = pd.DatetimeIndex([])
    else:
        calendar_nights = pd.date_range(
            start=LAUNCH_DATE.date(),
            end=latest_delivered_timestamp.date(),
            freq="D",
        )
    store_night_count = len(night_stores) * len(calendar_nights)
    total_night_store_cost = store_night_count * store_cost_per_night

    night_contribution = float(night_margin_rows["variable_contribution"].sum())
    if not night_margin_rows.empty:
        night_contribution -= total_night_store_cost
    night_cm = safe_divide(night_contribution, len(night_margin_rows))
    day_contribution = float(day_margin_rows["variable_contribution"].sum())
    day_cm = safe_divide(day_contribution, len(day_margin_rows))

    city_night = night_margin_rows.dropna(subset=["city"]).copy()
    city_cm = (
        city_night.groupby("city")
        .agg(
            night_orders=("order_id", "nunique"),
            variable_contribution=("variable_contribution", "sum"),
        )
    )
    stores_by_city = (
        night_stores.dropna(subset=["city"])
        .groupby("city")["store_id"]
        .nunique()
    )
    city_cm["store_cost"] = (
        stores_by_city.reindex(city_cm.index).fillna(0)
        * len(calendar_nights)
        * store_cost_per_night
    )
    city_cm["total_contribution"] = (
        city_cm["variable_contribution"] - city_cm["store_cost"]
    )
    city_cm["cm_per_night_order"] = (
        city_cm["total_contribution"] / city_cm["night_orders"]
    )
    city_cm = city_cm.sort_values("cm_per_night_order")

    night_customer_orders = (
        night.loc[
            night["customer_id"].astype("string").str.strip().ne("")
        ]
        .groupby("customer_id")["order_id"]
        .nunique()
    )
    customers_with_night = len(night_customer_orders)
    repeat_customers = int(night_customer_orders.ge(2).sum())
    repeat_rate = safe_divide(
        repeat_customers * 100, customers_with_night
    )

    period_gmv = since_launch.groupby("period")["gmv"].sum()
    period_refund_gmv = launch_refunds.groupby("original_period")["gmv"].sum()
    night_refund_rate = safe_divide(
        abs(float(period_refund_gmv.get("Night", 0)))
        * 100,
        float(period_gmv.get("Night", 0)),
    )
    day_refund_rate = safe_divide(
        abs(float(period_refund_gmv.get("Day", 0)))
        * 100,
        float(period_gmv.get("Day", 0)),
    )

    assignments = data["experiment"].copy()
    assignments["customer_id"] = (
        assignments["customer_id"].astype("string").str.strip()
    )
    assignments["experiment_group"] = (
        assignments["experiment_group"].astype("string").str.strip().str.lower()
    )
    assignment_conflicts = (
        assignments.groupby("customer_id")["experiment_group"].nunique()
    )
    if assignment_conflicts.gt(1).any():
        raise ValueError(
            "A customer is assigned to more than one experiment group; "
            "experiment results cannot be calculated unambiguously."
        )
    duplicate_assignments = int(assignments["customer_id"].duplicated().sum())
    if duplicate_assignments:
        warn(
            f"{duplicate_assignments:,} repeated assignment rows are reduced "
            "to one row per assigned customer."
        )
    assignments = assignments.drop_duplicates("customer_id", keep="first")
    valid_groups = assignments["experiment_group"].isin(
        ["free_delivery", "control"]
    )
    if (~valid_groups).any():
        warn(
            f"{int((~valid_groups).sum()):,} assigned users have an unknown "
            "experiment group and are excluded from group denominators."
        )
    assignments = assignments.loc[valid_groups].copy()
    assigned_users = assignments.groupby("experiment_group")[
        "customer_id"
    ].nunique()

    night_for_experiment = night.merge(
        assignments[["customer_id", "experiment_group"]],
        on="customer_id",
        how="left",
        validate="many_to_one",
    )
    unassigned_night_orders = int(
        night_for_experiment["experiment_group"].isna().sum()
    )
    if unassigned_night_orders:
        warn(
            f"{unassigned_night_orders:,} night orders have no valid experiment "
            "assignment and are excluded from experiment order counts."
        )
    experiment_orders = (
        night_for_experiment.dropna(subset=["experiment_group"])
        .groupby("experiment_group")["order_id"]
        .nunique()
    )
    free_users = int(assigned_users.get("free_delivery", 0))
    control_users = int(assigned_users.get("control", 0))
    free_orders = int(experiment_orders.get("free_delivery", 0))
    control_orders = int(experiment_orders.get("control", 0))
    free_orders_per_user = safe_divide(free_orders, free_users)
    control_orders_per_user = safe_divide(control_orders, control_users)
    experiment_lift = (
        safe_divide(
            (free_orders_per_user - control_orders_per_user) * 100,
            control_orders_per_user,
        )
        if free_orders_per_user is not None
        and control_orders_per_user not in (None, 0)
        else None
    )

    metrics = {
        "clean_delivered_orders": int(delivered["order_id"].nunique()),
        "duplicates_removed": duplicates_removed,
        "raw_utc_rows": utc_rows,
        "since_launch_orders": launch_order_count,
        "night_orders": night_order_count,
        "day_orders": int(day["order_id"].nunique()),
        "night_share": night_share,
        "night_aov": float(night_aov) if pd.notna(night_aov) else None,
        "day_aov": float(day_aov) if pd.notna(day_aov) else None,
        "night_ontime": night_ontime,
        "day_ontime": day_ontime,
        "night_ontime_count": night_ontime_count,
        "night_ontime_denominator": night_ontime_denominator,
        "day_ontime_count": day_ontime_count,
        "day_ontime_denominator": day_ontime_denominator,
        "night_cm": night_cm,
        "day_cm": day_cm,
        "night_margin_orders": len(night_margin_rows),
        "day_margin_orders": len(day_margin_rows),
        "night_store_count": int(len(night_stores)),
        "calendar_night_count": int(len(calendar_nights)),
        "store_night_count": int(store_night_count),
        "total_night_store_cost": float(total_night_store_cost),
        "city_cm": city_cm,
        "night_repeat_rate": repeat_rate,
        "night_customers": customers_with_night,
        "repeat_customers": repeat_customers,
        "night_refund_rate": night_refund_rate,
        "day_refund_rate": day_refund_rate,
        "city_gmv": city_gmv,
        "free_users": free_users,
        "control_users": control_users,
        "free_orders": free_orders,
        "control_orders": control_orders,
        "free_orders_per_user": free_orders_per_user,
        "control_orders_per_user": control_orders_per_user,
        "experiment_lift": experiment_lift,
        "linked_refunds": int(len(refunds)),
        "launch_linked_refunds": int(len(launch_refunds)),
        "refunds_prelaunch": int(len(refunds) - len(launch_refunds)),
        "latest_delivered_timestamp": latest_delivered_timestamp,
        "invalid_delivered_timestamps": invalid_delivered_timestamps,
        "cleaned_delivered": delivered,
    }
    return metrics


def build_answer_table(metrics: dict[str, Any]) -> pd.DataFrame:
    city_gmv = metrics["city_gmv"]
    ranked_cities = "; ".join(
        f"{rank}. {city}: {format_currency(float(row.net_gmv))}"
        for rank, (city, row) in enumerate(
            city_gmv.iterrows(), start=1
        )
    )
    city_cm = metrics["city_cm"]
    if city_cm.empty:
        worst_city_result = "Not calculable: no night orders with complete costs"
        worst_city_interpretation = (
            "No city had a night order with complete cost inputs."
        )
    else:
        worst_city = str(city_cm.index[0])
        worst_city_cm = float(city_cm.iloc[0]["cm_per_night_order"])
        worst_city_result = (
            f"{worst_city}: {format_currency(worst_city_cm)} per night order"
        )
        worst_city_interpretation = (
            f"{worst_city} had the lowest night contribution margin per order "
            f"({format_currency(worst_city_cm)})."
        )

    rows = [
        {
            "question_number": 1,
            "business_question": "How many delivered orders are there after cleaning (all 16 weeks)?",
            "calculation_result": f"{metrics['clean_delivered_orders']:,}",
            "interpretation": (
                "Unique delivered order IDs after removing duplicates and test orders."
            ),
            "calculation_query": (
                "COUNT(DISTINCT order_id) WHERE status='DELIVERED' AND is_test=FALSE "
                "after duplicate removal."
            ),
        },
        {
            "question_number": 2,
            "business_question": "What is the net GMV (GMV minus refunds) by city since launch? Rank the cities.",
            "calculation_result": ranked_cities or "Not calculable: no valid city GMV",
            "interpretation": (
                f"{city_gmv.index[0]} ranked first by net GMV."
                if not city_gmv.empty
                else "No city-level net GMV could be calculated."
            ),
            "calculation_query": (
                "By original order city, SUM(delivered GMV) + SUM(linked negative "
                "refund GMV), for deduplicated non-test delivered orders created "
                "on/after 2026-09-28 IST; sort descending."
            ),
        },
        {
            "question_number": 3,
            "business_question": "What share of orders since launch are night orders?",
            "calculation_result": format_percent(metrics["night_share"]),
            "interpretation": (
                f"{metrics['night_orders']:,} of "
                f"{metrics['since_launch_orders']:,} launch-period delivered "
                "orders were placed from 00:00 through 03:59 IST."
            ),
            "calculation_query": (
                "100 * COUNT(DISTINCT night order_id) / "
                "COUNT(DISTINCT all delivered order_id since launch); night is "
                "00:00 <= local time < 04:00 IST."
            ),
        },
        {
            "question_number": 4,
            "business_question": "What is the average order value (GMV) of night orders and day orders since launch?",
            "calculation_result": (
                f"Night: {format_currency(metrics['night_aov'])}; "
                f"Day: {format_currency(metrics['day_aov'])}"
            ),
            "interpretation": (
                "Average gross order GMV is shown separately for night and day; "
                "refunds are not treated as new orders."
            ),
            "calculation_query": (
                "For each period, AVG(delivered-order GMV) among unique, "
                "non-test delivered orders created since launch."
            ),
        },
        {
            "question_number": 5,
            "business_question": "What is the on-time percentage for night and day orders since launch?",
            "calculation_result": (
                f"Night: {format_percent(metrics['night_ontime'])} "
                f"({metrics['night_ontime_count']:,}/"
                f"{metrics['night_ontime_denominator']:,}); Day: "
                f"{format_percent(metrics['day_ontime'])} "
                f"({metrics['day_ontime_count']:,}/"
                f"{metrics['day_ontime_denominator']:,})"
            ),
            "interpretation": (
                "An order is on time when delivered_minutes is less than or "
                "equal to promised_minutes."
            ),
            "calculation_query": (
                "For each period, 100 * COUNT(delivered_minutes <= promised_minutes) "
                "/ COUNT(orders with both minute values present)."
            ),
        },
        {
            "question_number": 6,
            "business_question": "What is contribution margin per order for night and day since launch?",
            "calculation_result": (
                f"Night: {format_currency(metrics['night_cm'])}; "
                f"Day: {format_currency(metrics['day_cm'])}"
            ),
            "interpretation": (
                f"Night margin includes {format_currency(metrics['total_night_store_cost'])} "
                f"for {metrics['store_night_count']:,} night-enabled store-nights, "
                "including nights with zero orders. Day has no night-store overhead."
            ),
            "calculation_query": (
                "Per period: [SUM(0.22*(GMV-discount)+delivery_fee-rider cost-"
                "packaging cost) - applicable night store costs] / count of "
                "orders with complete contribution inputs. Night store costs = "
                "night-enabled stores * every calendar night from launch through "
                "the last delivered-order date * INR 2,300."
            ),
        },
        {
            "question_number": 7,
            "business_question": "Which city has the most negative contribution margin per night order?",
            "calculation_result": worst_city_result,
            "interpretation": worst_city_interpretation,
            "calculation_query": (
                "For each city, [night variable contribution - all that city's "
                "night-enabled store costs for every calendar night since launch] "
                "/ complete-cost night order count; select the minimum."
            ),
        },
        {
            "question_number": 8,
            "business_question": "What is the night customer repeat rate?",
            "calculation_result": (
                f"{format_percent(metrics['night_repeat_rate'])} "
                f"({metrics['repeat_customers']:,}/"
                f"{metrics['night_customers']:,} customers)"
            ),
            "interpretation": (
                "Share of customers with at least one night order since launch "
                "who placed at least two unique night orders."
            ),
            "calculation_query": (
                "100 * customers with >=2 unique night order IDs / customers "
                "with >=1 unique night order ID, since launch."
            ),
        },
        {
            "question_number": 9,
            "business_question": "What is the refund rate for night and day orders since launch?",
            "calculation_result": (
                f"Night: {format_percent(metrics['night_refund_rate'])}; "
                f"Day: {format_percent(metrics['day_refund_rate'])}"
            ),
            "interpretation": (
                "Refund GMV is attributed to the original order's period and "
                "city, and divided by delivered GMV in that period."
            ),
            "calculation_query": (
                "For each original-order period, 100 * ABS(SUM(linked negative "
                "refund GMV)) / SUM(original delivered GMV), restricting both "
                "to originals created since launch."
            ),
        },
        {
            "question_number": 10,
            "business_question": "How many duplicate order rows were removed?",
            "calculation_result": f"{metrics['duplicates_removed']:,}",
            "interpretation": (
                "Excess rows with a previously seen order_id were removed after "
                "checking the duplicate records agree on their business measures."
            ),
            "calculation_query": (
                "COUNT(order rows) - COUNT(DISTINCT nonblank order_id) in raw "
                "orders.csv."
            ),
        },
        {
            "question_number": 11,
            "business_question": "How many raw rows have timestamps stamped in UTC?",
            "calculation_result": f"{metrics['raw_utc_rows']:,}",
            "interpretation": (
                "Count of raw created_at strings explicitly ending in Z or a "
                "zero UTC offset."
            ),
            "calculation_query": (
                "COUNT(raw rows) WHERE created_at has an explicit UTC marker "
                "(Z, +00:00, or +0000)."
            ),
        },
        {
            "question_number": 12,
            "business_question": "How many night orders per assigned user did free-delivery and control place, and what is the lift?",
            "calculation_result": (
                f"Free delivery: {metrics['free_orders']:,}/"
                f"{metrics['free_users']:,} = "
                f"{metrics['free_orders_per_user']:.4f} orders/user; "
                f"Control: {metrics['control_orders']:,}/"
                f"{metrics['control_users']:,} = "
                f"{metrics['control_orders_per_user']:.4f} orders/user; "
                f"Lift: {format_percent(metrics['experiment_lift'])}"
                if metrics["free_orders_per_user"] is not None
                and metrics["control_orders_per_user"] is not None
                else "Not calculable: one or both groups have no assigned users"
            ),
            "interpretation": (
                "Lift is the relative difference in night orders per assigned "
                "user between free_delivery and control; all assigned users, "
                "including users with zero orders, are denominators."
            ),
            "calculation_query": (
                "For each assigned group, unique launch-period night orders / "
                "all unique assigned customers in that group; lift = "
                "100 * (free_delivery rate - control rate) / control rate."
            ),
        },
    ]
    return pd.DataFrame(rows)


def write_project_summary(
    metrics: dict[str, Any], answer_table: pd.DataFrame
) -> None:
    city_lines = "\n".join(
        f"| {rank} | {city} | {format_currency(float(row.net_gmv))} |"
        for rank, (city, row) in enumerate(
            metrics["city_gmv"].iterrows(), start=1
        )
    )
    answer_lines = "\n".join(
        f"| {int(row.question_number)} | {row.calculation_result} |"
        for row in answer_table.itertuples(index=False)
    )
    latest = metrics["latest_delivered_timestamp"]
    latest_text = (
        latest.strftime("%Y-%m-%d %H:%M:%S %Z")
        if pd.notna(latest)
        else "not available"
    )
    summary = f"""# Zippto Night Owl – India AI Open Round 2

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
{answer_lines}

### Net GMV by city since launch

| Rank | City | Net GMV |
|---:|---|---:|
{city_lines}

## Data-quality and cost checks

- Clean delivered orders: **{metrics['clean_delivered_orders']:,}**
- Duplicate order rows removed: **{metrics['duplicates_removed']:,}**
- Raw rows explicitly stamped in UTC: **{metrics['raw_utc_rows']:,}**
- Unique refunds linked to clean delivered originals: **{metrics['linked_refunds']:,}**; launch-period linked refunds: **{metrics['launch_linked_refunds']:,}**; pre-launch original refunds excluded from launch metrics: **{metrics['refunds_prelaunch']:,}**
- Launch-period delivered-order window: **28 September 2026 through {latest_text}** (store-night costs accrue across **{metrics['calendar_night_count']:,}** calendar nights).
- Night-enabled stores: **{metrics['night_store_count']:,}**; charged store-nights: **{metrics['store_night_count']:,}**; total night store cost: **{format_currency(metrics['total_night_store_cost'])}**.

## Conclusion

The result table reports the measured night/day differences and the experiment's observed orders-per-assigned-user lift. Contribution margin includes the full night-store overhead across the launch observation window, rather than allocating cost only to nights with orders. The experiment comparison is descriptive; this analysis does not calculate statistical significance or independently establish causality.

The complete calculation rules and the corresponding result for each question are also available in `zippto_final_answers.csv`. The row-level cleaned deliveries are available in `cleaned_delivered_orders.csv`.
"""
    (BASE_DIR / "project_summary.md").write_text(summary, encoding="utf-8")


def main() -> None:
    print("=" * 76)
    print("ZIPPTO NIGHT OWL - INDIA AI OPEN ROUND 2")
    print("=" * 76)
    data = load_inputs()
    metrics = analysis_values(data)
    answer_table = build_answer_table(metrics)

    metrics["cleaned_delivered"].to_csv(
        BASE_DIR / "cleaned_delivered_orders.csv",
        index=False,
        encoding="utf-8",
    )
    answer_table.to_csv(
        BASE_DIR / "zippto_final_answers.csv",
        index=False,
        encoding="utf-8",
    )
    write_project_summary(metrics, answer_table)

    print("\nFINAL ANSWERS")
    print(answer_table.to_string(index=False))
    print("\nGenerated:")
    print(f"- {BASE_DIR / 'zippto_final_answers.csv'}")
    print(f"- {BASE_DIR / 'cleaned_delivered_orders.csv'}")
    print(f"- {BASE_DIR / 'project_summary.md'}")


if __name__ == "__main__":
    main()
