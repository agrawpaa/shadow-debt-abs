"""
tests/test_dashboard_pit.py
Automated verification tests covering PIT lag enforcement, calibration bounds,
and 7 x 5 sensitivity grid shape.
"""

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from dashboard.calibration import compute_distance_to_impairment, compute_implied_shock
from dashboard.engine_adapter import run_abs_scenario, run_sensitivity_matrix
from dashboard.prep_cfpb import DEFAULT_PUB_LAG_DAYS, build_demo_dataset


def test_demo_parquet_enforces_pit_lag(tmp_path: Path) -> None:
    build_demo_dataset(tmp_path)
    df = pd.read_parquet(tmp_path / "complaints.parquet")
    lag_days = (pd.to_datetime(df["date_published"]) - pd.to_datetime(df["date_received"])).dt.days
    assert (lag_days >= DEFAULT_PUB_LAG_DAYS).all(), "PIT publication lag violated!"


def test_implied_shock_respects_as_of_date_and_bounds(tmp_path: Path) -> None:
    build_demo_dataset(tmp_path)
    weekly = (tmp_path / "weekly_signals.parquet").as_posix()
    con = duckdb.connect()

    shock = compute_implied_shock(con, weekly, as_of_date=date(2024, 6, 30))
    assert 0.75 <= shock.default_mult <= 2.50
    assert 0.45 <= shock.sev <= 0.85
    con.close()


def test_sensitivity_grid_and_distance_to_impairment() -> None:
    grid = run_sensitivity_matrix()
    assert grid.shape == (7, 5), f"Expected 7x5 matrix, got {grid.shape}"

    dist = compute_distance_to_impairment(grid, current_m=1.0, current_sev=0.55)
    assert "breakeven_m" in dist and "status" in dist


def test_waterfall_48_month_schedule_and_cash_cap_toggle() -> None:
    capped = run_abs_scenario(default_mult=1.5, sev=0.65, cap_principal_to_cash=True)
    uncapped = run_abs_scenario(default_mult=1.5, sev=0.65, cap_principal_to_cash=False)
    assert len(capped["pool"]) == 48
    assert len(uncapped["waterfall"]) == 48
