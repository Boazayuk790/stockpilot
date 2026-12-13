import pandas as pd

from stockpilot_ml.eda import first_sale_day, zero_share, zero_share_by


def make_sales() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": ["a", "b", "c"],
            "cat_id": ["FOODS", "FOODS", "HOBBIES"],
            "d_1": [0, 1, 0],
            "d_2": [0, 0, 0],
            "d_3": [5, 0, 0],
        }
    )


def test_zero_share_counts_zero_cells_over_all_day_columns():
    # zeros: a=2, b=2, c=3 out of 9 cells
    assert zero_share(make_sales()) == 7 / 9


def test_zero_share_ignores_non_day_columns():
    frame = make_sales()
    frame["cat_id"] = 0  # must not be counted
    assert zero_share(frame) == 7 / 9


def test_zero_share_by_groups_rows():
    result = zero_share_by(make_sales(), "cat_id")
    assert result["FOODS"] == 4 / 6
    assert result["HOBBIES"] == 1.0


def test_first_sale_day_is_one_based_and_nan_when_never_sold():
    result = first_sale_day(make_sales())
    assert result["a"] == 3
    assert result["b"] == 1
    assert pd.isna(result["c"])


def test_first_sale_day_orders_columns_numerically_not_alphabetically():
    frame = pd.DataFrame({"id": ["a"], "d_10": [4], "d_2": [0], "d_1": [0]})
    assert first_sale_day(frame)["a"] == 10
