# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Convert input_assumptions.csv into model-ready inputs for a batch of cases.

    uv run prepare_inputs.py                                   # base case only
    uv run prepare_inputs.py --spec experiments/carbon_sweep.toml

Each call creates ``runs/<YYYYMMDD_HHMMSS>_<name>/`` with:

    batch.json                 spec, git commit, assumptions hash, case list
    scenarios.csv              scenario set (shared by every case)
    input_assumptions.csv      copy of the assumptions used
    cases/<case>/inputs.json   model data for the Julia runner
    cases/<case>/case.json     the overrides that define the case

Solve the batch with ``julia --project scripts/run_batch.jl runs/<batch>``.

A spec sweeps named parameters (see ``PARAMETERS``). Every override is applied
to the raw assumptions before costs are annualized, so derived values (C^P,
C^E) stay consistent. Spec format::

    name = "carbon_sweep"
    description = "..."
    mode = "one_at_a_time"        # or "grid" (Cartesian product of sweeps)
    include_base = true           # also solve the unmodified base case
    [fixed]                       # optional overrides applied to every case
    unserved_penalty = 70000
    [[sweep]]
    param = "carbon_price"
    linspace = [0, 1900, 41]      # or values = [...], logspace = [lo, hi, n],
                                  # scale = [...] (multiples of the base value),
                                  # csv_range = n (n points across the CSV Range)
    [bisect]                      # optional, run by the Julia runner
    field = "carbon_price"        # a scalar model field (see BISECT_FIELDS)
    lo = 0
    hi = 1900
    metric = "emitting_power_mw"  # summary metric to test
    threshold = 1e-6              # find the smallest field value with metric <= threshold
    tol = 1.0
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import itertools
import json
import math
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

ROOT = Path(__file__).resolve().parent
ASSUMPTIONS_PATH = ROOT / "input_assumptions.csv"
RUNS_DIR = ROOT / "runs"

# The assumptions do not specify an asset life. This explicit, editable default
# is used with the cost of capital to annualize capital cost.
ASSET_LIFETIME_YEARS = 20

# When rows share a category, symbol, and resource, choose the row by its Input
# text. The Brattle system-wide VOLL is the default rather than the much higher
# FTI high-case value; sweep `unserved_penalty` to test higher values.
DUPLICATE_ROW_CHOICES = {
    ("Reliability", "pi_UE", "All"): (
        "Penalty for unserved load (VOLL) - Brattle (system)"
    ),
}

RESOURCE_NAMES = (
    "Diesel (Tier 4)",
    "Li-ion battery",
    "Iron-air (100 h)",
    "Solar PV",
    "VPP contract",
)
RESOURCE_TYPES = ("Diesel", "BESS", "LDES", "PV", "VPP")
ENERGY_INDICES = (1, 2, 3)  # Julia's 1-based indices

# Parameters a spec may override: name -> (path into the settings dict, CSV row
# used by `csv_range` or None). CSV rows are (Category, Symbol, Resource, Input).
PARAMETERS: Dict[str, Tuple[Tuple[Any, ...], Optional[Tuple[Any, ...]]]] = {
    "events_per_year": (
        ("events_per_year",),
        ("Curtailment", "N", "All", "Curtailment events per year"),
    ),
    "sigma_max": (
        ("sigma_max",),
        ("Curtailment", "sigma_max", "All", "Max share of load that can be shifted"),
    ),
    "shift_cost": (
        ("shift_cost_usd_per_mwh",),
        ("Curtailment", "pi_S", "All", "Load shift cost"),
    ),
    "power_capex_diesel": (
        ("power_capex_usd_per_kw", RESOURCE_NAMES[0]),
        ("Build cost", "C^P", RESOURCE_NAMES[0], "Power build cost"),
    ),
    "power_capex_iron_air": (
        ("power_capex_usd_per_kw", RESOURCE_NAMES[2]),
        ("Build cost", "C^P", RESOURCE_NAMES[2], "Power build cost"),
    ),
    "power_capex_solar": (
        ("power_capex_usd_per_kw", RESOURCE_NAMES[3]),
        ("Build cost", "C^P", RESOURCE_NAMES[3], "Power build cost"),
    ),
    "energy_capex_diesel": (
        ("energy_capex_usd_per_kwh", RESOURCE_NAMES[0]),
        ("Build cost", "C^E", RESOURCE_NAMES[0], "Energy build cost"),
    ),
    "battery_cost_scale": (
        ("battery_cost_scale",),
        ("Build cost", None, RESOURCE_NAMES[1], "Battery cost learning multiplier"),
    ),
    "battery_revenue": (
        ("battery_revenue_usd_per_kw_year",),
        ("Fixed cost", None, RESOURCE_NAMES[1], "Battery market revenue (credit)"),
    ),
    "fixed_om_solar": (
        ("fixed_om_usd_per_kw_year", RESOURCE_NAMES[3]),
        ("Fixed cost", None, RESOURCE_NAMES[3], "Fixed O&M"),
    ),
    "vpp_yearly_fee": (
        ("vpp_yearly_fee_usd_per_kw_year",),
        ("Fixed cost", None, RESOURCE_NAMES[4], "VPP yearly fee"),
    ),
    "diesel_running_cost_scale": (
        ("diesel_running_cost_scale",),
        (
            "Running cost",
            None,
            RESOURCE_NAMES[0],
            "Diesel running cost multiplier (fuel shortage)",
        ),
    ),
    "vpp_call_price": (
        ("marginal_cost_usd_per_mwh", 4),
        ("Running cost", "pi_MC", RESOURCE_NAMES[4], "VPP call price"),
    ),
    "carbon_price": (
        ("carbon_price_usd_per_tonne",),
        ("Carbon", "pi_c", "All", "Carbon price"),
    ),
    "unserved_penalty": (
        ("unserved_penalty_usd_per_mwh",),
        (
            "Reliability",
            "pi_UE",
            "All",
            DUPLICATE_ROW_CHOICES[("Reliability", "pi_UE", "All")],
        ),
    ),
    "vpp_availability": (
        ("vpp_availability_at_event_start",),
        ("Technical", "alpha", RESOURCE_NAMES[4], "Availability at start of event"),
    ),
    "p_max_diesel": (
        ("p_max_mw", 0),
        ("Site limits", "P^max", RESOURCE_NAMES[0], "Max power that can be built"),
    ),
    "p_max_solar": (
        ("p_max_mw", 3),
        ("Site limits", "P^max", RESOURCE_NAMES[3], "Max power that can be built"),
    ),
    "p_max_vpp": (
        ("p_max_mw", 4),
        ("Site limits", "P^max", RESOURCE_NAMES[4], "Max power that can be contracted"),
    ),
    "e_max_diesel": (("e_max_mwh", 0), None),
}

# Scalar model fields the Julia runner may bisect on directly.
BISECT_FIELDS = (
    "carbon_price",
    "unserved_penalty",
    "shift_cost",
    "events_per_year",
    "sigma_max",
)


# --------------------------------------------------------------------------
# Reading the assumptions CSV
# --------------------------------------------------------------------------


def _records(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError("Assumptions file not found: {}".format(path))
    # utf-8-sig drops the byte-order mark Excel writes at the start of a CSV.
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        # Empty CSV cells become None.
        rows = [
            [cell.strip() if cell.strip() else None for cell in row]
            for row in csv.reader(source)
        ]
    if not rows or not rows[0]:
        raise ValueError("The assumptions file is empty")
    headers = rows[0]
    header_index = {str(value).strip(): i for i, value in enumerate(headers) if value}
    required_headers = ("Category", "Symbol", "Input", "Resource", "Value (base)", "Range")
    missing = [header for header in required_headers if header not in header_index]
    if missing:
        raise ValueError("Missing assumptions columns: {}".format(", ".join(missing)))

    records = []
    for row_number, row in enumerate(rows[1:], start=2):
        if not row or not any(value is not None for value in row):
            continue
        row = row + [None] * (len(headers) - len(row))
        record = {header: row[index] for header, index in header_index.items()}
        record["_row_number"] = row_number
        records.append(record)
    return records


def _find_record(
    records: Sequence[Dict[str, Any]],
    category: str,
    symbol: Optional[str],
    resource: str,
    input_name: Optional[str] = None,
) -> Dict[str, Any]:
    matches = [
        row
        for row in records
        if row.get("Category") == category
        and row.get("Symbol") == symbol
        and row.get("Resource") == resource
    ]
    if input_name is not None:
        matches = [row for row in matches if row.get("Input") == input_name]

    if len(matches) > 1:
        choice = DUPLICATE_ROW_CHOICES.get((category, symbol, resource))
        if choice is not None:
            matches = [row for row in matches if row.get("Input") == choice]
    if len(matches) != 1:
        descriptions = [
            "row {}: {}".format(row["_row_number"], row.get("Input")) for row in matches
        ]
        raise ValueError(
            "Expected one assumptions row for ({}, {}, {}, {}), found {}{}".format(
                category,
                symbol,
                resource,
                input_name,
                len(matches),
                ": " + "; ".join(descriptions) if descriptions else "",
            )
        )
    return matches[0]


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError("{} must be a numeric value, got {!r}".format(label, value))
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        text = str(value).strip().replace(",", "")
        try:
            result = float(text)
        except ValueError as exc:
            raise ValueError("{} must be numeric, got {!r}".format(label, value)) from exc
    if not math.isfinite(result):
        raise ValueError("{} must be finite".format(label))
    return result


def _base_value(
    records: Sequence[Dict[str, Any]],
    category: str,
    symbol: Optional[str],
    resource: str,
    input_name: Optional[str] = None,
) -> float:
    row = _find_record(records, category, symbol, resource, input_name)
    return _number(row.get("Value (base)"), row.get("Input", category))


def _range_bounds(value: Any, label: str) -> Optional[Tuple[float, float]]:
    if value is None or str(value).strip().lower() in ("", "equal"):
        return None
    text = str(value).strip()
    if re.search(r"\bto\b", text, flags=re.IGNORECASE):
        parts = re.split(r"\bto\b", text, maxsplit=1, flags=re.IGNORECASE)
        low, high = (_number(part.strip(), label) for part in parts)
        return min(low, high), max(low, high)

    # Comma-separated range entries such as "0, 20, 50" are choices. Values
    # such as "1,360" are handled as a single number when they contain no
    # spaces after the comma.
    parts = [part.strip() for part in text.split(",")]
    if len(parts) == 1:
        number = _number(text, label)
        return number, number
    values = [_number(part, label) for part in parts]
    return min(values), max(values)


def _sweep(low: float, high: float, points: int, curve: str) -> List[float]:
    if points < 2:
        raise ValueError("A sweep needs at least 2 points")
    if curve == "linear":
        return [low + (high - low) * index / (points - 1) for index in range(points)]
    if curve == "normal":
        # Equally spaced quantiles of a normal curve truncated to [low, high].
        # This gives a monotone sweep with more points near the midpoint.
        normal = NormalDist()
        lower_cdf = normal.cdf(-2.0)
        upper_cdf = normal.cdf(2.0)
        values = []
        for index in range(points):
            if index == 0:
                values.append(low)
            elif index == points - 1:
                values.append(high)
            else:
                quantile = lower_cdf + (upper_cdf - lower_cdf) * index / (points - 1)
                values.append(low + (high - low) * (normal.inv_cdf(quantile) + 2.0) / 4.0)
        return values
    raise ValueError("Sweep curve must be 'linear' or 'normal', got {!r}".format(curve))


def _capital_recovery_factor(cost_of_capital: float) -> float:
    rate = cost_of_capital / 100.0 if cost_of_capital > 1 else cost_of_capital
    if not 0 <= rate:
        raise ValueError("Cost of capital must be nonnegative")
    if ASSET_LIFETIME_YEARS <= 0:
        raise ValueError("ASSET_LIFETIME_YEARS must be positive")
    if rate == 0:
        return 1.0 / ASSET_LIFETIME_YEARS
    factor = (1.0 + rate) ** ASSET_LIFETIME_YEARS
    return rate * factor / (factor - 1.0)


def _assumptions(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    start_text = str(_find_record(records, "Curtailment", "h0", "All").get("Value (base)"))
    starts = [int(value) for value in re.findall(r"\d+", start_text)]
    if "p.m." in start_text.lower():
        starts = [hour + 12 if 1 <= hour <= 11 else hour for hour in starts]
    duration_text = str(_find_record(records, "Curtailment", "L", "All").get("Value (base)"))
    duration_match = re.search(r"(\d+)\s+to\s+(\d+)", duration_text, flags=re.IGNORECASE)
    if duration_match:
        durations = list(range(int(duration_match.group(1)), int(duration_match.group(2)) + 1))
    else:
        durations = [int(value) for value in re.findall(r"\d+", duration_text)]
    depth_text = str(_find_record(records, "Curtailment", "kappa", "All").get("Value (base)"))
    depths = [float(value) for value in re.findall(r"\d+(?:\.\d+)?", depth_text)]

    if not starts or not durations or not depths:
        raise ValueError("Could not parse scenario start hours, durations, or depths")
    if any(not 0 <= value <= 1 for value in depths):
        raise ValueError("Curtailment depths must be in [0, 1]")
    scenario_count = len(starts) * len(durations) * len(depths)
    expected_count = int(_base_value(records, "Curtailment", "Omega", "All"))
    if scenario_count != expected_count:
        raise ValueError(
            "Scenario dimensions produce {}, but Omega is {}".format(
                scenario_count, expected_count
            )
        )

    power_capex = {
        name: _base_value(records, "Build cost", "C^P", name) for name in RESOURCE_NAMES
    }
    energy_capex = {
        name: _base_value(records, "Build cost", "C^E", name) for name in RESOURCE_NAMES[:3]
    }
    fixed_om = {
        name: _base_value(records, "Fixed cost", None, name, "Fixed O&M")
        for name in RESOURCE_NAMES[:4]
    }
    vpp_fee = _base_value(records, "Fixed cost", None, RESOURCE_NAMES[4], "VPP yearly fee")

    energy_efficiency = [
        _base_value(records, "Technical", "eta", name) for name in RESOURCE_NAMES[:3]
    ]
    availability_row = _find_record(records, "Technical", "alpha", "Diesel, Li-ion, iron-air")
    solar_profile = {}
    for hour, input_name in (
        (16, "Solar output, 4 p.m."),
        (17, "Solar output, 5 p.m."),
        (18, "Solar output, 6 p.m."),
        (19, "Solar output, 7 p.m."),
        (20, "Solar output, 8 p.m. onward"),
    ):
        solar_profile[hour] = _base_value(
            records, "Technical", "alpha", RESOURCE_NAMES[3], input_name
        )

    storage_p_max = _base_value(records, "Site limits", "P^max", "Li-ion, iron-air")
    return {
        "start_hours": starts,
        "durations": durations,
        "depths": depths,
        "expected_scenarios": expected_count,
        "events_per_year": _base_value(records, "Curtailment", "N", "All"),
        "demand_mw": _base_value(records, "Curtailment", "D", "All"),
        "sigma_max": _base_value(records, "Curtailment", "sigma_max", "All"),
        "shift_cost_usd_per_mwh": _base_value(records, "Curtailment", "pi_S", "All"),
        "cost_of_capital": _base_value(records, "Build cost", None, "All", "cost of capital"),
        "power_capex_usd_per_kw": power_capex,
        "energy_capex_usd_per_kwh": energy_capex,
        "battery_cost_scale": _base_value(
            records, "Build cost", None, RESOURCE_NAMES[1], "Battery cost learning multiplier"
        ),
        "fixed_om_usd_per_kw_year": fixed_om,
        "battery_revenue_usd_per_kw_year": _base_value(
            records, "Fixed cost", None, RESOURCE_NAMES[1], "Battery market revenue (credit)"
        ),
        "vpp_yearly_fee_usd_per_kw_year": vpp_fee,
        "marginal_cost_usd_per_mwh": [
            _base_value(records, "Running cost", "pi_MC", name) for name in RESOURCE_NAMES
        ],
        "diesel_running_cost_scale": _base_value(
            records,
            "Running cost",
            None,
            RESOURCE_NAMES[0],
            "Diesel running cost multiplier (fuel shortage)",
        ),
        "carbon_price_usd_per_tonne": _base_value(records, "Carbon", "pi_c", "All"),
        "emissions_tonnes_per_mwh": [
            _base_value(records, "Carbon", "e", RESOURCE_NAMES[0]),
            *[
                _base_value(records, "Carbon", "e", "Batteries, solar, VPP")
                for _ in RESOURCE_NAMES[1:]
            ],
        ],
        "unserved_penalty_usd_per_mwh": _base_value(
            records,
            "Reliability",
            "pi_UE",
            "All",
            DUPLICATE_ROW_CHOICES[("Reliability", "pi_UE", "All")],
        ),
        "energy_efficiency": energy_efficiency,
        "availability_during_event": _number(
            availability_row.get("Value (base)"), availability_row.get("Input")
        ),
        "vpp_availability_at_event_start": _base_value(
            records, "Technical", "alpha", RESOURCE_NAMES[4], "Availability at start of event"
        ),
        "vpp_hourly_decline": _base_value(
            records, "Technical", "delta", RESOURCE_NAMES[4], "VPP hourly decline (linear)"
        ),
        "solar_profile": solar_profile,
        "p_max_mw": [
            _base_value(records, "Site limits", "P^max", RESOURCE_NAMES[0]),
            storage_p_max,
            storage_p_max,
            _base_value(records, "Site limits", "P^max", RESOURCE_NAMES[3]),
            _base_value(records, "Site limits", "P^max", RESOURCE_NAMES[4]),
        ],
        "e_max_mwh": [
            _base_value(records, "Site limits", "E^max", "Diesel, Li-ion"),
            _base_value(records, "Site limits", "E^max", "Diesel, Li-ion"),
            _base_value(records, "Site limits", "E^max", RESOURCE_NAMES[2]),
        ],
        # Hours of storage tied to power (E = duration x P); 0 means MWh is
        # sized freely. Only iron-air has a fixed duration.
        "fixed_duration_h": [
            0.0,
            0.0,
            _base_value(records, "Technical", "E/P", RESOURCE_NAMES[2]),
            0.0,
            0.0,
        ],
        # Minimum hours of storage per MW (E >= duration x P); 0 means none.
        "min_duration_h": [
            0.0,
            _base_value(records, "Technical", "E/P min", RESOURCE_NAMES[1]),
            0.0,
            0.0,
            0.0,
        ],
    }


# --------------------------------------------------------------------------
# Building model data
# --------------------------------------------------------------------------


def _make_model_data(settings: Dict[str, Any]) -> Dict[str, Any]:
    starts = settings["start_hours"]
    durations = settings["durations"]
    depths = settings["depths"]
    scenarios = [
        (start, duration, depth)
        for start in starts
        for duration in durations
        for depth in depths
    ]
    padded_horizon = max(durations)
    scenario_count = len(scenarios)
    generator_count = len(RESOURCE_NAMES)
    capital_recovery = _capital_recovery_factor(settings["cost_of_capital"])

    # The battery learning multiplier scales Li-ion build cost (power and
    # energy parts) but not its fixed O&M.
    power_capex = dict(settings["power_capex_usd_per_kw"])
    energy_capex = dict(settings["energy_capex_usd_per_kwh"])
    power_capex[RESOURCE_NAMES[1]] *= settings["battery_cost_scale"]
    energy_capex[RESOURCE_NAMES[1]] *= settings["battery_cost_scale"]

    # The formulation charges annualized power investment plus power-based
    # fixed O&M against P, and annualized energy investment against E:
    #   C^P = 1,000 * (power_capex[$/kW] * CRF + fixed_O&M[$/kW-year])
    #   C^E = 1,000 * energy_capex[$/kWh] * CRF
    # Fixed O&M is not added to C^E because it is reported per kW-year, while
    # E is measured in kWh. VPP has no capex, so its annual fee is C^P.
    # `p_fixed_om_cost` is the fixed O&M part of C^P, kept for reporting.
    power_cap_cost = []
    power_fixed_om = []
    for resource in RESOURCE_NAMES[:4]:
        fixed = 1000.0 * settings["fixed_om_usd_per_kw_year"][resource]
        power_cap_cost.append(1000.0 * power_capex[resource] * capital_recovery + fixed)
        power_fixed_om.append(fixed)
    # Exploratory: market trading revenue is credited per kW of Li-ion power,
    # so the net C^P can go negative. The minimum duration keeps that credit
    # tied to a real (>= 2 h) battery.
    power_cap_cost[1] -= 1000.0 * settings["battery_revenue_usd_per_kw_year"]
    vpp_fee = 1000.0 * settings["vpp_yearly_fee_usd_per_kw_year"]
    power_cap_cost.append(vpp_fee)
    power_fixed_om.append(vpp_fee)

    energy_cap_cost = [
        1000.0 * energy_capex[resource] * capital_recovery for resource in RESOURCE_NAMES[:3]
    ] + [0.0, 0.0]
    energy_max = list(settings["e_max_mwh"]) + [0.0, 0.0]
    eta = list(settings["energy_efficiency"]) + [1.0, 1.0]

    marginal_cost = list(settings["marginal_cost_usd_per_mwh"])
    marginal_cost[0] *= settings["diesel_running_cost_scale"]

    demand = []
    availability = []
    for start_hour, _duration, _depth in scenarios:
        demand.append([settings["demand_mw"]] * padded_horizon)
        generator_profiles = []
        generator_profiles.extend(
            [[settings["availability_during_event"]] * padded_horizon for _ in range(3)]
        )
        solar = [
            settings["solar_profile"].get(min(start_hour + t, max(settings["solar_profile"])))
            for t in range(padded_horizon)
        ]
        generator_profiles.append(solar)
        vpp_start = settings["vpp_availability_at_event_start"]
        decline = settings["vpp_hourly_decline"]
        vpp = [
            max(0.0, min(1.0, vpp_start * (1.0 - decline * t))) for t in range(padded_horizon)
        ]
        generator_profiles.append(vpp)
        availability.append(generator_profiles)

    data = {
        "p_max": list(settings["p_max_mw"]),
        "p_cap_cost": power_cap_cost,
        "p_fixed_om_cost": power_fixed_om,
        "energy_indices": list(ENERGY_INDICES),
        "e_max": energy_max,
        "e_cap_cost": energy_cap_cost,
        "eta": eta,
        "fixed_duration": list(settings["fixed_duration_h"]),
        "min_duration": list(settings["min_duration_h"]),
        "marginal_cost": marginal_cost,
        "emissions_rate": list(settings["emissions_tonnes_per_mwh"]),
        "resource_type": list(RESOURCE_TYPES),
        "resource_name": list(RESOURCE_NAMES),
        "availability": availability,
        "scenario_weight": [1.0 / scenario_count] * scenario_count,
        "duration": [scenario[1] for scenario in scenarios],
        "kappa": [scenario[2] for scenario in scenarios],
        "start_hour": [scenario[0] for scenario in scenarios],
        "demand": demand,
        "sigma_max": settings["sigma_max"],
        "shift_cost": settings["shift_cost_usd_per_mwh"],
        "events_per_year": settings["events_per_year"],
        "carbon_price": settings["carbon_price_usd_per_tonne"],
        "unserved_penalty": settings["unserved_penalty_usd_per_mwh"],
    }
    _validate_model_data(data, scenario_count, generator_count, padded_horizon)
    return data


def _validate_model_data(
    data: Dict[str, Any], scenario_count: int, generator_count: int, horizon: int
) -> None:
    per_generator = (
        "p_max",
        "p_cap_cost",
        "p_fixed_om_cost",
        "e_max",
        "e_cap_cost",
        "eta",
        "fixed_duration",
        "min_duration",
        "marginal_cost",
        "emissions_rate",
        "resource_type",
        "resource_name",
    )
    per_scenario = ("duration", "kappa", "start_hour", "scenario_weight")
    scalars = ("sigma_max", "shift_cost", "events_per_year", "carbon_price", "unserved_penalty")
    required = per_generator + per_scenario + scalars + ("energy_indices", "availability", "demand")
    missing = [field for field in required if field not in data]
    if missing:
        raise ValueError("Generated data is missing model fields: {}".format(", ".join(missing)))

    for field in per_generator:
        if len(data[field]) != generator_count:
            raise ValueError("{} must have one item per generator".format(field))
    for field in per_scenario:
        if len(data[field]) != scenario_count:
            raise ValueError("{} must have one item per scenario".format(field))
    for field in scalars:
        if not math.isfinite(data[field]) or data[field] < 0:
            raise ValueError("{} must be finite and nonnegative".format(field))
    if len(data["demand"]) != scenario_count or any(len(row) != horizon for row in data["demand"]):
        raise ValueError("demand must have shape (scenarios, padded periods)")
    if len(data["availability"]) != scenario_count or any(
        len(scenario) != generator_count
        or any(len(generator_profile) != horizon for generator_profile in scenario)
        for scenario in data["availability"]
    ):
        raise ValueError("availability must have shape (scenarios, generators, padded periods)")
    if not math.isclose(sum(data["scenario_weight"]), 1.0, abs_tol=1e-12):
        raise ValueError("Scenario weights must sum to 1")
    if any(
        not math.isfinite(value) or not 0 <= value <= 1
        for scenario in data["availability"]
        for generator_profile in scenario
        for value in generator_profile
    ):
        raise ValueError("Availability values must be finite and in [0, 1]")
    if any(not 0 < data["eta"][index - 1] <= 1 for index in data["energy_indices"]):
        raise ValueError("Energy-limited generator efficiencies must be in (0, 1]")


# --------------------------------------------------------------------------
# Overrides and specs
# --------------------------------------------------------------------------


def _get_path(settings: Dict[str, Any], path: Sequence[Any]) -> float:
    target: Any = settings
    for key in path:
        target = target[key]
    return float(target)


def _set_path(settings: Dict[str, Any], path: Sequence[Any], value: float) -> None:
    target: Any = settings
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


def _apply_overrides(base: Dict[str, Any], overrides: Dict[str, float]) -> Dict[str, Any]:
    settings = copy.deepcopy(base)
    for param, value in overrides.items():
        if param not in PARAMETERS:
            raise ValueError(
                "Unknown parameter {!r}; choose from: {}".format(param, ", ".join(PARAMETERS))
            )
        _set_path(settings, PARAMETERS[param][0], float(value))
    return settings


def _sweep_values(
    sweep: Dict[str, Any], records: Sequence[Dict[str, Any]], base: Dict[str, Any]
) -> List[float]:
    param = sweep.get("param")
    if param not in PARAMETERS:
        raise ValueError("Sweep has unknown param {!r}".format(param))
    kinds = [kind for kind in ("values", "linspace", "logspace", "scale", "csv_range") if kind in sweep]
    if len(kinds) != 1:
        raise ValueError(
            "Sweep {!r} needs exactly one of values, linspace, logspace, scale, csv_range".format(param)
        )
    kind = kinds[0]
    spec = sweep[kind]
    if kind == "values":
        return [float(value) for value in spec]
    if kind == "linspace":
        low, high, points = spec
        return _sweep(float(low), float(high), int(points), "linear")
    if kind == "logspace":
        low, high, points = spec
        if low <= 0 or high <= 0:
            raise ValueError("logspace bounds must be positive")
        return [
            math.exp(v) for v in _sweep(math.log(low), math.log(high), int(points), "linear")
        ]
    if kind == "scale":
        base_value = _get_path(base, PARAMETERS[param][0])
        return [base_value * float(multiplier) for multiplier in spec]
    # csv_range
    row = PARAMETERS[param][1]
    if row is None:
        raise ValueError("Parameter {!r} has no CSV row; use explicit values".format(param))
    record = _find_record(records, *row)
    bounds = _range_bounds(record.get("Range"), param)
    if bounds is None or bounds[0] == bounds[1]:
        raise ValueError("Parameter {!r} has no usable Range in the CSV".format(param))
    return _sweep(bounds[0], bounds[1], int(spec), sweep.get("curve", "linear"))


def _format_value(value: float) -> str:
    return "{:.6g}".format(value).replace("-", "m").replace(".", "p").replace("+", "")


def _cases_from_spec(
    spec: Dict[str, Any], records: Sequence[Dict[str, Any]], base: Dict[str, Any]
) -> List[Dict[str, Any]]:
    fixed = {key: float(value) for key, value in spec.get("fixed", {}).items()}
    for key in fixed:
        if key not in PARAMETERS:
            raise ValueError("Unknown parameter in [fixed]: {!r}".format(key))
    sweeps = spec.get("sweep", [])
    mode = spec.get("mode", "one_at_a_time")

    cases: List[Dict[str, Any]] = []
    if spec.get("include_base", True) or not sweeps:
        cases.append({"name": "base", "swept": {}, "overrides": dict(fixed)})

    if mode == "one_at_a_time":
        for sweep in sweeps:
            param = sweep["param"]
            for index, value in enumerate(_sweep_values(sweep, records, base)):
                cases.append(
                    {
                        "name": "{}_{:02d}_{}".format(param, index + 1, _format_value(value)),
                        "swept": {param: value},
                        "overrides": {**fixed, param: value},
                    }
                )
    elif mode == "grid":
        axes = [
            [(sweep["param"], value) for value in _sweep_values(sweep, records, base)]
            for sweep in sweeps
        ]
        for combo in itertools.product(*axes):
            swept = dict(combo)
            name = "__".join("{}_{}".format(p, _format_value(v)) for p, v in combo)
            cases.append({"name": name, "swept": swept, "overrides": {**fixed, **swept}})
    else:
        raise ValueError("mode must be 'one_at_a_time' or 'grid', got {!r}".format(mode))

    names = [case["name"] for case in cases]
    if len(set(names)) != len(names):
        raise ValueError("Spec produces duplicate case names")

    bisect = spec.get("bisect")
    if bisect is not None:
        if bisect.get("field") not in BISECT_FIELDS:
            raise ValueError(
                "bisect.field must be one of {}".format(", ".join(BISECT_FIELDS))
            )
        for key in ("lo", "hi", "metric", "threshold", "tol"):
            if key not in bisect:
                raise ValueError("bisect needs {!r}".format(key))
    return cases


def _git_info() -> Dict[str, Any]:
    def run(*args: str) -> Optional[str]:
        try:
            return subprocess.run(
                ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    status = run("status", "--porcelain")
    return {
        "commit": run("rev-parse", "HEAD"),
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(status) if status is not None else None,
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _write_scenarios(path: Path, data: Dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(["scenario", "start_hour", "end_hour", "duration_h", "depth", "weight"])
        for index, (start, duration, depth, weight) in enumerate(
            zip(data["start_hour"], data["duration"], data["kappa"], data["scenario_weight"]),
            start=1,
        ):
            writer.writerow([index, start, start + duration, duration, depth, weight])


def prepare_batch(spec_path: Optional[Path] = None, runs_dir: Path = RUNS_DIR) -> Path:
    """Write the input files for every case in a spec (or the base case only)."""
    if spec_path is None:
        spec: Dict[str, Any] = {"name": "base", "description": "Base case only"}
    else:
        if tomllib is None:
            raise RuntimeError("Reading a spec needs Python 3.11+; run with `uv run`")
        with spec_path.open("rb") as source:
            spec = tomllib.load(source)
    name = spec.get("name") or (spec_path.stem if spec_path else "base")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Spec name must use letters, digits, '_' or '-' only")

    records = _records(ASSUMPTIONS_PATH)
    base = _assumptions(records)
    cases = _cases_from_spec(spec, records, base)
    for case in cases:
        case["data"] = _make_model_data(_apply_overrides(base, case["overrides"]))

    # Every case must share the scenario set so batch plots can rely on one
    # scenarios.csv.
    first = cases[0]["data"]
    for case in cases[1:]:
        for field in ("start_hour", "duration", "kappa", "scenario_weight"):
            if case["data"][field] != first[field]:
                raise ValueError("Case {} changes the scenario set".format(case["name"]))

    batch_id = "{}_{}".format(datetime.now().strftime("%Y%m%d_%H%M%S"), name)
    batch_dir = runs_dir / batch_id
    (batch_dir / "cases").mkdir(parents=True, exist_ok=False)
    for case in cases:
        case_dir = batch_dir / "cases" / case["name"]
        case_dir.mkdir()
        _write_json(case_dir / "inputs.json", case["data"])
        _write_json(
            case_dir / "case.json",
            {"name": case["name"], "swept": case["swept"], "overrides": case["overrides"]},
        )
    _write_scenarios(batch_dir / "scenarios.csv", first)
    shutil.copy2(ASSUMPTIONS_PATH, batch_dir / "input_assumptions.csv")

    _write_json(
        batch_dir / "batch.json",
        {
            "batch_id": batch_id,
            "name": name,
            "description": spec.get("description", ""),
            "generated_at": datetime.now().astimezone().isoformat(),
            "spec_file": (
                str(spec_path.relative_to(ROOT))
                if spec_path and spec_path.is_relative_to(ROOT)
                else (str(spec_path) if spec_path else None)
            ),
            "spec": spec,
            "git": _git_info(),
            "assumptions_sha256": hashlib.sha256(ASSUMPTIONS_PATH.read_bytes()).hexdigest(),
            "asset_lifetime_years": ASSET_LIFETIME_YEARS,
            "capital_recovery_factor": _capital_recovery_factor(base["cost_of_capital"]),
            "cost_of_capital_as_read": base["cost_of_capital"],
            "capital_cost_method": (
                "CRF = r(1+r)^n / ((1+r)^n - 1); r is the cost of capital "
                "(7.7 is interpreted as 7.7%), and n is ASSET_LIFETIME_YEARS."
            ),
            "base_values": {
                param: _get_path(base, PARAMETERS[param][0]) for param in PARAMETERS
            },
            "cases": [
                {"name": case["name"], "swept": case["swept"], "overrides": case["overrides"]}
                for case in cases
            ],
        },
    )
    return batch_dir


def load_case(batch: str, case: str = "base") -> Dict[str, Any]:
    """Load the model data of one case from ``runs/<batch>/cases/<case>``."""
    path = RUNS_DIR / batch / "cases" / case / "inputs.json"
    with path.open("r", encoding="utf-8") as source:
        return json.load(source)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--spec", type=Path, help="TOML batch spec (default: base case only)")
    parser.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    args = parser.parse_args()
    spec_path = args.spec.resolve() if args.spec else None
    batch_dir = prepare_batch(spec_path, args.runs_dir.resolve())
    with (batch_dir / "batch.json").open(encoding="utf-8") as source:
        count = len(json.load(source)["cases"])
    try:
        shown = batch_dir.relative_to(ROOT)
    except ValueError:
        shown = batch_dir
    print("Prepared {} case(s): {}".format(count, shown))
    print("Solve with: julia --project scripts/run_batch.jl {}".format(shown))


if __name__ == "__main__":
    main()
