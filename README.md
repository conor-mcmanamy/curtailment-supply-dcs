# curtailment-supply-dcs

Cost-optimal backup supply for a data center that accepts grid curtailment in
exchange for a faster connection. A two-stage stochastic LP picks how much
diesel, Li-ion, iron-air, solar and VPP capacity to build (stage 1), then
dispatches it in each of 84 curtailment events (stage 2), minimizing expected
annual cost.

Final project for MIT 15.S09 Energy Systems Optimization (Fall 2026), by
Charles Loriot and Conor McManamy.

The written report is submitted separately; the table below maps its sections
and tables to the code.

Model formulation (report Section 3 on its own): [`model_formulation.tex`](model_formulation.tex)

## Where the report's numbers come from

| Report | Source in this repo |
|---|---|
| Section 3, model | `src/model.jl` (formulation), `model_formulation.tex` (equations) |
| Tables 1 and 2, parameters | `input_assumptions.csv` (values, ranges, sources), annualized by `prepare_inputs.py` |
| Section 4, scenario set (84 events) | `prepare_inputs.py`; figure in `selected_results/all_sensitivities/figures/scenario_set_solar.png` |
| Table 4, Runs 1 and 2 | `experiments/report_runs.toml` -> `scripts/report_tables.py` -> `selected_results/report_tables/run_tables.tex` |
| Tables 5 and 6, sensitivities | `experiments/all_sensitivities.toml` + `experiments/report_extras.toml` -> `scripts/report_tables.py` -> `selected_results/report_tables/sensitivity_tables.tex` |

## Layout

| Path | What it is |
|---|---|
| `input_assumptions.csv` | All base-case assumptions, ranges and sources |
| `prepare_inputs.py` | Turns the assumptions (plus an optional sweep spec) into model inputs |
| `experiments/*.toml` | Sweep specs, one per study (see below) |
| `src/` | The model as a Julia module: data loading and validation, formulation, solve, solution checks, outputs |
| `scripts/run_batch.jl` | Solves every case in a batch |
| `scripts/report_tables.py` | Writes the report's results tables from solved batches |
| `scripts/cost_charts.py` | Cost breakdown charts (`selected_results/cost_breakdown/`) |
| `diagnostics.py` | Standard figures for any solved batch |
| `model.ipynb` | Interactive front end for single solves |
| `test/runtests.jl` | Tests on small synthetic cases |
| `selected_results/` | Figures and tables kept from solved batches (see its README) |
| `runs/` | Solved batches (generated, not committed) |

## Setup

```sh
julia --project -e 'using Pkg; Pkg.instantiate()'   # JuMP, Gurobi, JSON3, CSV, DataFrames
```

`Manifest.toml` pins the exact package versions used for the report. Gurobi
needs a valid license (we used an academic license). Python scripts run with
`uv run`, which installs their inline dependencies; plain `python3` also works
with pandas, numpy and matplotlib installed.

## Reproducing the report

Each batch solves in a few seconds. Batches are written to
`runs/<YYYYMMDD_HHMMSS>_<spec name>/`, and the scripts below read the most
recent batch of each name.

```sh
for s in report_runs all_sensitivities report_extras carbon_sweep; do
  uv run prepare_inputs.py --spec experiments/$s.toml      # 1. inputs  -> runs/<batch>/
done
for b in runs/*/; do julia --project scripts/run_batch.jl $b; done   # 2. solve
uv run scripts/report_tables.py                            # 3. report Tables 4 to 6
uv run scripts/cost_charts.py                              #    cost breakdown charts
uv run diagnostics.py runs/<batch>                         #    figures for one batch
julia --project test/runtests.jl                           # tests
```

Without `--spec`, `prepare_inputs.py` writes a batch with only the base case.
`run_batch.jl` skips cases that already have results; pass `--force` to
re-solve. `diagnostics.py --cases none` draws only the batch figures (faster);
`--cases base,<name>` limits the per-case figures.

### Studies in `experiments/`

| Spec | Sweep | Used in |
|---|---|---|
| `report_runs` | Carbon price 0 and 5,000 $/t | Report Table 4 |
| `all_sensitivities` | Events per year, Li-ion cost, diesel running cost, diesel MW cap, unserved penalty, carbon price (one at a time) | Report Tables 5 and 6 |
| `report_extras` | Load-shift cost and limit, VPP call price, fee, availability and size | Report Tables 5 and 6 |
| `carbon_sweep` | Carbon price 0 to 5,000 $/t in 51 steps (190 $/t is the EPA social cost), with a search for the price that removes all diesel | Cost breakdown charts |
| `battery_cost` | Li-ion build cost x 1.0, 0.85, 0.7, 0.55, 0.4 | Subset of `all_sensitivities` |
| `fuel_shortage` | Diesel running cost x 1 to 5 | Subset of `all_sensitivities` |
| `diesel_turbine_cap` | Diesel MW cap 0 to 20 | Subset of `all_sensitivities` |
| `unserved_penalty` | 35k to 540k $/MWh | Subset of `all_sensitivities` |
| `events_per_year` | 6 to 38 events per year | Subset of `all_sensitivities` |
| `battery_revenue` | Li-ion cost x market revenue credit (grid) | Exploratory, not in the report |

### Batch folder

```
runs/<YYYYMMDD_HHMMSS>_<name>/
  batch.json              spec, git commit, assumptions hash, base values, case list
  scenarios.csv           the scenario set (start, end, duration, depth, weight)
  input_assumptions.csv   copy of the assumptions used
  summary.csv             one row per case: swept values, costs, builds, clean shares
  bisect.json             threshold search result, if the spec has [bisect]
  run.log
  figures/                scenario_set(_solar), carbon_clean_*_share, sensitivity_power_mw / _energy_mwh
  cases/<case>/
    inputs.json case.json   model data and the overrides that define the case
    summary.json            scalar results
    capacity.csv            MW, MWh, cost, delivery, emissions by resource
    dispatch.csv            per scenario-hour: load, shift, dispatch by resource, unserved, duals
    scenario_results.csv    per scenario: event cost, unserved, shift, emissions, energy by resource
    soc.csv                 fuel / state of charge
    figures/                capacity, costs, event_cost_heatmap, dispatch_scenario_<n>
```

Every solve is checked after the fact (`check_solution` in `src/results.jl`):
power balance, availability, load-shift limits, energy bounds, and that cost
components add up. `summary.csv` records the result in `checks_passed`.

### Clean share

- `clean_energy_share` (primary): expected MWh delivered by zero-emission
  resources / all backup MWh delivered.
- `clean_capacity_share`: zero-emission nameplate MW / all MW built.

### Writing a spec

```toml
name = "my_study"
description = "..."
mode = "one_at_a_time"        # or "grid" for the Cartesian product of sweeps
include_base = true           # also solve the base case
[fixed]                       # optional overrides for every case
unserved_penalty = 70000
[[sweep]]
param = "carbon_price"
linspace = [0, 5000, 51]      # or values = [...], logspace = [lo, hi, n],
                              # scale = [...] (x base value), csv_range = n
[bisect]                      # optional: smallest field value with metric <= threshold
field = "carbon_price"
lo = 0
hi = 5000
metric = "emitting_power_mw"
threshold = 1e-6
tol = 1.0
```

Sweepable parameters are listed in `PARAMETERS` in `prepare_inputs.py`. Overrides
apply to the raw assumptions before costs are annualized.

## Notes

- Capital cost is annualized with a 20-year life (`ASSET_LIFETIME_YEARS`) and
  the CSV cost of capital.
- Solar availability holds its 8 p.m. value (zero) for all later hours.
- Two Li-ion options in the code are not in the report's formulation. A
  market revenue credit (`battery_revenue`, $/kW-yr, credited against the
  Li-ion power cost) is 0 in every run; only `experiments/battery_revenue.toml`
  turns it on. A minimum duration (E >= 2 x P) is on by default but never
  binds in the report's runs, because the model builds no Li-ion.
