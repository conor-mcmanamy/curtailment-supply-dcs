# Selected results

Figures and tables kept from solved batches, so they can be read without
re-running the model (`runs/` is not committed).

| Folder | What it holds | Made by |
|---|---|---|
| `report_tables/` | LaTeX of report Tables 4, 5 and 6 | `scripts/report_tables.py` from the `report_runs`, `all_sensitivities` and `report_extras` batches |
| `all_sensitivities/figures/` | Scenario set, installed MW and MWh across every sensitivity, clean share vs carbon price | `diagnostics.py` on the `all_sensitivities` batch |
| `all_sensitivities/cases/base/figures/` | Base case: capacity, costs, cost by event, dispatch in three sample events | `diagnostics.py` on the same batch |
| `cost_breakdown/` | Annual cost by component, base case and across carbon prices | `scripts/cost_charts.py` from the `all_sensitivities` and `carbon_sweep` batches |

Per-case figures for the other sensitivity cases are left out; run
`diagnostics.py runs/<batch>` to draw them.

To refresh the batch figures after a new run, copy the new PNGs over:

```sh
rm -r selected_results/all_sensitivities
(cd runs/<batch> && find ./figures ./cases/base -name "*.png" -exec rsync -R {} ../../selected_results/all_sensitivities/ \;)
```
