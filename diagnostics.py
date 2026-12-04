# /// script
# requires-python = ">=3.11"
# dependencies = ["pandas>=2", "matplotlib>=3.8", "numpy"]
# ///
"""Figures for solved batches.

    uv run diagnostics.py runs/<batch> [runs/<batch2> ...] [--cases all|none|<name>,<name>]

Batch figures go to runs/<batch>/figures/:

- scenario_set.png: every scenario as a segment from start to end hour (x),
  at its depth (y), stacked by scenario index (z)
- carbon_clean_energy_share.png (primary) and carbon_clean_capacity_share.png:
  clean share vs carbon price, if the batch sweeps carbon_price
- sensitivity_power_mw.png and sensitivity_energy_mwh.png: installed capacity by
  resource for each swept parameter (one panel per parameter)

Case figures go to runs/<batch>/cases/<case>/figures/: capacity, cost
components, hourly dispatch and state of charge for three representative
scenarios, and event operating cost by duration x depth.

Every figure reads only the CSV/JSON outputs, so figures can be redrawn without
re-solving.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402

# Chart chrome and a fixed categorical order (reference palette slots 1-5).
# A resource keeps its colour in every figure.
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
RESOURCES = ["Diesel", "BESS", "LDES", "PV", "VPP"]
RESOURCE_COLORS = dict(zip(RESOURCES, ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]))
RESOURCE_LABELS = {
    "Diesel": "Diesel",
    "BESS": "Li-ion battery",
    "LDES": "Iron-air (100 h)",
    "PV": "Solar PV",
    "VPP": "VPP contract",
}
UNSERVED_COLOR = "#474747"
SHIFT_COLOR = "#c2c2c2"
SINGLE_COLOR = "#257de0"

PARAM_LABELS = {
    "carbon_price": "Carbon price ($/t CO2)",
    "battery_cost_scale": "Li-ion build cost (x base)",
    "diesel_running_cost_scale": "Diesel running cost (x base)",
    "p_max_diesel": "Diesel turbine cap (MW)",
    "unserved_penalty": "Unserved energy cost ($/MWh)",
    "events_per_year": "Curtailment events per year",
    "sigma_max": "Max load shift (share)",
    "shift_cost": "Load shift cost ($/MWh)",
    "vpp_call_price": "VPP call price ($/MWh)",
    "vpp_yearly_fee": "VPP yearly fee ($/kW-yr)",
    "vpp_availability": "VPP availability at start",
    "p_max_solar": "Solar cap (MW)",
    "p_max_vpp": "VPP cap (MW)",
    "e_max_diesel": "Diesel fuel cap (MWh)",
}
COST_LABELS = [
    ("cost_power_capex", "Power capex"),
    ("cost_power_fixed_om", "Fixed O&M / VPP fee"),
    ("cost_energy_capex", "Energy capex"),
    ("cost_running", "Running (fuel, VPP calls)"),
    ("cost_carbon", "Carbon"),
    ("cost_shift", "Load shift"),
    ("cost_unserved", "Unserved energy"),
]

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.size": 9,
        "text.color": INK,
        "axes.labelcolor": INK_2,
        "axes.edgecolor": AXIS,
        "axes.titlecolor": INK,
        "axes.titlesize": 10,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.color": INK_2,
        "ytick.color": INK_2,
        "legend.frameon": False,
        "legend.labelcolor": INK_2,
        "figure.dpi": 150,
        "savefig.bbox": "tight",
        "savefig.facecolor": "white",
    }
)


def _money(x: float, _pos=None) -> str:
    for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(x) >= scale:
            return "${:,.1f}{}".format(x / scale, suffix)
    return "${:,.0f}".format(x)


def _value_label(x: float) -> str:
    if abs(x) >= 1000:
        return "{:,.0f}".format(x)
    return "{:g}".format(round(x, 3))


def _save(fig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


# --------------------------------------------------------------------------
# Batch figures
# --------------------------------------------------------------------------


def plot_scenario_set(batch: Path) -> None:
    scenarios = pd.read_csv(batch / "scenarios.csv")
    fig = plt.figure(figsize=(7, 5.5))
    ax = fig.add_subplot(projection="3d")
    for row in scenarios.itertuples():
        ax.plot(
            [row.start_hour, row.end_hour],
            [row.depth, row.depth],
            [row.scenario, row.scenario],
            color=SINGLE_COLOR,
            linewidth=1.5,
            solid_capstyle="round",
        )
    hours = range(int(scenarios.start_hour.min()), int(scenarios.end_hour.max()) + 1, 2)
    ax.set_xticks(list(hours))
    ax.set_xticklabels(["{:02d}:00".format(h % 24) for h in hours])
    ax.set_yticks(sorted(scenarios.depth.unique()))
    ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.set_xlabel("Time (event start to end)")
    ax.set_ylabel("Depth (share of load curtailed)")
    ax.set_zlabel("Scenario index")
    ax.set_title(
        "Curtailment scenario set ({} events, equally weighted)".format(len(scenarios))
    )
    ax.view_init(elev=22, azim=-60)
    _save(fig, batch / "figures" / "scenario_set.png")


def plot_carbon_sweep(batch: Path, summary: pd.DataFrame, info: dict) -> None:
    col = "swept_carbon_price"
    if col not in summary:
        return
    sweep = summary[summary.swept_param == "carbon_price"].sort_values(col)
    if sweep.empty:
        return
    bisect_path = batch / "bisect.json"
    bisect = json.loads(bisect_path.read_text()) if bisect_path.exists() else None
    reference = 190.0  # EPA social cost of carbon (CSV Range high)

    for metric, title, name in (
        (
            "clean_energy_share",
            "Clean share of backup energy delivered vs carbon price",
            "carbon_clean_energy_share.png",
        ),
        (
            "clean_capacity_share",
            "Clean share of installed capacity (MW) vs carbon price",
            "carbon_clean_capacity_share.png",
        ),
    ):
        fig, ax = plt.subplots(figsize=(7, 3.8))
        ax.plot(
            sweep[col], sweep[metric], color=SINGLE_COLOR, linewidth=2, marker="o", markersize=4
        )
        ax.set_ylim(-0.03, 1.05)
        ax.set_xlim(left=0)
        ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
        ax.set_xlabel("Carbon price ($/t CO2)")
        ax.set_ylabel("Clean share")
        ax.set_title(title)
        ax.axvline(reference, color=AXIS, linewidth=1, linestyle="--")
        ax.annotate(
            "EPA social cost\n190 $/t",
            (reference, 1.0),
            xytext=(4, -2),
            textcoords="offset points",
            color=INK_2,
            fontsize=8,
            va="top",
        )
        if bisect and bisect.get("field") == "carbon_price":
            if bisect.get("reached"):
                price = bisect["value"]
                ax.axvline(price, color=INK, linewidth=1)
                ax.annotate(
                    "Fully clean build at\n{:,.0f} $/t".format(price),
                    (price, 0.05),
                    xytext=(4, 0),
                    textcoords="offset points",
                    color=INK,
                    fontsize=8,
                )
            else:
                ax.text(
                    0.99,
                    0.96,
                    "No fully clean build up to {:,.0f} $/t".format(max(bisect["bracket"])),
                    transform=ax.transAxes,
                    ha="right",
                    va="top",
                    color=INK_2,
                    fontsize=8,
                )
        _save(fig, batch / "figures" / name)


def plot_sensitivity_capacity(batch: Path, summary: pd.DataFrame, info: dict) -> None:
    single = summary[
        (summary.swept_param != "base") & ~summary.swept_param.str.contains(r"\+", regex=True)
    ]
    params = list(dict.fromkeys(single.swept_param))
    if not params:
        return
    base_values = info.get("base_values", {})

    for prefix, unit, name in (
        ("power_mw_", "MW", "sensitivity_power_mw.png"),
        ("energy_mwh_", "MWh", "sensitivity_energy_mwh.png"),
    ):
        resources = [r for r in RESOURCES if prefix + r.lower() in summary]
        if all(summary[prefix + r.lower()].fillna(0).abs().max() < 1e-6 for r in resources):
            continue
        ncols = min(3, len(params))
        nrows = int(np.ceil(len(params) / ncols))
        fig, axes = plt.subplots(
            nrows, ncols, figsize=(3.4 * ncols, 2.9 * nrows), squeeze=False, sharey=True
        )
        for ax, param in zip(axes.flat, params):
            rows = single[single.swept_param == param].sort_values("swept_" + param)
            x = np.arange(len(rows))
            bottom = np.zeros(len(rows))
            for r in resources:
                values = rows[prefix + r.lower()].fillna(0).to_numpy()
                ax.bar(
                    x,
                    values,
                    bottom=bottom,
                    color=RESOURCE_COLORS[r],
                    width=0.7,
                    edgecolor="white",
                    linewidth=1,
                    label=RESOURCE_LABELS[r],
                )
                bottom += values
            values = rows["swept_" + param].to_numpy()
            ax.set_xticks(x)
            ax.set_xticklabels([_value_label(v) for v in values], rotation=0)
            base = base_values.get(param)
            for tick, v in zip(ax.get_xticklabels(), values):
                if base is not None and np.isclose(v, base):
                    tick.set_fontweight("bold")
                    tick.set_color(INK)
            ax.set_xlabel(PARAM_LABELS.get(param, param))
            ax.grid(axis="x", visible=False)
            ax.set_title(PARAM_LABELS.get(param, param).split(" (")[0], fontsize=9)
        for ax in axes.flat[len(params):]:
            ax.set_visible(False)
        for ax in axes[:, 0]:
            ax.set_ylabel("Installed {}".format(unit))
        handles, labels = axes.flat[0].get_legend_handles_labels()
        fig.legend(handles, labels, loc="upper center", ncol=len(resources),
                   bbox_to_anchor=(0.5, 1.02))
        fig.suptitle(
            "Installed {} by resource across sensitivities (bold tick = base value)".format(
                "power" if unit == "MW" else "energy"
            ),
            x=0.01, ha="left", y=1.08, fontweight="bold", fontsize=11,
        )
        fig.tight_layout()
        _save(fig, batch / "figures" / name)


# --------------------------------------------------------------------------
# Case figures
# --------------------------------------------------------------------------


def representative_scenarios(scen: pd.DataFrame) -> list[int]:
    """Highest annual operating cost, longest duration, deepest curtailment
    (same rule as display_diagnostics in the notebook)."""
    picks = [
        scen.loc[scen.annual_operating_cost.idxmax(), "scenario"],
        scen.loc[scen.duration_h.idxmax(), "scenario"],
        scen.loc[scen.depth.idxmax(), "scenario"],
    ]
    return list(dict.fromkeys(int(p) for p in picks))


def plot_case(case_dir: Path) -> None:
    out = case_dir / "figures"
    summary = json.loads((case_dir / "summary.json").read_text())
    capacity = pd.read_csv(case_dir / "capacity.csv")
    dispatch = pd.read_csv(case_dir / "dispatch.csv")
    scen = pd.read_csv(case_dir / "scenario_results.csv")
    soc = pd.read_csv(case_dir / "soc.csv")
    case = case_dir.name

    # Capacity: MW and MWh by resource.
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8, 2.8))
    for ax, column, unit in ((ax1, "power_mw", "MW"), (ax2, "energy_mwh", "MWh")):
        ax.barh(
            [RESOURCE_LABELS.get(r, r) for r in capacity.resource],
            capacity[column],
            color=[RESOURCE_COLORS.get(r, SINGLE_COLOR) for r in capacity.resource],
            height=0.6,
        )
        ax.invert_yaxis()
        ax.set_xlabel(unit)
        ax.grid(axis="y", visible=False)
        for y, v in enumerate(capacity[column]):
            if v > 1e-6:
                ax.annotate("{:,.1f}".format(v), (v, y), xytext=(3, 0),
                            textcoords="offset points", va="center", color=INK, fontsize=8)
    ax1.set_title("Power built")
    ax2.set_title("Energy built")
    ax2.set_yticklabels([])
    fig.suptitle(case, x=0.01, ha="left", color=INK_2, fontsize=8, y=1.02)
    _save(fig, out / "capacity.png")

    # Cost components.
    labels = [label for key, label in COST_LABELS]
    values = [summary.get(key) or 0.0 for key, label in COST_LABELS]
    fig, ax = plt.subplots(figsize=(6, 2.8))
    ax.barh(labels, values, color=SINGLE_COLOR, height=0.6)
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(FuncFormatter(_money))
    ax.grid(axis="y", visible=False)
    for y, v in enumerate(values):
        if v > 0:
            ax.annotate(_money(v), (v, y), xytext=(3, 0), textcoords="offset points",
                        va="center", color=INK, fontsize=8)
    ax.set_title("Annual cost components (total {})".format(_money(summary["cost_total"])))
    fig.suptitle(case, x=0.01, ha="left", color=INK_2, fontsize=8, y=1.02)
    _save(fig, out / "costs.png")

    # Event operating cost by duration x depth, one panel per start hour.
    starts = sorted(scen.start_hour.unique())
    vmax = scen.event_operating_cost.max()
    fig, axes = plt.subplots(1, len(starts), figsize=(3 * len(starts) + 0.8, 2.8), sharey=True)
    axes = np.atleast_1d(axes)
    for ax, start in zip(axes, starts):
        grid = scen[scen.start_hour == start].pivot(
            index="depth", columns="duration_h", values="event_operating_cost"
        )
        image = ax.imshow(grid.to_numpy(), cmap="Blues", vmin=0, vmax=vmax or 1,
                          aspect="auto", origin="lower")
        ax.set_xticks(range(len(grid.columns)), [str(c) for c in grid.columns])
        ax.set_yticks(range(len(grid.index)), ["{:.0%}".format(d) for d in grid.index])
        ax.set_xlabel("Duration (h)")
        ax.set_title("Start {:02d}:00".format(int(start)), fontsize=9)
        ax.grid(False)
    axes[0].set_ylabel("Depth")
    bar = fig.colorbar(image, ax=axes.tolist(), format=FuncFormatter(_money), shrink=0.9)
    bar.set_label("Operating cost per event", color=INK_2)
    fig.suptitle("Operating cost per event occurrence  |  " + case, x=0.01, ha="left",
                 fontweight="bold", fontsize=10, y=1.04)
    _save(fig, out / "event_cost_heatmap.png")

    # Hourly dispatch and state of charge for representative scenarios.
    resource_cols = [r for r in RESOURCES if r + "_mw" in dispatch]
    built_storage = capacity[(capacity.energy_mwh > 1e-6)].resource.tolist()
    for scenario in representative_scenarios(scen):
        info = scen[scen.scenario == scenario].iloc[0]
        rows = dispatch[dispatch.scenario == scenario].sort_values("t")
        has_soc = bool(built_storage)
        fig, axes = plt.subplots(
            2 if has_soc else 1, 1, figsize=(7, 5.2 if has_soc else 3.2), sharex=True,
            squeeze=False,
        )
        ax = axes[0, 0]
        x = np.arange(len(rows))
        bottom = np.zeros(len(rows))
        layers = [(r + "_mw", RESOURCE_LABELS[r], RESOURCE_COLORS[r], None) for r in resource_cols]
        layers += [
            ("unserved_mw", "Unserved", UNSERVED_COLOR, "////"),
            ("shift_mw", "Load shifted", SHIFT_COLOR, None),
        ]
        for column, label, color, hatch in layers:
            values = rows[column].to_numpy()
            if np.all(values < 1e-6):
                continue
            ax.bar(x, values, bottom=bottom, color=color, hatch=hatch, width=0.8,
                   edgecolor="white", linewidth=1, label=label)
            bottom += values
        ax.step(
            np.append(x - 0.5, x[-1] + 0.5),
            np.append(rows.curtailment_mw.to_numpy(), rows.curtailment_mw.iloc[-1]),
            where="post", color=INK, linewidth=1.5, label="Curtailment (depth x load)",
        )
        ax.set_ylabel("MW")
        ax.grid(axis="x", visible=False)
        ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0))
        ax.set_title(
            "Scenario {}: start {:02d}:00, {} h, depth {:.0%}".format(
                scenario, int(info.start_hour), int(info.duration_h), info.depth
            )
        )
        if has_soc:
            ax_soc = axes[1, 0]
            for resource in built_storage:
                trace = soc[(soc.scenario == scenario) & (soc.resource == resource)]
                ax_soc.plot(trace.step - 0.5, trace.soc_mwh, color=RESOURCE_COLORS[resource],
                            linewidth=2, label=RESOURCE_LABELS[resource])
            ax_soc.set_ylabel("Energy remaining (MWh)")
            ax_soc.set_ylim(bottom=0)
            ax_soc.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0))
            ax_soc.set_title("Fuel / state of charge", fontsize=9)
        last = axes[-1, 0]
        last.set_xticks(x, ["{:02d}:00".format(int(h)) for h in rows.hour])
        last.set_xlabel("Hour")
        fig.suptitle(case, x=0.01, ha="left", color=INK_2, fontsize=8, y=1.0)
        fig.tight_layout()
        _save(fig, out / "dispatch_scenario_{:02d}.png".format(scenario))


def run(batch: Path, cases: str) -> None:
    info = json.loads((batch / "batch.json").read_text())
    summary_path = batch / "summary.csv"
    if not summary_path.exists():
        raise SystemExit("{} has no summary.csv; run scripts/run_batch.jl first".format(batch))
    summary = pd.read_csv(summary_path)
    plot_scenario_set(batch)
    plot_carbon_sweep(batch, summary, info)
    plot_sensitivity_capacity(batch, summary, info)

    case_dirs = sorted(
        p for p in (batch / "cases").iterdir() if (p / "summary.json").exists()
    )
    if cases == "none":
        case_dirs = []
    elif cases != "all":
        wanted = set(cases.split(","))
        case_dirs = [p for p in case_dirs if p.name in wanted]
    for case_dir in case_dirs:
        plot_case(case_dir)
    print("{}: batch figures + {} case(s) -> figures/".format(batch.name, len(case_dirs)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw figures for solved batches.")
    parser.add_argument("batches", nargs="+", type=Path)
    parser.add_argument("--cases", default="all",
                        help="all (default), none, or comma-separated case names")
    args = parser.parse_args()
    for batch in args.batches:
        run(batch.resolve(), args.cases)


if __name__ == "__main__":
    main()
