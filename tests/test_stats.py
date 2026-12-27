"""Tests for the statistical evaluation (dunkelflauten.stats)."""

import shutil
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest

from dunkelflauten.export import write_csv
from dunkelflauten.models import DunkelflauteEvent
from dunkelflauten.stats import (
    BLOCK_END,
    BLOCK_START_LINE,
    MannKendall,
    Trend,
    check_readme,
    collect_events,
    complete_years,
    critical_days_by_quarter,
    energy_per_critical_day,
    length_distribution,
    mann_kendall,
    markdown_yearly_block,
    markdown_yearly_table,
    ols_trend,
    read_events,
    readme_block_text,
    t_two_sided_p,
    top_events,
    update_readme,
    winter_critical_day_share,
    winter_seasons,
    yearly_summary,
)


def _event(
    start: date,
    length: int,
    category: str = "A",
    critical_days: int | None = None,
    energy: float = 1000.0,
    sequence: int = 1,
) -> DunkelflauteEvent:
    """Build a plausible event without going through classification."""
    return DunkelflauteEvent(
        id=f"DE-{category}-{start.year}-{sequence:02d}",
        country="de",
        category=category,
        band_lower_percent=0.0 if category == "A" else 40.0,
        band_upper_percent=40.0 if category == "A" else 60.0,
        start_date=start,
        end_date=start + timedelta(days=length - 1),
        length_days=length,
        battery_bufferable_days=1,
        critical_days=length - 1 if critical_days is None else critical_days,
        min_renewable_share_percent=30.0,
        avg_renewable_share_percent=35.0,
        avg_load_gw=60.0,
        avg_residual_load_gw=45.0,
        peak_residual_load_gw=70.0,
        residual_energy_gwh=energy,
    )


@pytest.fixture
def scratch_dir():
    """A writable scratch directory.

    Not `tmp_path`: under a confinement sandbox pytest creates its base temp
    directory with mode 0o700, which the restricted token cannot list again.
    """
    path = Path(f".test_scratch_{uuid.uuid4().hex}")
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- #
# p-values and trend tests
# --------------------------------------------------------------------------- #
def test_t_p_value_matches_the_classic_table():
    # two-sided 5 % critical values of Student's t
    assert t_two_sided_p(2.776, 4) == pytest.approx(0.05, abs=5e-3)
    assert t_two_sided_p(2.571, 5) == pytest.approx(0.05, abs=5e-3)
    assert t_two_sided_p(12.706, 1) == pytest.approx(0.05, abs=5e-3)
    assert t_two_sided_p(0.0, 10) == pytest.approx(1.0)


def test_ols_trend_recovers_an_exact_line():
    trend = ols_trend([2020, 2021, 2022, 2023, 2024], [10, 8, 6, 4, 2])
    assert isinstance(trend, Trend)
    assert trend.slope == pytest.approx(-2.0)
    assert trend.intercept == pytest.approx(10.0 + 2.0 * 2020)
    assert trend.r2 == pytest.approx(1.0)
    assert trend.p == pytest.approx(0.0)
    assert trend.is_robust


def test_ols_trend_of_a_flat_series_is_not_significant():
    trend = ols_trend([2020, 2021, 2022, 2023], [50, 50, 50, 50])
    assert trend.slope == pytest.approx(0.0)
    assert trend.p == pytest.approx(1.0)
    assert not trend.is_robust


def test_ols_trend_needs_three_points():
    with pytest.raises(ValueError):
        ols_trend([2020, 2021], [1, 2])


def test_mann_kendall_detects_a_strictly_decreasing_series():
    result = mann_kendall([9, 8, 7, 6, 5, 4])
    assert isinstance(result, MannKendall)
    assert result.s == -15  # n * (n - 1) / 2
    assert result.direction == "decreasing"
    assert result.p < 0.05
    assert result.is_robust


def test_mann_kendall_on_an_up_and_down_series_is_not_significant():
    result = mann_kendall([1, 2, 3, 2, 1])
    assert result.direction != "decreasing" or result.p > 0.05


# --------------------------------------------------------------------------- #
# Yearly aggregates
# --------------------------------------------------------------------------- #
def test_yearly_summary_aggregates_events_and_flags_the_running_year():
    events = [
        _event(date(2024, 3, 1), 4, "A", energy=1000.0),
        _event(date(2024, 5, 1), 3, "B", energy=500.0, sequence=2),
        _event(date(2025, 1, 10), 5, "A", energy=2000.0),
        _event(date(2026, 1, 10), 2, "A", energy=100.0),
    ]
    summaries = yearly_summary(events, today=date(2026, 12, 10))

    assert sorted(summaries) == [2024, 2025, 2026]
    assert summaries[2024].events == {"A": 1, "B": 1}
    assert summaries[2024].critical_days == {"A": 3, "B": 2}
    assert summaries[2024].total_critical_days == 5
    assert summaries[2024].days_in_band == {"A": 4, "B": 3}
    assert summaries[2024].days_below_60_percent == 7
    assert summaries[2024].total_residual_energy_gwh == pytest.approx(1500.0)

    assert summaries[2026].is_partial is True
    assert summaries[2025].is_partial is False
    assert complete_years(summaries) == [2024, 2025]


def test_critical_days_by_quarter_follows_the_start_month():
    events = [
        _event(date(2024, 1, 15), 3, "A"),  # Q1, 2 critical days
        _event(date(2024, 7, 1), 2, "A", sequence=2),  # Q3, 1 critical day
        _event(date(2024, 11, 20), 5, "A", sequence=3),  # Q4, 4 critical days
        _event(date(2024, 11, 25), 2, "B", sequence=4),  # Q4 but category B
    ]
    quarters = critical_days_by_quarter(events, ("A",))
    assert quarters[2024] == {1: 2, 2: 0, 3: 1, 4: 4}


def test_winter_share_splits_winter_and_summer_days():
    events = [
        _event(date(2024, 1, 10), 5, "A"),  # winter, 4 critical days
        _event(date(2024, 6, 10), 3, "A", sequence=2),  # summer, 2 critical days
    ]
    assert winter_critical_day_share(events, "A")[2024] == pytest.approx(4 / 6)


def test_winter_seasons_groups_across_the_turn_of_the_year():
    events = [
        _event(date(2024, 11, 10), 3, "A"),  # season 2024/25
        _event(date(2025, 2, 10), 4, "A", sequence=2),  # season 2024/25
        _event(date(2025, 7, 10), 3, "A", sequence=3),  # not a winter month
    ]
    seasons = {season.label: season for season in winter_seasons(events, today=date(2026, 12, 10))}

    assert sorted(seasons) == ["2024/25"]
    season = seasons["2024/25"]
    assert season.events["A"] == 2
    assert season.critical_days["A"] == 2 + 3
    assert season.longest_a == 4
    assert season.is_partial is False


def test_winter_seasons_marks_the_running_season_as_partial():
    events = [_event(date(2026, 11, 10), 3, "A")]
    seasons = winter_seasons(events, today=date(2026, 12, 10))
    assert seasons[0].label == "2026/27"
    assert seasons[0].is_partial is True


def test_length_distribution_and_energy_per_critical_day():
    events = [
        _event(date(2024, 1, 1), 2, "A", energy=1000.0),
        _event(date(2024, 2, 1), 4, "A", energy=3000.0, sequence=2),
        _event(date(2024, 3, 1), 3, "B", energy=500.0, sequence=3),
    ]
    assert length_distribution(events, "A") == {2: 1, 4: 1}
    # 4000 GWh over (1 + 3) critical A-days
    assert energy_per_critical_day(events, "A") == pytest.approx(1000.0)


def test_top_events_sorts_by_residual_energy():
    events = [
        _event(date(2024, 1, 1), 2, "A", energy=100.0),
        _event(date(2024, 2, 1), 2, "A", energy=9000.0, sequence=2),
        _event(date(2024, 3, 1), 2, "B", energy=500.0, sequence=3),
    ]
    assert [event.residual_energy_gwh for event in top_events(events, 2)] == [9000.0, 500.0]


# --------------------------------------------------------------------------- #
# CSV round trip and README table
# --------------------------------------------------------------------------- #
def test_csv_round_trip_preserves_the_events(scratch_dir):
    events = [
        _event(date(2024, 1, 1), 3, "A", energy=1234.5),
        _event(date(2024, 2, 1), 2, "B", energy=99.9, sequence=2),
    ]
    path = scratch_dir / "dunkelflauten_A.csv"
    write_csv(events, path)
    assert read_events(path) == events


def test_collect_events_reads_all_year_folders_in_date_order(scratch_dir):
    country_dir = scratch_dir / "de"
    write_csv([_event(date(2024, 5, 1), 2, "A")], country_dir / "2024" / "dunkelflauten_A.csv")
    write_csv([_event(date(2023, 5, 1), 2, "A")], country_dir / "2023" / "dunkelflauten_A.csv")
    # a future aggregated folder must not be read as a year
    write_csv([_event(date(2030, 5, 1), 2, "A")], country_dir / "all" / "dunkelflauten_A.csv")

    events = collect_events(scratch_dir, "de")
    assert [event.start_date.year for event in events] == [2023, 2024]


def test_markdown_table_links_the_csv_files_and_marks_the_running_year():
    summaries = yearly_summary(
        [_event(date(2024, 1, 1), 2, "A"), _event(date(2026, 1, 1), 2, "B")],
        today=date(2026, 12, 10),
    )
    rows = markdown_yearly_table(summaries, Path("data"), "de").splitlines()

    assert rows[0].startswith("| 2024 |")
    assert "[1](data/de/2024/dunkelflauten_A.csv)" in rows[0]
    assert rows[1].startswith("| 2026* |")


def test_markdown_table_reports_critical_days_as_percentage_of_the_year():
    summaries = yearly_summary(
        [
            _event(date(2024, 1, 1), 37, "A", critical_days=36),
            _event(date(2025, 1, 1), 37, "A", critical_days=36),
        ],
        today=date(2026, 12, 10),
    )

    # 2024 is a leap year, 2025 is not.
    assert summaries[2024].days_in_year == 366
    assert summaries[2025].days_in_year == 365
    assert summaries[2024].total_critical_days_percent == pytest.approx(36 / 366 * 100)
    assert summaries[2025].total_critical_days_percent == pytest.approx(36 / 365 * 100)

    rows = markdown_yearly_table(summaries, Path("data"), "de").splitlines()
    assert rows[0].endswith("| 36 | 9.8 % |")
    assert rows[1].endswith("| 36 | 9.9 % |")


# --------------------------------------------------------------------------- #
# README updater
# --------------------------------------------------------------------------- #
def _readme_with_block(scratch_dir, stale: bool = True) -> Path:
    body = "| 1999 | stale |\n" if stale else ""
    readme = scratch_dir / "README.md"
    readme.write_text(
        "# Title\n\nhand written intro\n\n"
        f"{BLOCK_START_LINE}\n"
        "| Year | old header |\n"
        "| --- | :---: |\n"
        f"{body}"
        f"{BLOCK_END}\n\nhand written outro\n",
        encoding="utf-8",
    )
    return readme


def test_update_readme_rewrites_only_the_marked_block(scratch_dir):
    readme = _readme_with_block(scratch_dir)
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert update_readme(readme, summaries, Path("data"), "de") == "updated"

    text = readme.read_text(encoding="utf-8")
    assert "hand written intro" in text
    assert "hand written outro" in text
    assert "| 1999 | stale |" not in text
    assert "| Year | old header |" not in text
    assert "| 2024 | [1](data/de/2024/dunkelflauten_A.csv) | 1 |" in text
    # the generated block is what the checker expects
    assert check_readme(readme, summaries, Path("data"), "de") == 0


def test_update_readme_is_idempotent(scratch_dir):
    readme = _readme_with_block(scratch_dir)
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert update_readme(readme, summaries, Path("data"), "de") == "updated"
    first = readme.read_text(encoding="utf-8")
    assert update_readme(readme, summaries, Path("data"), "de") == "unchanged"
    assert readme.read_text(encoding="utf-8") == first


def test_update_readme_preserves_crlf_line_endings(scratch_dir):
    readme = scratch_dir / "README.md"
    readme.write_bytes(
        (
            "# Title\r\n\r\n"
            f"{BLOCK_START_LINE}\r\n"
            "| 1999 | stale |\r\n"
            f"{BLOCK_END}\r\n"
        ).encode("utf-8")
    )
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert update_readme(readme, summaries, Path("data"), "de") == "updated"
    raw = readme.read_bytes().decode("utf-8")
    assert "\r\n" in raw
    assert "\n" not in raw.replace("\r\n", "")


def test_update_readme_adds_a_missing_trailing_newline(scratch_dir):
    readme = scratch_dir / "README.md"
    readme.write_text(
        f"{BLOCK_START_LINE}\n| 1999 | stale |\n{BLOCK_END}",  # no trailing newline
        encoding="utf-8",
    )
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert update_readme(readme, summaries, Path("data"), "de") == "updated"
    text = readme.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert not text.endswith("\n\n")


def test_update_readme_reports_missing_markers_and_missing_file(scratch_dir):
    plain = scratch_dir / "README.md"
    plain.write_text("# Title\n\nno table here\n", encoding="utf-8")
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert update_readme(plain, summaries, Path("data"), "de") == "no-markers"
    assert plain.read_text(encoding="utf-8") == "# Title\n\nno table here\n"
    assert update_readme(scratch_dir / "missing.md", summaries, Path("data"), "de") == "no-file"
    assert check_readme(plain, summaries, Path("data"), "de") == 1


def test_check_readme_detects_a_stale_row(scratch_dir):
    readme = _readme_with_block(scratch_dir, stale=True)
    summaries = yearly_summary([_event(date(2024, 3, 1), 2, "A")], today=date(2026, 12, 10))

    assert check_readme(readme, summaries, Path("data"), "de") == 1
    block = readme_block_text(readme)
    assert block is not None and "stale" in block
    # the generated block always carries both markers
    generated = markdown_yearly_block(summaries, Path("data"), "de")
    assert generated.startswith(BLOCK_START_LINE)
    assert generated.rstrip().endswith(BLOCK_END)
