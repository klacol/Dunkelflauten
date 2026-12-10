"""Generate yearly development charts (PNG) from the classified data/ CSV files,
for embedding in README.md (see `## Charts` section).

All numbers come from `dunkelflauten.stats`, i.e. from the same CSV files that
the README links to. The still running calendar year is marked with hatching and
a `*` on the axis; it is never part of a trend fit.

Usage:
    python -m dunkelflauten.charts
    python -m dunkelflauten.charts --country de --data data --outdir docs/charts
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless rendering, no display needed
import matplotlib.pyplot as plt

from .stats import (
    collect_events,
    critical_days_by_quarter,
    ols_trend,
    yearly_summary,
)

CATEGORY_COLORS = {"A": "#c0392b", "B": "#f39c12"}
QUARTER_COLORS = {1: "#0b3d62", 2: "#5fa8d3", 3: "#e0b02e", 4: "#8c2f39"}
"""Q1 and Q4 are the dark, heating-load quarters - they get the strongest colours."""

PARTIAL_HATCH = "//"


def _stamp(fig) -> None:
    """Attribution + generation date below the chart."""
    creation_date = datetime.now().strftime("%d.%m.%Y")
    fig.text(
        0.5,
        0.01,
        f"As of: {creation_date} | @energycharts | @klacol | CC BY 4.0",
        ha="center",
        va="bottom",
        fontsize=9,
        alpha=0.7,
    )


def _year_labels(years: list[int], partial_year: int | None) -> list[str]:
    return [f"{year}*" if year == partial_year else str(year) for year in years]


def _xlabel(partial_year: int | None) -> str:
    return "Year (* running year, not complete)" if partial_year is not None else "Year"


def _stacked_bar_chart(
    years: list[int],
    a_values: list[float],
    b_values: list[float],
    title: str,
    ylabel: str,
    path: Path,
    partial_year: int | None = None,
) -> None:
    fig, ax = plt.subplots(figsize=(8, 4.5))
    bars_a = ax.bar(years, a_values, label="A: severe (0-40 %)", color=CATEGORY_COLORS["A"])
    bars_b = ax.bar(
        years, b_values, bottom=a_values, label="B: moderate (40-60 %)", color=CATEGORY_COLORS["B"]
    )
    if partial_year in years:
        index = years.index(partial_year)
        for bars in (bars_a, bars_b):
            bars[index].set_hatch(PARTIAL_HATCH)
            bars[index].set_edgecolor("white")
    ax.set_title(title)
    ax.set_xlabel(_xlabel(partial_year))
    ax.set_ylabel(ylabel)
    ax.set_xticks(years, _year_labels(years, partial_year))
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    _stamp(fig)
    fig.tight_layout(rect=[0, 0.03, 1, 1])
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _quarter_chart(
    years: list[int],
    quarters: dict[int, dict[int, int]],
    path: Path,
    partial_year: int | None = None,
) -> None:
    """Critical A-days per quarter: shows whether the burden moves into winter."""
    fig, ax = plt.subplots(figsize=(8.5, 4.8))
    for quarter in (1, 2, 3, 4):
        values = [quarters.get(year, {}).get(quarter, 0) for year in years]
        ax.plot(
            years,
            values,
            marker="o",
            linewidth=2.4 if quarter in (1, 4) else 1.6,
            color=QUARTER_COLORS[quarter],
            label=f"Q{quarter}",
        )
    ax.set_title("Critical A-days per quarter (severe Dunkelflauten)")
    ax.set_xlabel(_xlabel(partial_year))
    ax.set_ylabel("Critical days")
    ax.set_xticks(years, _year_labels(years, partial_year))
    ax.legend(title="Quarter (Q1/Q4 = dark half-year)", ncols=4, loc="upper right")
    ax.grid(axis="y", alpha=0.3)
    ax.margins(y=0.12)
    _stamp(fig)
    fig.tight_layout(rect=[0, 0.03, 1, 1])
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _trend_chart(
    years: list[int],
    values: list[float],
    path: Path,
    title: str,
    ylabel: str,
    unit: str,
    partial_year: int | None = None,
) -> None:
    """Yearly bars plus the fitted linear trend over the complete years only."""
    fig, ax = plt.subplots(figsize=(8, 4.5))
    colors = [CATEGORY_COLORS["A"] if year != partial_year else "#d9a5a1" for year in years]
    bars = ax.bar(years, values, color=colors, label=ylabel)
    if partial_year in years:
        bars[years.index(partial_year)].set_hatch(PARTIAL_HATCH)

    finished = [year for year in years if year != partial_year]
    if len(finished) >= 3:
        trend = ols_trend(finished, [values[years.index(year)] for year in finished])
        line_years = [min(finished) - 0.4, max(years) + 0.4]
        ax.plot(
            line_years,
            [trend.intercept + trend.slope * year for year in line_years],
            color="#2c3e50",
            linewidth=2.0,
            linestyle="--",
            label="linear trend (complete years)",
        )
        verdict = "statistically robust" if trend.is_robust else "not statistically robust"
        ax.annotate(
            f"trend {trend.slope:+.1f} {unit} per year\n"
            f"p = {trend.p:.3f}, R^2 = {trend.r2:.2f}\n"
            f"{verdict}",
            xy=(0.02, 0.03),
            xycoords="axes fraction",
            ha="left",
            va="bottom",
            fontsize=8.5,
            bbox={"boxstyle": "round,pad=0.3", "facecolor": "white", "alpha": 0.85},
        )

    ax.set_title(title)
    ax.set_xlabel(_xlabel(partial_year))
    ax.set_ylabel(ylabel)
    ax.set_xticks(years, _year_labels(years, partial_year))
    ax.legend(loc="upper right")
    ax.grid(axis="y", alpha=0.3)
    _stamp(fig)
    fig.tight_layout(rect=[0, 0.03, 1, 1])
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def generate_charts(data_dir: Path, outdir: Path, country: str) -> list[Path]:
    """Generate all yearly development charts for `country` and return the written file paths."""
    events = collect_events(data_dir, country)
    summaries = yearly_summary(events)
    years = sorted(summaries)
    partial_year = next((year for year in years if summaries[year].is_partial), None)

    written: list[Path] = []

    events_path = outdir / "dunkelflauten_events_per_year.png"
    _stacked_bar_chart(
        years,
        [summaries[y].events["A"] for y in years],
        [summaries[y].events["B"] for y in years],
        "Dunkelflauten events per year",
        "Number of events",
        events_path,
        partial_year,
    )
    written.append(events_path)

    critical_days_path = outdir / "dunkelflauten_critical_days_per_year.png"
    _stacked_bar_chart(
        years,
        [summaries[y].critical_days["A"] for y in years],
        [summaries[y].critical_days["B"] for y in years],
        "Critical days (not yet battery-bufferable) per year",
        "Days",
        critical_days_path,
        partial_year,
    )
    written.append(critical_days_path)

    energy_path = outdir / "dunkelflauten_residual_energy_per_year.png"
    _stacked_bar_chart(
        years,
        [summaries[y].residual_energy_gwh["A"] for y in years],
        [summaries[y].residual_energy_gwh["B"] for y in years],
        "Residual load energy per year",
        "GWh",
        energy_path,
        partial_year,
    )
    written.append(energy_path)

    quarter_path = outdir / "dunkelflauten_critical_days_per_quarter.png"
    _quarter_chart(years, critical_days_by_quarter(events, ("A",)), quarter_path, partial_year)
    written.append(quarter_path)

    trend_path = outdir / "dunkelflauten_critical_days_trend.png"
    _trend_chart(
        years,
        [summaries[y].total_critical_days for y in years],
        trend_path,
        "Critical days per year with linear trend",
        "Critical days (A + B)",
        "days",
        partial_year,
    )
    written.append(trend_path)

    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--country", default="de", help="Country code folder under data/ (default: de)")
    parser.add_argument("--data", default="data", type=Path, help="Input data folder (default: data)")
    parser.add_argument("--outdir", default=Path("docs/charts"), type=Path, help="Output folder for PNGs (default: docs/charts)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    written = generate_charts(args.data, args.outdir, args.country)
    for path in written:
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
