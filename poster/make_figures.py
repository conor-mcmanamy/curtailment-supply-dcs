# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib>=3.8", "pandas>=2"]
# ///
"""Poster figures, sized in inches at poster scale so font sizes are the
printed sizes.

    uv run poster/make_figures.py

- figures/model.png: the optimization model (report section 3.9)
- figures/sensitivity_power_<sixth>.png: installed MW across sensitivities, one
  file per candidate sixth panel (sigma_max, p_max_vpp, unserved_penalty)
- figures/carbon_clean_share.png: clean share of backup energy and carbon share
  of total cost vs carbon
  price (report Table 5 definition), from the all_sensitivities batch
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import PercentFormatter  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "figures" / "model.png"
def latest_batch(name):
    """Most recent solved batch runs/<timestamp>_<name>."""
    found = sorted((HERE.parent / "runs").glob(f"*_{name}"))
    if not found:
        raise SystemExit(f"No runs/*_{name} batch: run prepare_inputs.py --spec experiments/{name}.toml first.")
    return found[-1]


BATCH = latest_batch("all_sensitivities")
W, H = 14.2, 6.55
EQ = 25          # equation size (pt)
LAB = 20         # label size (pt)
NAVY = "#004D90"
GREY = "#555555"

plt.rcParams.update({"mathtext.fontset": "stix", "font.family": "STIXGeneral"})

fig = plt.figure(figsize=(W, H))
ax = fig.add_axes([0, 0, 1, 1])
ax.set_axis_off()
ax.set_xlim(0, W)
ax.set_ylim(H, 0)

x_kw, x_eq, x_lab = 0.05, 0.95, 10.0


def eq(y, tex, x=x_eq, size=EQ):
    ax.text(x, y, tex, fontsize=size, va="center", ha="left", color="black")


def lab(y, text, color=NAVY, bold=True):
    ax.text(x_lab, y, text, fontsize=LAB, va="center", ha="left", color=color,
            fontweight="bold" if bold else "normal", family="DejaVu Sans")


y = 0.45
ax.text(x_kw, y, r"$\min$", fontsize=EQ, va="center")
eq(y, r"$\sum_{g}\left(C^{P}_{g}P_{g} + C^{E}_{g}E_{g}\right)$")
lab(y, "Stage 1: build")
ax.text(x_lab, y + 0.42, "annualized MW and MWh", fontsize=LAB - 3, va="center", color=GREY, family="DejaVu Sans")
y += 1.05
eq(y, r"$+\ N\sum_{\omega}w_{\omega}\sum_{t}\left[\sum_{g}\left(\pi^{\mathrm{MC}}_{g}+\pi^{c}e_{g}\right)\theta_{g,\omega,t}"
      r" + \pi^{\mathrm{UE}}u_{\omega,t} + \pi^{\mathrm{S}}\sigma_{\omega,t}D_{\omega,t}\right]$", x=x_eq + 0.1)
lab(y, "Stage 2: operate")
ax.text(x_lab, y + 0.42, "expected cost of 84 events", fontsize=LAB - 3,
        va="center", color=GREY, family="DejaVu Sans")

y += 1.25
ax.plot([0.05, W - 0.05], [y - 0.55, y - 0.55], color="#9DB7CF", linewidth=1.2)
ax.text(x_kw, y, "s.t.", fontsize=EQ, va="center")
rows = [
    (r"$(\kappa_{\omega,t}-\sigma_{\omega,t})\,D_{\omega,t} = \sum_{g}\theta_{g,\omega,t} + u_{\omega,t}$",
     "Power balance"),
    (r"$0 \leq \theta_{g,\omega,t} \leq \alpha_{g,\omega,t}\,P_{g}$",
     "Availability (solar, VPP)"),
    (r"$b^{E}_{g,\omega,1} = E_{g},\quad b^{E}_{g,\omega,t+1} = b^{E}_{g,\omega,t} - \theta_{g,\omega,t}/\eta_{g}$",
     "Fuel / charge use"),
    (r"$0 \leq b^{E}_{g,\omega,t} \leq E_{g},\quad E_{g} = H_{g}P_{g}$",
     "Energy limits (iron-air: 100 h)"),
    (r"$P_{g} \leq P^{\mathrm{max}}_{g},\ \ E_{g} \leq E^{\mathrm{max}}_{g},\ \ 0 \leq \sigma_{\omega,t} \leq \sigma^{\mathrm{max}},\ \ u_{\omega,t} \geq 0$",
     "Build and shift limits"),
]
for tex, text in rows:
    eq(y, tex)
    lab(y, text, color="black", bold=False)
    y += 0.82

OUT.parent.mkdir(exist_ok=True)
fig.savefig(OUT, dpi=300, transparent=True)
print("wrote", OUT, "last row y =", round(y - 0.82, 2), "of", H)


# ---------------------------------------------------------------- shared data
EXTRA = latest_batch("report_extras")   # sigma_max, VPP sweeps
summary = pd.read_csv(BATCH / "summary.csv")
extra = pd.read_csv(EXTRA / "summary.csv")
TEAL = "#00a886"      # iron-air / clean (categorical slot 3)
BLUE = "#257de0"      # diesel (slot 1)
ORANGE = "#f47230"    # carbon cost share (slot 2)
INK = "#222222"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 20,
                     "axes.spines.top": False, "axes.spines.right": False})


def finish(ax):
    ax.tick_params(colors=INK)
    ax.set_axisbelow(True)


# ---------------------------------------------------------------- carbon sweep
sweep = summary[summary.swept_param == "carbon_price"].sort_values("swept_carbon_price")
x = sweep.swept_carbon_price.to_numpy()
clean = sweep.clean_energy_share.to_numpy()
carbon_cost = (sweep.cost_carbon / sweep.cost_total).to_numpy()
fig, ax = plt.subplots(figsize=(8.2, 4.4))
ax.plot(x, clean, color=TEAL, linewidth=4, marker="o", markersize=11, zorder=3)
ax.plot(x, carbon_cost, color=ORANGE, linewidth=3.5, marker="s", markersize=10, zorder=3)
# Label the clean share past the crossing only (the 29% point sits where the lines cross).
for xi, yi in zip(x, clean):
    if yi > 0.5:
        ax.annotate("{:.0%}".format(yi), (xi, yi), xytext=(-12, 6), textcoords="offset points",
                    ha="right", va="bottom", fontsize=20, fontweight="bold", color=INK)
peak = carbon_cost.argmax()
ax.annotate("{:.0%}".format(carbon_cost[peak]), (x[peak], carbon_cost[peak]), xytext=(0, 12),
            textcoords="offset points", ha="center", va="bottom", fontsize=20, fontweight="bold",
            color=INK)
# Direct series labels at the right end (text in ink; the line beside it carries the colour)
ax.text(1980, 0.63, "Clean share of\nbackup energy", ha="right", va="center", fontsize=17, color=INK)
ax.text(3800, 0.29, "Carbon share of\ntotal cost", ha="left", va="bottom", fontsize=18, color=INK)
ax.axvline(190, color="#8c8c8c", linewidth=2, linestyle="--", zorder=1)
ax.annotate("EPA social cost\n\\$190/t", (190, 1.0), xytext=(10, 0), textcoords="offset points",
            va="top", fontsize=17, color=GREY)
ax.set_ylim(-0.03, 1.05)
ax.set_xlim(-150, 5300)
ax.set_xticks([0, 1000, 2000, 3000, 4000, 5000], ["0", "1k", "2k", "3k", "4k", "5k"])
ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
ax.set_xlabel(r"Carbon price (\$/t CO$_2$)", color=INK)
ax.set_ylabel("Share", color=INK)
ax.grid(axis="y", color="#d9d9d9", linewidth=1)
finish(ax)
fig.tight_layout()
out = HERE / "figures" / "carbon_clean_share.png"
fig.savefig(out, dpi=300, transparent=True)
plt.close(fig)
print("wrote", out, "carbon cost share:", [round(v, 3) for v in carbon_cost])

# ---------------------------------------------------------------- sensitivity small multiples
# Order requested for the poster: top row carbon, diesel cap, diesel running cost;
# bottom row Li-ion cost, events per year, then one of SIXTH_OPTIONS.
def k(v):
    return "{:g}k".format(v / 1000)


PANELS = {
    "carbon_price": ("Carbon price (\\$/t CO₂)", summary, None, lambda v: "{:,.0f}".format(v) if v < 1000 else "{:g}k".format(v / 1000), 0),
    "p_max_diesel": ("Cap on diesel power (MW)", summary, None, lambda v: "{:g}".format(v), None),
    "diesel_running_cost_scale": ("Diesel running cost", summary, None, lambda v: "{:g}×".format(v), 1),
    "battery_cost_scale": ("Li-ion build cost", summary, None, lambda v: "{:g}×".format(v), 1),
    "events_per_year": ("Events per year", summary, None, lambda v: "{:g}".format(v), 19),
    "sigma_max": ("Max share of load shifted", extra, None, lambda v: "{:.0%}".format(v), 0.1),
    "p_max_vpp": ("Max VPP contract (MW)", extra, None, lambda v: "{:g}".format(v), 20),
    "unserved_penalty": ("Unserved-load penalty", summary, None, lambda v: "\\${:g}k".format(v / 1000), 35000),
}
FIXED = ["carbon_price", "p_max_diesel", "diesel_running_cost_scale", "battery_cost_scale",
         "events_per_year"]
SIXTH_OPTIONS = ["sigma_max", "p_max_vpp", "unserved_penalty"]
STACK = [("diesel", "Diesel", BLUE), ("ldes", "Iron-air (100 h)", TEAL),
         ("bess", "Li-ion", "#f47230"), ("pv", "Solar PV", "#f2a600"), ("vpp", "VPP", "#ee7fac")]
FW, FH = 14.15, 8.79   # placed size on the poster (inches)

for sixth in SIXTH_OPTIONS:
    fig, axes = plt.subplots(2, 3, figsize=(FW, FH), sharey=True)
    for ax, param in zip(axes.flat, FIXED + [sixth]):
        title, data, _, fmt, base = PANELS[param]
        rows = data[data.swept_param == param].sort_values("swept_" + param)
        vals = rows["swept_" + param].to_numpy()
        xs = range(len(rows))
        bottom = [0.0] * len(rows)
        for key, label, color in STACK:
            h = rows["power_mw_" + key].fillna(0).to_numpy()
            if h.max() < 1e-6:
                continue
            ax.bar(xs, h, bottom=bottom, color=color, width=0.72, edgecolor="white",
                   linewidth=1.5, label=label)
            bottom = [b + v for b, v in zip(bottom, h)]
        labels = [fmt(v) for v in vals]
        if len(vals) > 6:   # thin crowded axes, keep first, last and every other
            labels = [l if (i % 2 == 0 or i == len(vals) - 1) else "" for i, l in enumerate(labels)]
        ax.set_xticks(list(xs), labels, fontsize=17)
        for tick, v in zip(ax.get_xticklabels(), vals):
            if base is not None and abs(v - base) < 1e-9:
                tick.set_fontweight("bold")
        ax.set_title(title, fontsize=19, fontweight="bold", loc="left", color=INK)
        ax.set_ylim(0, 105)
        ax.set_yticks([0, 25, 50, 75, 100])
        ax.grid(axis="y", color="#e3e3e3", linewidth=1)
        ax.tick_params(axis="y", labelsize=17)
        finish(ax)
    for ax in axes[:, 0]:
        ax.set_ylabel("Installed MW", fontsize=18, color=INK)
    handles = [plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=TEAL)]
    fig.legend(handles, ["Diesel", "Iron-air (100 h)"], loc="upper left", ncol=2, fontsize=19,
               bbox_to_anchor=(0.0, 1.0), frameon=False, handlelength=1.2)
    fig.text(0.99, 0.975, "Li-ion, solar PV and VPP are never built  ·  bold tick = base case",
             ha="right", va="center", fontsize=16, color=GREY)
    fig.tight_layout(rect=(0, 0, 1, 0.94), h_pad=1.6, w_pad=1.2)
    out = HERE / "figures" / "sensitivity_power_{}.png".format(sixth)
    fig.savefig(out, dpi=300, facecolor="white")
    plt.close(fig)
    print("wrote", out)
