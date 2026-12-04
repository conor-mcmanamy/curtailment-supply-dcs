# Selected results

Figures copied from solved batches in `runs/` (which is gitignored) so they can
be shared and versioned. Each subfolder mirrors its batch's layout:
`figures/` holds the batch figures and `cases/<case>/figures/` the per-case
figures.

| Folder | Source batch | Spec |
|---|---|---|
| `all_sensitivities/` | `runs/20261203_225131_all_sensitivities` | `experiments/all_sensitivities.toml` |

To refresh after a new run, replace the folder with the new batch's PNGs:

```sh
rm -r selected_results/all_sensitivities
(cd runs/<batch> && find . -name "*.png" -exec rsync -R {} ../../selected_results/all_sensitivities/ \;)
```
