# /// script
# requires-python = ">=3.11"
# dependencies = ["pandas>=2", "matplotlib>=3.8", "numpy"]
# ///
"""Cost breakdown charts (not for the poster).

    uv run scripts/cost_charts.py

Writes to selected_results/cost_breakdown/:

- carbon_sweep_cost_stack.png: annual cost by component at the report's six
  carbon prices (Table 5), from the all_sensitivities batch
- carbon_sweep_cost_area.png: the same split across the 51-point carbon sweep
  (0 to 5,000 $/t in 100 $/t steps), showing where the build mix steps
- base_case_cost.png: base-case annual cost by component ($M/yr and share)
- cost_per_kw.png: where the ~$95/kW-yr comes from (base-case cost per kW of
  data center load, built up component by component)

Every figure reads the solved batch outputs only.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def latest_batch(name: str) -> Path:
    """Most recent solved batch runs/<timestamp>_<name>."""
    found = sorted((ROOT / "runs").glob(f"*_{name}"))
    if not found:
        raise SystemExit(f"No runs/*_{name} batch: run prepare_inputs.py --spec experiments/{name}.toml first.")
    return found[-1]


SENS = latest_batch("all_sensitivities")
FINE = latest_batch("carbon_sweep")
OUT = ROOT / "selected_results" / "cost_breakdown"
LOAD_KW = 100_000  # 100 MW data center

INK, INK_2, GRID = "#191919", "#666666", "#e7e7e7"
# Components, in stack order (bottom to top). Diesel items share the blue
# family, iron-air keeps its aqua, carbon is orange as on the poster.
COMPONENTS = [
    ("diesel_build", "Diesel build (capex, O&M, tank)", "#257de0"),
    ("diesel_fuel", "Diesel fuel and running", "#84b9f3"),
    ("carbon", "Carbon cost", "#f47230"),
    ("ldes_build", "Iron-air build", "#00b894"),
    ("shift", "Load shifting", "#9c9c9c"),
]

plt.rcParams.update({
    "font.family": "sans-serif", "font.size": 10, "text.color": INK,
    "axes.labelcolor": INK_2, "axes.edgecolor": "#c2c2c2", "axes.titleweight": "bold",
    "axes.titlelocation": "left", "axes.titlesize": 12, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "axes.axisbelow": True,
    "grid.color": GRID, "xtick.color": INK_2, "ytick.color": INK_2,
    "legend.frameon": False, "figure.dpi": 150, "savefig.bbox": "tight",
    "savefig.facecolor": "white",
})


def components(batch: Path, case: str, row: pd.Series) -> dict[str, float]:
    """Split one case's annual cost by component, using capacity.csv for the
    per-resource build cost (power capex + fixed O&M + energy capex)."""
    cap = pd.read_csv(batch / "cases" / case / "capacity.csv").set_index("resource")
    build = cap.power_cost + cap.energy_cost
    parts = {
        "diesel_build": build["Diesel"],
        "diesel_fuel": cap.running_cost["Diesel"],
        "carbon": row.cost_carbon,
        "ldes_build": build["LDES"],
        "shift": row.cost_shift,
    }
    other = row.cost_total - sum(parts.values())
    assert abs(other) < 1.0, (case, other)  # every dollar is accounted for
    return parts


def carbon_rows(batch: Path) -> pd.DataFrame:
    s = pd.read_csv(batch / "summary.csv")
    s = s[s.swept_param == "carbon_price"].sort_values("swept_carbon_price")
    rows = []
    for _, r in s.iterrows():
        d = components(batch, r.case, r)
        d.update(price=r.swept_carbon_price, total=r.cost_total,
                 diesel_mw=round(r.power_mw_diesel, 6), ldes_mw=round(r.power_mw_ldes, 6))
        rows.append(d)
    return pd.DataFrame(rows)


def legend_below(ax, ncol=3):
    ax.legend(loc="upper left", bbox_to_anchor=(0, -0.14), ncol=ncol, fontsize=9,
              handlelength=1.2, columnspacing=1.2)


# ------------------------------------------------------------------ 1. stacked bars, report points
def carbon_stack(df: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(8, 4.6))
    x = np.arange(len(df))
    bottom = np.zeros(len(df))
    for key, label, color in COMPONENTS:
        v = df[key].to_numpy() / 1e6
        ax.bar(x, v, bottom=bottom, color=color, width=0.66, edgecolor="white", linewidth=1.5,
               label=label)
        bottom += v
    for xi, total, d, l in zip(x, df.total / 1e6, df.diesel_mw, df.ldes_mw):
        ax.annotate("${:.1f}M".format(total), (xi, total), xytext=(0, 4), textcoords="offset points",
                    ha="center", va="bottom", fontsize=10, fontweight="bold", color=INK)
        mix = "{:g} MW diesel".format(d) if l < 1e-6 else "{:g} diesel\n+ {:g} iron-air".format(d, l)
        ax.annotate(mix, (xi, 0), xytext=(0, -30), textcoords="offset points", ha="center",
                    va="top", fontsize=8, color=INK_2)
    ax.set_xticks(x, ["${:,.0f}/t".format(p) for p in df.price])
    ax.set_ylabel("Annual cost ($M/yr)")
    ax.set_ylim(0, df.total.max() / 1e6 * 1.12)
    ax.grid(axis="x", visible=False)
    ax.set_title("Where the money goes as the carbon price rises")
    ax.legend(loc="upper left", fontsize=9, handlelength=1.2)
    fig.text(0.01, -0.06, "Build mix under each bar. Carbon cost peaks at $1,900/t (32% of the total), "
             "then falls as iron-air replaces diesel.", fontsize=9, color=INK_2)
    fig.savefig(OUT / "carbon_sweep_cost_stack.png")
    plt.close(fig)


# ------------------------------------------------------------------ 2. stacked area, fine sweep
def carbon_area(df: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(8, 4.4))
    ys = [df[key].to_numpy() / 1e6 for key, _, _ in COMPONENTS]
    ax.stackplot(df.price, ys, colors=[c for _, _, c in COMPONENTS],
                 labels=[l for _, l, _ in COMPONENTS], edgecolor="white", linewidth=0.8)
    # Mark each step in the build mix.
    steps = df[(df.diesel_mw.diff() != 0) & (df.index > df.index[0])]
    for i, (_, r) in enumerate(steps.iterrows()):
        ax.axvline(r.price, color=INK, linewidth=1, linestyle=":")
        ax.annotate("from ${:,.0f}/t:\n{:g} diesel + {:g} iron-air".format(r.price, r.diesel_mw, r.ldes_mw),
                    (r.price, 20.6 - 2.1 * i), xytext=(4, 0),
                    textcoords="offset points", fontsize=8, color=INK, va="top")
    ax.set_xlim(0, df.price.max())
    ax.set_ylim(0, 21)
    ax.set_xlabel(r"Carbon price (\$/t CO$_2$)")
    ax.set_ylabel("Annual cost ($M/yr)")
    ax.set_title("Annual cost by component across the carbon sweep (100 $/t steps)")
    legend_below(ax)
    fig.savefig(OUT / "carbon_sweep_cost_area.png")
    plt.close(fig)


# ------------------------------------------------------------------ 3. base case breakdown
def base_case() -> dict:
    s = pd.read_csv(SENS / "summary.csv")
    b = s[s.swept_param == "base"].iloc[0]
    cap = pd.read_csv(SENS / "cases" / "base" / "capacity.csv").set_index("resource")
    d = cap.loc["Diesel"]
    items = [
        ("Diesel capex", b.cost_power_capex, "build"),
        ("Diesel fixed O&M", b.cost_power_fixed_om, "build"),
        ("Fuel tank", b.cost_energy_capex, "build"),
        ("Diesel fuel and running", b.cost_running, "operate"),
        ("Load shifting", b.cost_shift, "operate"),
    ]
    assert abs(sum(v for _, v, _ in items) - b.cost_total) < 1.0
    fig, ax = plt.subplots(figsize=(8, 3.4))
    labels = [n for n, _, _ in items]
    vals = np.array([v for _, v, _ in items]) / 1e6
    colors = ["#257de0" if g == "build" else "#84b9f3" for _, _, g in items]
    ax.barh(labels, vals, color=colors, height=0.62)
    ax.invert_yaxis()
    for y, v in enumerate(vals):
        ax.annotate("${:,.2f}M  ({:.0%})".format(v, v * 1e6 / b.cost_total), (v, y), xytext=(4, 0),
                    textcoords="offset points", va="center", fontsize=10, color=INK)
    ax.set_xlim(0, vals.max() * 1.35)
    ax.set_xlabel("$M/yr")
    ax.grid(axis="y", visible=False)
    build = sum(v for _, v, g in items if g == "build")
    ax.set_title("Base case: ${:.2f}M/yr for {:g} MW of diesel ({:.0%} of it is build cost)".format(
        b.cost_total / 1e6, d.power_mw, build / b.cost_total))
    handles = [plt.Rectangle((0, 0), 1, 1, color="#257de0"), plt.Rectangle((0, 0), 1, 1, color="#84b9f3")]
    ax.legend(handles, ["Build (stage 1)", "Operate (stage 2, expected over 19 events)"],
              loc="lower right", fontsize=9)
    fig.text(0.01, -0.04, "{:g} MW diesel with {:g} MWh of fuel (9 h); delivers {:,.0f} MWh/yr, emits {:,.0f} t "
             "CO2/yr; shifts {:,.0f} MWh/yr; no unserved load.".format(
                 d.power_mw, d.energy_mwh, d.delivered_mwh, d.emissions_t, b.shifted_mwh),
             fontsize=9, color=INK_2)
    fig.savefig(OUT / "base_case_cost.png")
    plt.close(fig)
    return dict(b=b, d=d, items=items)


# ------------------------------------------------------------------ 4. the $95/kW-yr build-up
def cost_per_kw(base: dict) -> None:
    b, d = base["b"], base["d"]
    mw = d.power_mw
    capex_per_kw = b.cost_power_capex / (mw * 1000)          # $/kW-yr of diesel = 630 x CRF
    crf = capex_per_kw / 630.0
    notes = {
        "Diesel capex": "{:g} MW x $630/kW x CRF {:.4f}".format(mw, crf),
        "Diesel fixed O&M": "{:g} MW x $22.5/kW-yr".format(mw),
        "Fuel tank": "{:g} MWh x $0.5/kWh x CRF".format(d.energy_mwh),
        "Diesel fuel and running": "{:,.0f} MWh/yr x $291/MWh".format(d.delivered_mwh),
        "Load shifting": "{:,.0f} MWh/yr x $10/MWh".format(b.shifted_mwh),
    }
    names = [n for n, _, _ in base["items"]]
    per_kw = np.array([v for _, v, _ in base["items"]]) / LOAD_KW
    total = per_kw.sum()

    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    start = np.concatenate([[0], np.cumsum(per_kw)[:-1]])
    x = np.arange(len(names) + 1)
    colors = ["#257de0", "#257de0", "#257de0", "#84b9f3", "#9c9c9c"]
    ax.bar(x[:-1], per_kw, bottom=start, color=colors, width=0.62, edgecolor="white")
    ax.bar(x[-1], total, color=INK, width=0.62)
    for xi, s0, v, n in zip(x, start, per_kw, names):
        ax.annotate("${:.1f}".format(v), (xi, s0 + v), xytext=(0, 3), textcoords="offset points",
                    ha="center", va="bottom", fontsize=10, fontweight="bold", color=INK)
        ax.annotate(notes[n].replace(" x $", "\nx $", 1), (xi, 0), xytext=(0, -46),
                    textcoords="offset points", ha="center", va="top", fontsize=8, color=INK_2)
        if xi < len(names) - 1:
            ax.plot([xi + 0.31, xi + 0.69], [s0 + v, s0 + v], color="#9c9c9c", linewidth=1)
    ax.plot([x[-2] + 0.31, x[-1] - 0.31], [total, total], color="#9c9c9c", linewidth=1)
    ax.annotate("${:.2f}/kW-yr".format(total), (x[-1], total), xytext=(0, 3),
                textcoords="offset points", ha="center", va="bottom", fontsize=11, fontweight="bold")
    ax.set_xticks(x, [n.replace(" and ", " &\n").replace("Diesel ", "Diesel\n") for n in names] + ["Total"],
                  fontsize=9)
    ax.set_ylabel("$/kW-yr of data center load")
    ax.set_ylim(0, total * 1.25)
    ax.grid(axis="x", visible=False)
    ax.set_title("Where ~$95/kW-yr comes from: base-case cost / 100,000 kW of load")
    fig.text(0.01, -0.13,
             "${:,.0f}/yr / 100,000 kW = ${:.2f}/kW-yr. Per kW of diesel actually built ({:g} MW) "
             "the same cost is ${:.0f}/kW-yr.".format(b.cost_total, total, mw,
                                                     b.cost_total / (mw * 1000)),
             fontsize=9, color=INK_2)
    fig.savefig(OUT / "cost_per_kw.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    carbon_stack(carbon_rows(SENS))
    carbon_area(carbon_rows(FINE))
    cost_per_kw(base_case())
    print("wrote", OUT)


if __name__ == "__main__":
    main()
