import pandas as pd

from stockpilot_ml.data_validation import validate_calendar, validate_sales

CALENDAR_COLUMNS = [
    "date", "wm_yr_wk", "weekday", "wday", "month", "year", "d",
    "event_name_1", "event_type_1", "event_name_2", "event_type_2",
    "snap_CA", "snap_TX", "snap_WI",
]  # fmt: skip


def make_sales(n_days: int = 3) -> pd.DataFrame:
    data: dict[str, list] = {
        "id": ["FOODS_1_001_CA_1_validation", "FOODS_1_002_CA_1_validation"],
        "item_id": ["FOODS_1_001", "FOODS_1_002"],
        "dept_id": ["FOODS_1", "FOODS_1"],
        "cat_id": ["FOODS", "FOODS"],
        "store_id": ["CA_1", "CA_1"],
        "state_id": ["CA", "CA"],
    }
    for day in range(1, n_days + 1):
        data[f"d_{day}"] = [day, day + 1]
    return pd.DataFrame(data)


def make_calendar(n_days: int = 3) -> pd.DataFrame:
    dates = pd.date_range("2011-01-29", periods=n_days, freq="D")
    frame = pd.DataFrame({column: [""] * n_days for column in CALENDAR_COLUMNS})
    frame["date"] = dates.strftime("%Y-%m-%d")
    frame["d"] = [f"d_{day}" for day in range(1, n_days + 1)]
    frame["wm_yr_wk"] = 11101
    return frame


def text(issues: list[str]) -> str:
    return " ".join(issues).lower()


# --- sales


def test_valid_sales_has_no_issues():
    assert validate_sales(make_sales()) == []


def test_sales_missing_identifier_column_is_reported():
    issues = validate_sales(make_sales().drop(columns=["store_id"]))
    assert "store_id" in text(issues)


def test_sales_duplicate_ids_are_reported():
    frame = make_sales()
    frame.loc[1, "id"] = frame.loc[0, "id"]
    assert "duplicate" in text(validate_sales(frame))


def test_sales_negative_values_are_reported():
    frame = make_sales()
    frame.loc[0, "d_2"] = -1
    assert "negative" in text(validate_sales(frame))


def test_sales_missing_values_are_reported():
    frame = make_sales()
    frame["d_2"] = frame["d_2"].astype("float64")
    frame.loc[1, "d_2"] = float("nan")
    assert "missing" in text(validate_sales(frame))


def test_sales_day_columns_must_be_contiguous():
    issues = validate_sales(make_sales(4).drop(columns=["d_2"]))
    assert "contiguous" in text(issues)


def test_sales_reports_every_problem_in_one_run():
    frame = make_sales().drop(columns=["store_id"])
    frame.loc[1, "id"] = frame.loc[0, "id"]
    frame.loc[0, "d_2"] = -1
    found = text(validate_sales(frame))
    assert "store_id" in found
    assert "duplicate" in found
    assert "negative" in found


# --- calendar


def test_valid_calendar_has_no_issues():
    assert validate_calendar(make_calendar()) == []


def test_calendar_missing_column_is_reported():
    issues = validate_calendar(make_calendar().drop(columns=["snap_TX"]))
    assert "snap_tx" in text(issues)


def test_calendar_dates_must_be_daily_without_gaps():
    frame = make_calendar(4).drop(index=1).reset_index(drop=True)
    assert "gap" in text(validate_calendar(frame))


def test_calendar_duplicate_dates_are_reported():
    frame = make_calendar()
    frame.loc[1, "date"] = frame.loc[0, "date"]
    assert "duplicate" in text(validate_calendar(frame))


def test_calendar_day_labels_must_run_d1_upwards():
    frame = make_calendar()
    frame.loc[0, "d"] = "d_5"
    assert "d_1" in text(validate_calendar(frame))
