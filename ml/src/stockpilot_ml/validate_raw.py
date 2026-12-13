"""Validate the raw M5 files. Usage: python -m stockpilot_ml.validate_raw [raw_dir]"""

import sys
from pathlib import Path

import pandas as pd

from stockpilot_ml.data_validation import validate_calendar, validate_sales

DEFAULT_RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    checks = [
        ("calendar.csv", validate_calendar),
        ("sales_train_validation.csv", validate_sales),
        ("sales_train_evaluation.csv", validate_sales),
    ]
    failed = False
    for name, validator in checks:
        path = raw_dir / name
        if not path.exists():
            print(f"FAIL {name}: file not found at {path}")
            failed = True
            continue
        frame = pd.read_csv(path)
        issues = validator(frame)
        if issues:
            failed = True
            print(f"FAIL {name} ({len(frame)} rows, {len(frame.columns)} columns)")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print(f"OK   {name} ({len(frame)} rows, {len(frame.columns)} columns)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
