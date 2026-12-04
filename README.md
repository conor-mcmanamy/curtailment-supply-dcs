# curtailment-supply-dcs

Cost-optimal backup supply for a data center facing grid curtailment: a
two-stage stochastic LP (`model_formulation.tex`) that sizes diesel, Li-ion,
iron-air, solar, and VPP capacity against 84 curtailment scenarios.

## Layout

| Path | What it is |
|---|---|
| `input_assumptions.csv` | All base-case assumptions, ranges, and sources |
| `prepare_inputs.py` | Turns the assumptions (plus an optional sweep spec) into model inputs |
| `experiments/*.toml` | Sweep specs, one per sensitivity study |
| `src/CurtailmentModel.jl` | The model: validation, formulation, solve, checks, outputs |
| `scripts/run_batch.jl` | Solves every case in a batch |
| `diagnostics.py` | Figures for a solved batch |
| `model.ipynb` | Interactive front end (single solves, inspection) |
| `test/runtests.jl` | Smoke tests |
| `runs/` | Generated batches (gitignored) |

## Setup

```sh
julia --project -e 'using Pkg; Pkg.instantiate()'   # JuMP, Gurobi, JSON3, CSV, DataFrames
```

Python scripts run with `uv run`, which installs their inline dependencies.
Without `uv`, plain `python3` works if pandas, numpy and matplotlib are
installed. Gurobi needs a valid license.

## Running a batch

```sh
uv run prepare_inputs.py --spec experiments/carbon_sweep.toml   # 1. inputs  -> runs/<batch>/
julia --project scripts/run_batch.jl runs/<batch>                # 2. solve    -> results per case
uv run diagnostics.py runs/<batch>                               # 3. figures  -> figures/
```

Without `--spec`, `prepare_inputs.py` writes a batch with only the base case.
`run_batch.jl` skips cases that already have results; pass `--force` to
re-solve. `diagnostics.py --cases none` draws only the batch figures (faster);
`--cases base,<name>` limits the per-case figures.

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

### Clean share

- `clean_energy_share` (primary): expected MWh delivered by zero-emission
  resources ÷ all backup MWh delivered.
- `clean_capacity_share`: zero-emission nameplate MW ÷ all MW built.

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

Sweepable parameters are listed in `PARAMETERS` in `prepare_inputs.py`. These
include the CSV build costs, `battery_cost_scale`, `diesel_running_cost_scale`,
`p_max_diesel`, `e_max_diesel`, `carbon_price`, `unserved_penalty`,
`events_per_year`, `sigma_max`, `shift_cost`, and the VPP and solar inputs.
Overrides apply to the raw assumptions before costs are annualized.

### Studies in `experiments/`

| Spec | Sweep |
|---|---|
| `carbon_sweep` | Carbon price 0 to 5,000 $/t (190 $/t is the EPA social cost), with bisection for the fully clean price |
| `battery_cost` | Li-ion build cost x 1.0, 0.85, 0.7, 0.55, 0.4 |
| `fuel_shortage` | Diesel running cost x 1 to 5 |
| `diesel_turbine_cap` | Diesel MW cap 0 to 20 |
| `unserved_penalty` | 35k to 540k $/MWh |
| `events_per_year` | 6 to 38 events per year |
| `all_sensitivities` | All of the above (fewer carbon points) in one batch, for the small-multiples figure |

No spec yet sweeps `shift_cost`, `sigma_max` or the VPP inputs
(`vpp_call_price`, `vpp_availability`, `vpp_yearly_fee`, `p_max_vpp`), although
the report cites shift costs of 30 and 600 $/MWh as sensitivities.

## Notes

- Capital cost is annualized with a 20-year life (`ASSET_LIFETIME_YEARS`) and
  the CSV cost of capital.
- Solar availability holds its 8 p.m. value for all later hours.
- `runs/legacy_inputs/` holds inputs from the earlier ad hoc workflow.
