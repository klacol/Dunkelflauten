"""Statistical evaluation of the classified Dunkelflauten series.

The per-year CSV files under ``data/<country>/<year>/`` answer "how many events
and critical days per year". This module answers the questions that the yearly
table cannot: *is there a trend, is it statistically robust, and when in the
year do the remaining critical days happen?*

All statistics are computed from the committed CSV files - the same files the
README links to - so every number is reproducible without touching the API.

Included metrics (see README, section "Statistical evaluation"):

- ``yearly_summary``          events / critical days / residual energy per year
- ``ols_trend``               linear trend with t-test (slope per year, p-value)
- ``mann_kendall``            rank-based monotone trend test (robust to outliers)
- ``critical_days_by_quarter`` where in the year the critical days sit
- ``winter_seasons``          Oct-Mar aggregates per heating season
- ``length_distribution``     how many events of which length
- ``top_events``              the most severe single events

No third-party dependency: the t distribution p-value is computed via the
regularized incomplete beta function, Mann-Kendall via the normal approximation.

Usage:
    python -m dunkelflauten.stats                    # console report
    python -m dunkelflauten.stats --markdown         # README table rows
    python -m dunkelflauten.stats --update           # rewrite the README table block
    python -m dunkelflauten.stats --check            # verify README table (exit 1 on drift)
    python -m dunkelflauten.stats --country at --data data
"""

from __future__ import annotations

import argparse
import calendar
import csv
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Iterable, Sequence

from .models import DunkelflauteEvent

CATEGORIES = ("A", "B")
WINTER_MONTHS = (10, 11, 12, 1, 2, 3)
"""Months of the dark half-year: the season in which a Dunkelflaute is hardest to cover."""


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def _optional_float(value: str | None) -> float | None:
    """CSV uses an empty field for metrics that could not be computed."""
    if value is None or value.strip() == "":
        return None
    return float(value)


def read_events(path: Path) -> list[DunkelflauteEvent]:
    """Read one per-year CSV file back into the canonical event records."""
    with path.open(encoding="utf-8") as f:
        return [
            DunkelflauteEvent(
                id=row["id"],
                country=row["country"],
                category=row["category"],
                band_lower_percent=float(row["band_lower_percent"]),
                band_upper_percent=float(row["band_upper_percent"]),
                start_date=date.fromisoformat(row["start_date"]),
                end_date=date.fromisoformat(row["end_date"]),
                length_days=int(row["length_days"]),
                battery_bufferable_days=int(row["battery_bufferable_days"]),
                critical_days=int(row["critical_days"]),
                min_renewable_share_percent=float(row["min_renewable_share_percent"]),
                avg_renewable_share_percent=float(row["avg_renewable_share_percent"]),
                avg_load_gw=_optional_float(row.get("avg_load_gw")),
                avg_residual_load_gw=_optional_float(row.get("avg_residual_load_gw")),
                peak_residual_load_gw=_optional_float(row.get("peak_residual_load_gw")),
                residual_energy_gwh=_optional_float(row.get("residual_energy_gwh")),
            )
            for row in csv.DictReader(f)
        ]


def collect_events(data_dir: Path, country: str) -> list[DunkelflauteEvent]:
    """Load every year folder of one country, sorted by start date."""
    country_dir = data_dir / country
    events: list[DunkelflauteEvent] = []
    for year_dir in sorted(country_dir.iterdir()):
        if not (year_dir.is_dir() and year_dir.name.isdigit()):
            continue  # e.g. a future aggregated folder - only "<year>" folders are data
        for category in CATEGORIES:
            path = year_dir / f"dunkelflauten_{category}.csv"
            if path.exists():
                events.extend(read_events(path))
    return sorted(events, key=lambda e: (e.start_date, e.category))


# --------------------------------------------------------------------------- #
# Yearly aggregates
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class YearSummary:
    """Events, critical days and residual energy of one calendar year."""

    year: int
    events: dict[str, int] = field(default_factory=dict)
    critical_days: dict[str, int] = field(default_factory=dict)
    days_in_band: dict[str, int] = field(default_factory=dict)
    residual_energy_gwh: dict[str, float] = field(default_factory=dict)
    is_partial: bool = False
    """True for the still running calendar year: its numbers will still grow."""

    @property
    def total_events(self) -> int:
        return sum(self.events.values())

    @property
    def total_critical_days(self) -> int:
        return sum(self.critical_days.values())

    @property
    def total_residual_energy_gwh(self) -> float:
        return sum(self.residual_energy_gwh.values())

    @property
    def days_in_year(self) -> int:
        """Calendar days in this year (366 in leap years)."""
        return 366 if calendar.isleap(self.year) else 365

    @property
    def total_critical_days_percent(self) -> float:
        """Total critical days as a percentage of all calendar days in the year."""
        return 100.0 * self.total_critical_days / self.days_in_year

    @property
    def days_below_60_percent(self) -> int:
        """Days inside a classified band (A or B), i.e. days with a share below 60 %."""
        return sum(self.days_in_band.values())


def yearly_summary(
    events: Iterable[DunkelflauteEvent], today: date | None = None
) -> dict[int, YearSummary]:
    """Aggregate events per calendar year (the year of the event's start date).

    ``is_partial`` marks the current calendar year, whose data is still growing;
    pass ``today`` to make the result deterministic in tests.
    """
    today = today or date.today()
    buckets: dict[int, dict] = {}
    for event in events:
        year = event.start_date.year
        bucket = buckets.setdefault(
            year,
            {"events": {c: 0 for c in CATEGORIES}, "critical_days": {c: 0 for c in CATEGORIES},
             "residual_energy_gwh": {c: 0.0 for c in CATEGORIES}, "days": {c: 0 for c in CATEGORIES}},
        )
        bucket["events"][event.category] += 1
        bucket["critical_days"][event.category] += event.critical_days
        bucket["days"][event.category] += event.length_days
        bucket["residual_energy_gwh"][event.category] += event.residual_energy_gwh or 0.0

    summaries: dict[int, YearSummary] = {}
    for year, bucket in sorted(buckets.items()):
        summaries[year] = YearSummary(
            year=year,
            events=dict(bucket["events"]),
            critical_days=dict(bucket["critical_days"]),
            days_in_band=dict(bucket["days"]),
            residual_energy_gwh=dict(bucket["residual_energy_gwh"]),
            is_partial=year == today.year,
        )
    return summaries


def complete_years(summaries: dict[int, YearSummary]) -> list[int]:
    """Years that are not the still running calendar year, in ascending order."""
    return [year for year, summary in sorted(summaries.items()) if not summary.is_partial]


# --------------------------------------------------------------------------- #
# Trend statistics
# --------------------------------------------------------------------------- #
def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz's method)."""
    max_iterations, epsilon, tiny = 200, 3e-16, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, max_iterations + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """I_x(a, b), the regularized incomplete beta function."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    beta = math.exp(log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return beta * _betacf(a, b, x) / a
    return 1.0 - beta * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t: float, degrees_of_freedom: int) -> float:
    """Two-sided p-value of Student's t statistic (no scipy required)."""
    if degrees_of_freedom <= 0:
        raise ValueError("degrees_of_freedom must be positive")
    return _regularized_incomplete_beta(degrees_of_freedom / 2.0, 0.5, degrees_of_freedom / (degrees_of_freedom + t * t))


@dataclass(frozen=True)
class Trend:
    """Ordinary least squares fit of ``values`` against ``years``."""

    n: int
    slope: float
    """Change per year, in the unit of the fitted series."""
    intercept: float
    r2: float
    t: float
    """t statistic of the slope (H0: slope = 0)."""
    p: float
    """Two-sided p-value. p < 0.05 is the usual 'statistically robust' threshold."""

    @property
    def is_robust(self) -> bool:
        return self.n >= 4 and self.p < 0.05

    def describe(self, unit: str = "") -> str:
        """Plain-language one-liner for the console report."""
        suffix = f" {unit}" if unit else ""
        verdict = "statistically robust" if self.is_robust else "NOT statistically robust"
        return (
            f"{self.slope:+.1f}{suffix} per year, p = {self.p:.3f}, R^2 = {self.r2:.2f} "
            f"(n = {self.n}) -> {verdict}"
        )


def ols_trend(years: Sequence[int], values: Sequence[float]) -> Trend:
    """Fit a straight line to a yearly series and test whether its slope differs from zero."""
    if len(years) != len(values):
        raise ValueError("years and values must have the same length")
    n = len(years)
    if n < 3:
        raise ValueError("need at least 3 points for a trend test")

    mean_x, mean_y = mean(years), mean(values)
    sxx = sum((x - mean_x) ** 2 for x in years)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(years, values))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    residuals = [y - (intercept + slope * x) for x, y in zip(years, values)]
    ss_res = sum(r * r for r in residuals)
    ss_tot = sum((y - mean_y) ** 2 for y in values)
    r2 = 1.0 - ss_res / ss_tot if ss_tot else 1.0
    variance = ss_res / (n - 2)
    standard_error = math.sqrt(variance / sxx) if variance > 0 else 0.0
    if standard_error == 0.0:
        t = math.inf if slope != 0 else 0.0
        p = 0.0 if slope != 0 else 1.0
    else:
        t = slope / standard_error
        p = t_two_sided_p(t, n - 2)
    return Trend(n=n, slope=slope, intercept=intercept, r2=r2, t=t, p=p)


@dataclass(frozen=True)
class MannKendall:
    """Mann-Kendall trend test (normal approximation, no tie correction).

    Rank based, therefore insensitive to single freak events - which matters
    here, because one 20-day event can dominate a year.
    """

    s: int
    z: float
    p: float
    direction: str
    is_robust: bool


def mann_kendall(values: Sequence[float]) -> MannKendall:
    """Test a series for a monotone trend without assuming a linear shape."""
    n = len(values)
    if n < 3:
        raise ValueError("need at least 3 points for a Mann-Kendall test")
    s = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            diff = values[j] - values[i]
            s += (diff > 0) - (diff < 0)
    variance = n * (n - 1) * (2 * n + 5) / 18.0
    if s > 0:
        z = (s - 1) / math.sqrt(variance)
    elif s < 0:
        z = (s + 1) / math.sqrt(variance)
    else:
        z = 0.0
    p = math.erfc(abs(z) / math.sqrt(2.0))  # two-sided, normal approximation
    direction = "decreasing" if s < 0 else ("increasing" if s > 0 else "no")
    return MannKendall(s=s, z=z, p=p, direction=direction, is_robust=p < 0.05)


def trend_line(summaries: dict[int, YearSummary]) -> str:
    """One-line trend summary of total critical days, for the CLI console output."""
    finished = complete_years(summaries)
    if len(finished) < 3:
        return "not enough complete years for a trend test"
    values = [summaries[year].total_critical_days for year in finished]
    trend = ols_trend(finished, values)
    mk = mann_kendall(values)
    return (
        f"critical days A+B {finished[0]}-{finished[-1]}: {trend.describe()}; "
        f"Mann-Kendall p = {mk.p:.3f} ({mk.direction})"
    )


# --------------------------------------------------------------------------- #
# Seasonality
# --------------------------------------------------------------------------- #
def _quarter(day: date) -> int:
    return (day.month - 1) // 3 + 1


def critical_days_by_quarter(
    events: Iterable[DunkelflauteEvent], categories: Sequence[str] = CATEGORIES
) -> dict[int, dict[int, int]]:
    """Critical days per year and quarter.

    An event is counted with its whole critical-day total in the quarter it
    starts in; multi-quarter events are rare (a handful of days at most).
    """
    table: dict[int, dict[int, int]] = {}
    for event in events:
        if event.category not in categories:
            continue
        row = table.setdefault(event.start_date.year, {1: 0, 2: 0, 3: 0, 4: 0})
        row[_quarter(event.start_date)] += event.critical_days
    return dict(sorted(table.items()))


def winter_critical_day_share(
    events: Iterable[DunkelflauteEvent], category: str = "A"
) -> dict[int, float]:
    """Share of a year's critical days that falls into the dark half-year (Oct-Mar)."""
    totals: dict[int, int] = {}
    winter: dict[int, int] = {}
    for event in events:
        if event.category != category:
            continue
        year = event.start_date.year
        totals[year] = totals.get(year, 0) + event.critical_days
        if event.start_date.month in WINTER_MONTHS:
            winter[year] = winter.get(year, 0) + event.critical_days
    return {year: (winter.get(year, 0) / total) for year, total in sorted(totals.items()) if total}


@dataclass(frozen=True)
class SeasonSummary:
    """Events of one heating season, October to March."""

    label: str
    events: dict[str, int]
    critical_days: dict[str, int]
    residual_energy_gwh: float
    longest_a: int
    is_partial: bool

    @property
    def total_critical_days(self) -> int:
        return sum(self.critical_days.values())


def winter_seasons(
    events: Iterable[DunkelflauteEvent], today: date | None = None
) -> list[SeasonSummary]:
    """Aggregate events per heating season (Oct of year y to Mar of year y+1)."""
    today = today or date.today()
    all_events = list(events)
    first_data_year = min((e.start_date.year for e in all_events), default=today.year)
    buckets: dict[str, dict] = {}
    for event in all_events:
        month = event.start_date.month
        if month not in WINTER_MONTHS:
            continue
        season_start = event.start_date.year if month >= 10 else event.start_date.year - 1
        label = f"{season_start}/{(season_start + 1) % 100:02d}"
        bucket = buckets.setdefault(
            label,
            {
                "events": {c: 0 for c in CATEGORIES},
                "critical_days": {c: 0 for c in CATEGORIES},
                "energy": 0.0,
                "longest_a": 0,
            },
        )
        bucket["events"][event.category] += 1
        bucket["critical_days"][event.category] += event.critical_days
        bucket["energy"] += event.residual_energy_gwh or 0.0
        if event.category == "A":
            bucket["longest_a"] = max(bucket["longest_a"], event.length_days)

    seasons = [
        SeasonSummary(
            label=label,
            events=dict(bucket["events"]),
            critical_days=dict(bucket["critical_days"]),
            residual_energy_gwh=bucket["energy"],
            longest_a=bucket["longest_a"],
            # partial: the running season, or a season cut off by the start of the data
            is_partial=(
                (int(label[:4]) + 1 == today.year and today.month <= 3)
                or (int(label[:4]) == today.year and today.month >= 10)
                or int(label[:4]) < first_data_year
            ),
        )
        for label, bucket in sorted(buckets.items())
    ]
    return seasons


# --------------------------------------------------------------------------- #
# Severity and distributions
# --------------------------------------------------------------------------- #
def length_distribution(
    events: Iterable[DunkelflauteEvent], category: str = "A"
) -> dict[int, int]:
    """How often each event length occurs ('A2' 9x, 'A5' 1x, ...)."""
    counts: dict[int, int] = {}
    for event in events:
        if event.category == category:
            counts[event.length_days] = counts.get(event.length_days, 0) + 1
    return dict(sorted(counts.items()))


def mean_event_length(events: Iterable[DunkelflauteEvent], category: str = "A") -> float:
    lengths = [e.length_days for e in events if e.category == category]
    return mean(lengths) if lengths else 0.0


def energy_per_critical_day(
    events: Iterable[DunkelflauteEvent], category: str = "A"
) -> float:
    """Average residual-load energy per critical day (GWh/day).

    A rising value means the remaining events are getting *denser* - typically
    because they shift into the cold, high-load season.
    """
    critical = sum(e.critical_days for e in events if e.category == category and e.residual_energy_gwh)
    energy = sum(e.residual_energy_gwh or 0.0 for e in events if e.category == category)
    return energy / critical if critical else 0.0


def top_events(
    events: Iterable[DunkelflauteEvent],
    n: int = 8,
    by: str = "residual_energy_gwh",
) -> list[DunkelflauteEvent]:
    """The ``n`` most severe events, judged by residual energy (default)."""
    def key(event: DunkelflauteEvent) -> float:
        value = getattr(event, by)
        return -float(value) if value is not None else 0.0

    return sorted(events, key=key)[:n]


# --------------------------------------------------------------------------- #
# README table
# --------------------------------------------------------------------------- #
BLOCK_START = "<!-- yearly-summary:start"
BLOCK_END = "<!-- yearly-summary:end -->"
"""Markers around the generated block.

Only the lines between them are rewritten by `--update`; everything else in the
README is hand-written and never touched.
"""

BLOCK_START_LINE = (
    BLOCK_START + " (generated by `python -m dunkelflauten.stats --update`; do not edit by hand) -->"
)

TABLE_HEADER = (
    "| Year | Dunkelflauten A (0-40 %) | Critical days A | Dunkelflauten B (40-60 %) "
    "| Critical days B | Total Dunkelflauten | Total critical days | Total critical days (% of year) |"
)
TABLE_SEPARATOR = "| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"


def markdown_yearly_table(
    summaries: dict[int, YearSummary], data_dir: Path, country: str
) -> str:
    """Render the README "Yearly summary" table rows (header excluded)."""
    lines = []
    for year, s in sorted(summaries.items()):
        star = "*" if s.is_partial else ""
        lines.append(
            f"| {year}{star} "
            f"| [{s.events['A']}]({(data_dir / country / str(year) / 'dunkelflauten_A.csv').as_posix()}) "
            f"| {s.critical_days['A']} "
            f"| [{s.events['B']}]({(data_dir / country / str(year) / 'dunkelflauten_B.csv').as_posix()}) "
            f"| {s.critical_days['B']} "
            f"| {s.total_events} | {s.total_critical_days} "
            f"| {s.total_critical_days_percent:.1f} % |"
        )
    return "\n".join(lines)


def markdown_yearly_block(
    summaries: dict[int, YearSummary], data_dir: Path, country: str
) -> str:
    """The complete generated block: markers, table and the footnote for the running year."""
    lines = [BLOCK_START_LINE, TABLE_HEADER, TABLE_SEPARATOR]
    lines.extend(markdown_yearly_table(summaries, data_dir, country).splitlines())
    partial_years = [year for year, summary in sorted(summaries.items()) if summary.is_partial]
    if partial_years:
        lines += [
            "",
            f"\\* {partial_years[0]} is the current, incomplete year and will change when new "
            f"Energy-Charts data becomes available.",
        ]
    lines += [
        "",
        "The percentage column divides `Total critical days` by all calendar days of the "
        "respective year (366 in leap years); for the current, incomplete year it therefore "
        "uses the full calendar year as denominator.",
    ]
    lines.append(BLOCK_END)
    return "\n".join(lines)


def _block_bounds(lines: list[str]) -> tuple[int, int] | None:
    """Line indices of the generated block, or None when the markers are missing."""
    start = next(
        (index for index, line in enumerate(lines) if line.strip().startswith(BLOCK_START)), None
    )
    end = next(
        (index for index, line in enumerate(lines) if line.strip().startswith(BLOCK_END)), None
    )
    if start is None or end is None or end < start:
        return None
    return start, end


def readme_block_text(readme: Path) -> str | None:
    """The block as it currently stands in the README, or None if it is missing."""
    if not readme.exists():
        return None
    lines = readme.read_text(encoding="utf-8").splitlines()
    bounds = _block_bounds(lines)
    if bounds is None:
        return None
    start, end = bounds
    return "\n".join(lines[start : end + 1])


def update_readme(
    readme: Path,
    summaries: dict[int, YearSummary],
    data_dir: Path,
    country: str,
) -> str:
    """Rewrite the generated block in the README.

    Returns one of ``updated``, ``unchanged``, ``no-file`` or ``no-markers``.
    The file's line endings are preserved and nothing outside the markers is
    touched.
    """
    if not readme.exists():
        return "no-file"
    text = readme.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    bounds = _block_bounds(lines)
    if bounds is None:
        return "no-markers"

    start, end = bounds
    block = markdown_yearly_block(summaries, data_dir, country).splitlines()
    updated = lines[:start] + block + lines[end + 1 :]
    if updated == lines:
        return "unchanged"

    # text files end with a newline, even if the file did not before
    readme.write_text(newline.join(updated) + newline, encoding="utf-8")
    return "updated"


# --------------------------------------------------------------------------- #
# Console report
# --------------------------------------------------------------------------- #
def report(
    summaries: dict[int, YearSummary],
    events: list[DunkelflauteEvent],
    country: str,
) -> None:
    """Print the full statistical evaluation to stdout."""
    years = sorted(summaries)
    finished = complete_years(summaries)

    print("=" * 100)
    print(f"Dunkelflauten statistics - country {country.upper()}")
    print("=" * 100)
    print()
    print("A = severe (renewable share 0-40 %), B = moderate (40-60 %).")
    print("'Critical days' = days in band after excluding the first, battery-bufferable day")
    print("of each event. '*' marks the current, still running year.")
    print()

    header = (
        f"{'Year':>5} | {'A-ev':>4} | {'kdA':>4} | {'B-ev':>4} | {'kdB':>4} | "
        f"{'total ev':>8} | {'kd':>4} | {'days<60%':>8} | {'TWh':>7}"
    )
    print(header)
    print("-" * len(header))
    for year in years:
        s = summaries[year]
        star = "*" if s.is_partial else " "
        print(
            f"{year:4d}{star} | {s.events['A']:4d} | {s.critical_days['A']:4d} | "
            f"{s.events['B']:4d} | {s.critical_days['B']:4d} | {s.total_events:8d} | "
            f"{s.total_critical_days:4d} | {s.days_below_60_percent:8d} | "
            f"{s.total_residual_energy_gwh / 1000:7.1f}"
        )

    print()
    print("TREND (only complete years - the running year would bias the fit)")
    print("-" * 60)
    if len(finished) < 3:
        print("  not enough complete years for a trend test")
    else:
        series = {
            "Events A": [summaries[y].events["A"] for y in finished],
            "Critical days A": [summaries[y].critical_days["A"] for y in finished],
            "Critical days A+B": [summaries[y].total_critical_days for y in finished],
            "Residual energy A+B (TWh)": [
                summaries[y].total_residual_energy_gwh / 1000 for y in finished
            ],
            "Days below 60 %": [summaries[y].days_below_60_percent for y in finished],
            "Events B": [summaries[y].events["B"] for y in finished],
            "Critical days B": [summaries[y].critical_days["B"] for y in finished],
        }
        for name, values in series.items():
            trend = ols_trend(finished, values)
            mk = mann_kendall(values)
            print(f"  {name:28s} OLS {trend.describe()}")
            print(f"  {'':28s} Mann-Kendall S = {mk.s:+d}, p = {mk.p:.3f} -> {mk.direction}")
    print()
    print("  Reading: a small p-value (< 0.05) means the downward/upward direction of the")
    print("  last years is unlikely to be pure coincidence. With only a handful of years")
    print("  and single events worth a whole month, treat p between 0.05 and 0.20 as 'hint'.")
    print()

    print("CRITICAL DAYS PER QUARTER, CATEGORY A (severe)")
    print("  attributed to the quarter in which the event starts")
    print("-" * 78)
    quarters = critical_days_by_quarter(events, ("A",))
    shares = winter_critical_day_share(events, "A")
    print(f"{'Year':>5} | {'Q1':>4} | {'Q2':>4} | {'Q3':>4} | {'Q4':>4} | {'Oct-Mar share':>13}")
    for year in sorted(quarters):
        row = quarters[year]
        share = shares.get(year)
        share_text = f"{share:>12.0%}" if share is not None else f"{'-':>12}"
        print(
            f"{year:4d} | {row[1]:4d} | {row[2]:4d} | {row[3]:4d} | {row[4]:4d} | {share_text}"
        )
    print()
    print("  The share says how much of the severe burden sits in the dark half-year.")
    print("  A rising share means the problem concentrates in winter, even if the")
    print("  yearly totals fall.")
    print()

    print("HEATING SEASONS (October - March)")
    print("-" * 78)
    print(f"{'Season':>8} | {'A-ev':>4} | {'B-ev':>4} | {'kdA':>4} | {'kdB':>4} | {'TWh':>6} | {'longest A':>9}")
    for season in winter_seasons(events):
        star = "*" if season.is_partial else " "
        print(
            f"{season.label}{star} | {season.events['A']:4d} | {season.events['B']:4d} | "
            f"{season.critical_days['A']:4d} | {season.critical_days['B']:4d} | "
            f"{season.residual_energy_gwh / 1000:6.1f} | {season.longest_a:9d}"
        )
    print()

    print("EVENT LENGTH DISTRIBUTION (A, events of length >= 2 days)")
    print("-" * 78)
    for year in years:
        dist = length_distribution([e for e in events if e.start_date.year == year], "A")
        if not dist:
            continue
        text = ", ".join(f"A{length}x{count}" for length, count in dist.items())
        print(f"  {year}: {text}")
    print()

    print("SEVERITY PER CRITICAL DAY (A): rising values mean the remaining events are denser")
    print("-" * 78)
    for year in years:
        year_events = [e for e in events if e.start_date.year == year]
        density = energy_per_critical_day(year_events, "A")
        if density:
            print(f"  {year}: {density:7.1f} GWh per critical A-day")
    print()

    top_n = 8
    print(f"TOP {top_n} SINGLE EVENTS BY RESIDUAL ENERGY")
    print("-" * 78)
    for event in top_events(events, top_n):
        print(
            f"  {event.id:12s} {event.start_date} .. {event.end_date} "
            f"{event.residual_energy_gwh or 0.0:8.0f} GWh, {event.critical_days:2d} critical days, "
            f"min share {event.min_renewable_share_percent:5.1f} %"
        )
    print()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--country", default="de", help="Country code folder under data/ (default: de)")
    parser.add_argument("--data", default=Path("data"), type=Path, help="Input data folder (default: data)")
    parser.add_argument("--markdown", action="store_true", help="Print the README 'Yearly summary' table rows")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Compare the generated README block with the CSV data; exit code 1 if they differ",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Rewrite the generated block between the yearly-summary markers in the README",
    )
    parser.add_argument("--readme", default=Path("README.md"), type=Path, help="README to check (default: README.md)")
    return parser.parse_args(argv)


def check_readme(
    readme: Path, summaries: dict[int, YearSummary], data_dir: Path, country: str
) -> int:
    """Compare the README block with the CSV data; returns the process exit code."""
    current = readme_block_text(readme)
    if current is None:
        print(f"{readme}: no '{BLOCK_START} ... -->' / '{BLOCK_END}' block found")
        print(f"  fix with: python -m dunkelflauten.stats --update")
        return 1

    expected = markdown_yearly_block(summaries, data_dir, country)
    if current.splitlines() == expected.splitlines():
        print(f"{readme}: yearly summary block matches the CSV data ({len(summaries)} years)")
        return 0

    print(f"{readme}: yearly summary block does NOT match the CSV data")
    current_lines = current.splitlines()
    expected_lines = expected.splitlines()
    for line in expected_lines:
        if line not in current_lines:
            print(f"  expected: {line}")
    for line in current_lines:
        if line not in expected_lines:
            print(f"  found:    {line}")
    print("  fix with: python -m dunkelflauten.stats --update")
    return 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    events = collect_events(args.data, args.country)
    summaries = yearly_summary(events)

    if args.markdown:
        print(markdown_yearly_table(summaries, args.data, args.country))
        return 0

    if args.update:
        status = update_readme(args.readme, summaries, args.data, args.country)
        messages = {
            "updated": f"{args.readme}: yearly summary block updated",
            "unchanged": f"{args.readme}: yearly summary block already up to date",
            "no-file": f"{args.readme}: file not found",
            "no-markers": (
                f"{args.readme}: no '{BLOCK_START} ... -->' / '{BLOCK_END}' block found - "
                "add the markers around the table first"
            ),
        }
        print(messages[status])
        return 0 if status in ("updated", "unchanged") else 1

    if args.check:
        return check_readme(args.readme, summaries, args.data, args.country)

    report(summaries, events, args.country)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
