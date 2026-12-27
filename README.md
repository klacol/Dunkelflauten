# Dunkelflauten

Analysis of **"Dunkelflauten"** – multi-day periods of low renewable electricity
supply – in the German and European power grid, based on public data from the
[Energy-Charts API](https://api.energy-charts.info/).

> "Dunkelflaute" (literally "dark doldrums") is a German term that has also
> become common in English-language energy discussions. It describes periods
> with little wind and little solar power generation at the same time, so the
> share of renewables in the electricity mix drops sharply.

## What counts as a Dunkelflaute here?

This project defines two **adjacent, non-overlapping** event categories, based
on the **daily average share of renewable energy in the load**
(`ren_share_daily_avg` from Energy-Charts). Every day belongs to at most one
category, so the two event lists can be counted or summed without double-
counting the same calendar days:

| Category | Renewable share band | Label |
| --- | --- | --- |
| A – severe | 0 % ≤ share < 40 % | `A{x}` |
| B – moderate | 40 % ≤ share < 60 % | `B{x}` |

- An event starts as soon as the renewable share enters a band and lasts for
  **more than one day** (i.e. at least 2 consecutive days *within the same
  band*). `x` = the number of consecutive days in that band, e.g. `A8` = 8
  consecutive days with a share below 40 %.
- A single day inside a band does **not** count as an event (`A1`/`B1` do not
  exist), because a one-day dip can typically be buffered by batteries and
  other short-term storage.
- For the same reason, the **first day** of every event is assumed to be
  bufferable by batteries. The remaining `x - 1` days are the *critical days*
  that storage cannot cover and that require other measures (e.g. dispatchable
  power plants, imports, demand response).
- If a period dips from moderate (B) into severe (A) and back, it is reported
  as separate adjacent A/B events rather than one event nested inside another
  - this keeps the totals per category unambiguous. A day with a share of
  exactly 40 % (or 60 %) belongs to the upper band (B, or neither, respectively).

### Energy severity (not just day count)

Not every Dunkelflaute is equally critical: a 3-day event in December at -15 °C
(high heating load) is a bigger challenge than the same event in April at 9 °C.
A Dunkelflaute is ultimately an **energy** problem, so each event is additionally
annotated with the actual **Load** and **Residual load** (`Load - renewable
generation`, GET `/public_power`) observed during it:

- `avg_load_gw` / `avg_residual_load_gw` / `peak_residual_load_gw` – average and
  peak power, in gigawatt.
- `residual_energy_gwh` – the residual load integrated over the event's
  duration (GW × h = GWh): the energy that had to come from non-renewable
  generation, storage or imports. This lets a short, high-load winter event be
  compared fairly against a longer, low-load spring event.

## Project structure

| Path | Purpose |
| --- | --- |
| [src/dunkelflauten/models.py](src/dunkelflauten/models.py) | Data schema (`DunkelflauteEvent`) – the master-data definition of a classified event |
| [src/dunkelflauten/api_client.py](src/dunkelflauten/api_client.py) | Thin client for the Energy-Charts API |
| [src/dunkelflauten/classification.py](src/dunkelflauten/classification.py) | Detection/classification algorithm for categories A and B |
| [src/dunkelflauten/energy_analysis.py](src/dunkelflauten/energy_analysis.py) | Load / residual-load / residual-energy (GWh) metrics per event |
| [src/dunkelflauten/export.py](src/dunkelflauten/export.py) | Writes events to JSON and CSV |
| [src/dunkelflauten/charts.py](src/dunkelflauten/charts.py) | Generates yearly development charts (PNG) from the CSV files, for embedding in this README |
| [src/dunkelflauten/stats.py](src/dunkelflauten/stats.py) | Statistical evaluation (trend tests, seasonality, severity) and the table generator for this README |
| [src/dunkelflauten/cli.py](src/dunkelflauten/cli.py) | Command line script tying it all together |
| [src/dunkelflauten/config.py](src/dunkelflauten/config.py) | Loads the persisted query range from [dunkelflauten.config.json](dunkelflauten.config.json) |
| [data/\<country\>/\<year\>/](data/) | Generated JSON + CSV files, one calendar year per folder |
| [.vscode/tasks.json](.vscode/tasks.json) | VS Code tasks: fetch & classify, statistics, README table update/check |

GitHub renders `.csv` files as browsable tables directly in the file view, so
the CSV files under `data/` can be inspected without any tooling – the JSON
files are the canonical, fully-typed version of the same data (see
[models.py](src/dunkelflauten/models.py) for the schema).

## Data source & attribution

All electricity data is fetched from the **[Energy-Charts API](https://api.energy-charts.info/)**,
a free service operated by **Fraunhofer ISE**. Many thanks to the Energy-Charts
team for maintaining this great public resource!

- Data license: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) –
  attribution to *Energy-Charts.info* is required for any (re-)use of the raw
  data.
- Please respect the API's rate limits and cache/commit results instead of
  re-fetching on every run (see `data/`).

The **code** in this repository is licensed separately under the [MIT license](LICENSE).

## Usage

```powershell
# one-time setup
python -m venv .venv
.\.venv\Scripts\pip install -e .

# run via the VS Code task "Dunkelflauten: fetch & classify" (Terminal > Run Task…)
# ...or directly:
.\.venv\Scripts\python.exe -m dunkelflauten.cli
```

The query range (country, start date, optional end date) is persisted in
[dunkelflauten.config.json](dunkelflauten.config.json) so it doesn't need to be
repeated on every run:

```json
{
  "country": "de",
  "start": "2025-01-01"
}
```

If `end` is omitted, it defaults to *today*, so simply re-running the task
extends the analysed period. Command-line flags (`--country`, `--start`,
`--end`, `--outdir`, `--force`) override the config file for one-off queries,
e.g.:

```powershell
.\.venv\Scripts\python.exe -m dunkelflauten.cli --end 2025-10-21
```

The tool processes **one calendar year at a time** and writes 4 files per year
to `data/<country>/<year>/`: `dunkelflauten_A.json/.csv` and
`dunkelflauten_B.json/.csv`, plus a console summary. Complete past years (any
year before the current one) are fetched once and then left untouched on
subsequent runs – only the current, still-growing year is re-fetched every
time. Pass `--force` to re-fetch and overwrite past years too (e.g. after
Energy-Charts revises historical values).

The recurring steps are available as VS Code tasks (Terminal > Run Task…),
defined in [.vscode/tasks.json](.vscode/tasks.json): *Dunkelflauten: fetch &
classify* (also the default build task, `Ctrl+Shift+B`), *statistics report*,
*update README table* and *check README table*.

## Yearly summary DE

The table below summarizes the number of Dunkelflaute events and critical days
per calendar year for Germany. `Critical days A` and `Critical days B` sum the
days in each category after excluding the first, battery-bufferable day of
every event. The categories are mutually exclusive: `A` covers renewable
shares from 0 % to below 40 %, while `B` covers 40 % to below 60 %.
`Total Dunkelflauten` is the row sum of A and B event counts, and `Total
critical days` is the sum of critical days in both categories. The final column
expresses `Total critical days` as a percentage of all calendar days in that
year (366 in leap years); for the current, incomplete year the denominator is
the full calendar year.

<!-- yearly-summary:start (generated by `python -m dunkelflauten.stats --update`; do not edit by hand) -->
| Year | Dunkelflauten A (0-40 %) | Critical days A | Dunkelflauten B (40-60 %) | Critical days B | Total Dunkelflauten | Total critical days | Total critical days (% of year) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 2020 | [24](data/de/2020/dunkelflauten_A.csv) | 66 | [44](data/de/2020/dunkelflauten_B.csv) | 101 | 68 | 167 | 45.6 % |
| 2021 | [38](data/de/2021/dunkelflauten_A.csv) | 111 | [34](data/de/2021/dunkelflauten_B.csv) | 77 | 72 | 188 | 51.5 % |
| 2022 | [19](data/de/2022/dunkelflauten_A.csv) | 65 | [35](data/de/2022/dunkelflauten_B.csv) | 102 | 54 | 167 | 45.8 % |
| 2023 | [17](data/de/2023/dunkelflauten_A.csv) | 38 | [31](data/de/2023/dunkelflauten_B.csv) | 86 | 48 | 124 | 34.0 % |
| 2024 | [11](data/de/2024/dunkelflauten_A.csv) | 31 | [41](data/de/2024/dunkelflauten_B.csv) | 90 | 52 | 121 | 33.1 % |
| 2025 | [16](data/de/2025/dunkelflauten_A.csv) | 41 | [37](data/de/2025/dunkelflauten_B.csv) | 78 | 53 | 119 | 32.6 % |
| 2026* | [9](data/de/2026/dunkelflauten_A.csv) | 19 | [36](data/de/2026/dunkelflauten_B.csv) | 73 | 45 | 92 | 25.2 % |

\* 2026 is the current, incomplete year and will change when new Energy-Charts data becomes available.

The percentage column divides `Total critical days` by all calendar days of the respective year (366 in leap years); for the current, incomplete year it therefore uses the full calendar year as denominator.
<!-- yearly-summary:end -->

The table is generated from the CSV files, so edit the data rather than the
table. It is rewritten automatically at the end of every `dunkelflauten.cli`
run (`--no-readme` skips that); to update or verify it on its own:

```powershell
.\.venv\Scripts\python.exe -m dunkelflauten.stats --update    # rewrite the block above
.\.venv\Scripts\python.exe -m dunkelflauten.stats --check     # exit code 1 if it is outdated
```

## Statistical evaluation

The yearly table says *how much* happened. It does not say whether the
development is a real trend, and it hides *when* in the year the critical days
occur. The evaluation below answers both questions from the same CSV files –
no API access needed, no additional dependencies.

What it computes, in plain language:

| Metric | Question it answers |
| --- | --- |
| Trend (OLS) | By how much does a yearly series (events, critical days, residual energy, days below 60 %) change per year, and is that direction distinguishable from noise? Reported as slope, R² and a p-value. |
| Mann-Kendall | Same question, but rank-based: one freak event (e.g. the 20-day event of 2022) cannot drag the result around. |
| Critical days per quarter | In which part of the year do the critical days sit? Q1/Q4 = dark half-year, Q2/Q3 = daylight half-year. |
| Heating seasons (Oct–Mar) | One winter instead of one calendar year – the period in which a Dunkelflaute actually has to be covered. |
| Event length distribution | How often do the short dips (A2) and the really long ones (A14, A20) occur? |
| Severity per critical day | Residual-load energy per critical day. Rising values mean the remaining events are *denser* – typically because they shift into the cold, high-load season. |
| Top events | The most severe single events by residual energy. |

How to read the statistics – three honest caveats:

- **p-values.** p < 0.05 means the direction is unlikely to be pure coincidence.
  With only six complete years – and single events worth a whole month – treat
  p between 0.05 and 0.20 as a *hint*, not as proof.
- **Only complete years are fitted.** The still running year is printed but
  excluded from every trend, otherwise a half year would fake a decline.
- **The thresholds are shares of the load.** Growing renewable capacity lowers
  the number of days below a band, but so does a *falling* electricity demand:
  with less load the same generation is a larger share. A declining event count
  is therefore not by itself evidence of better weather. Electrification (heat
  pumps, EVs, data centres) pushes the same mechanism in the opposite direction.

A single run prints all of it, including the quarter split, the heating seasons,
the length distribution, the severity per critical day and the top single events.
The evaluation lives in [src/dunkelflauten/stats.py](src/dunkelflauten/stats.py):

```powershell
.\.venv\Scripts\python.exe -m dunkelflauten.stats
```

`--markdown` prints just the table rows; `--update` and `--check` maintain the
yearly summary table above. That table update and the charts also happen
automatically after every `dunkelflauten.cli` fetch, so neither can drift from
the data.

## Charts

Yearly development of the events and of the energy they left to be covered: the
first three charts stack the two categories (A = severe, B = moderate), the last
two show the trend fit and the seasonal split.

![Number of Dunkelflauten per year](docs/charts/dunkelflauten_events_per_year.png)

![Critical days per year](docs/charts/dunkelflauten_critical_days_per_year.png)

![Residual load energy per year](docs/charts/dunkelflauten_residual_energy_per_year.png)

![Critical days per year with linear trend](docs/charts/dunkelflauten_critical_days_trend.png)

![Critical A-days per quarter](docs/charts/dunkelflauten_critical_days_per_quarter.png)

The running year is hatched and marked with `*`; it is never part of a trend
fit. The quarter chart is the one to look at when asking *when* the problem
happens: while the yearly totals fall, the dark-half-year quarters (Q1/Q4)
hardly do – the burden moves into the winter instead of disappearing.

The charts are generated from the CSV files by
[src/dunkelflauten/charts.py](src/dunkelflauten/charts.py) and regenerated
automatically as the last step of every `dunkelflauten.cli` run (e.g. the
"Dunkelflauten: fetch & classify" task), so they always reflect the latest data.
To regenerate them on their own:

```powershell
.\.venv\Scripts\python.exe -m dunkelflauten.charts
```

## Limits

This project analyses existing data only. It does not take into account:

- Regional differences in grid transmission capacity.
- Possible solutions such as pooled batteries or regionalized gas plants.
- The dynamics of deferrable loads enabled by increased use of smart meters.
- Many other technical, economic and regulatory factors.

Events are classified per calendar year, so a Dunkelflaute that spans New Year's
Eve is reported as two separate events, each with its own bufferable first day.
