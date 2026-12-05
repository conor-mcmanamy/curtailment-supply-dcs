# Solution checks and flat summaries.

"""
    check_solution(data, results; atol = 1e-5) -> Vector{String}

Consistency checks on a solved case. Returns the failed checks (empty if all pass).
"""
function check_solution(data, res; atol = 1e-5)
    failures = String[]
    fail(msg) = push!(failures, msg)
    ng = length(data.p_max)
    nω = length(data.duration)

    for ω in 1:nω, t in 1:data.duration[ω]
        required = (data.kappa[ω] - res.load_shift_fraction[ω, t]) * data.demand[ω, t]
        delivered = sum(res.dispatch_mw[g, ω, t] for g in 1:ng) + res.unserved_mw[ω, t]
        if !isapprox(delivered, required; atol)
            fail("balance violated at scenario $ω hour $t ($delivered vs $required)")
            break
        end
    end
    for g in 1:ng, ω in 1:nω, t in 1:data.duration[ω]
        if res.dispatch_mw[g, ω, t] > data.availability[ω, g, t] * res.power_capacity_mw[g] + atol
            fail("dispatch above available capacity for generator $g, scenario $ω, hour $t")
            break
        end
    end
    all(g -> res.power_capacity_mw[g] <= data.p_max[g] + atol, 1:ng) ||
        fail("power build above p_max")
    for (i, g) in enumerate(data.energy_indices), ω in 1:nω, t in 1:(data.duration[ω] + 1)
        soc = res.state_of_charge_mwh[i, ω, t]
        if !(-atol <= soc <= res.energy_capacity_mwh[i] + atol)
            fail("state of charge out of bounds for generator $g, scenario $ω, step $t")
            break
        end
    end
    fixed_duration = _optional_vector(data, :fixed_duration, ng)
    for (i, g) in enumerate(data.energy_indices)
        if fixed_duration[g] > 0 &&
           !isapprox(res.energy_capacity_mwh[i], fixed_duration[g] * res.power_capacity_mw[g]; atol)
            fail("fixed duration E = $(fixed_duration[g]) x P violated for generator $g")
        end
    end
    all(s -> -atol <= s <= data.sigma_max + atol, res.load_shift_fraction) ||
        fail("load shift outside [0, sigma_max]")
    all(isfinite(res.power_balance_shadow_price[ω, t])
        for ω in 1:nω for t in 1:data.duration[ω]) || fail("non-finite balance dual")
    total = res.power_investment_cost + res.energy_investment_cost + res.annual_expected_operating_cost
    isapprox(res.objective, total; rtol = 1e-7, atol = 1e-6) ||
        fail("objective ($(res.objective)) != investment + operating cost ($total)")
    operating = sum(res.running_cost_by_generator) + res.carbon_cost + res.shift_cost + res.unserved_cost
    isapprox(res.annual_expected_operating_cost, operating; rtol = 1e-7, atol = 1e-6) ||
        fail("operating cost components do not add up")
    return failures
end

_share(num, den) = den > 0 ? num / den : NaN

"""
    summarize(data, results; failures = check_solution(data, results))

Flat NamedTuple of scalars (costs, builds, annual quantities, clean shares,
and the scalar inputs), one row of a batch `summary.csv`.

- `clean_energy_share`: expected MWh delivered by zero-emission resources /
  all backup MWh delivered (excludes load shift and unserved energy).
- `clean_capacity_share`: zero-emission nameplate MW / all MW built.
"""
function summarize(data, res; failures = check_solution(data, res))
    clean = clean_mask(data)
    labels = resource_labels(data)
    P = res.power_capacity_mw
    E = zeros(length(P))
    for (i, g) in enumerate(res.energy_indices)
        E[g] = res.energy_capacity_mwh[i]
    end
    backup_mwh = sum(res.energy_delivered_mwh)

    pairs = Pair{Symbol,Any}[
        :status => string(res.termination_status),
        :solve_time_s => res.solve_time_s,
        :checks_passed => isempty(failures),
        :failed_checks => join(failures, "; "),
        :cost_total => res.objective,
        :cost_power_capex => res.power_investment_cost - res.power_fixed_om_cost,
        :cost_power_fixed_om => res.power_fixed_om_cost,
        :cost_energy_capex => res.energy_investment_cost,
        :cost_operating => res.annual_expected_operating_cost,
        :cost_running => sum(res.running_cost_by_generator),
        :cost_carbon => res.carbon_cost,
        :cost_shift => res.shift_cost,
        :cost_unserved => res.unserved_cost,
        :total_power_mw => sum(P),
        :emitting_power_mw => sum(P[.!clean]; init = 0.0),
        :clean_energy_share => _share(sum(res.energy_delivered_mwh[clean]; init = 0.0), backup_mwh),
        :clean_capacity_share => _share(sum(P[clean]; init = 0.0), sum(P)),
        :required_mwh => res.required_mwh,
        :backup_energy_mwh => backup_mwh,
        :shifted_mwh => res.shifted_mwh,
        :unserved_mwh => res.unserved_mwh,
        :emissions_t => res.emissions_t,
    ]
    for (g, label) in enumerate(labels)
        key = lowercase(label)
        push!(pairs, Symbol("power_mw_", key) => P[g])
        push!(pairs, Symbol("energy_mwh_", key) => E[g])
        push!(pairs, Symbol("delivered_mwh_", key) => res.energy_delivered_mwh[g])
    end
    for field in (:carbon_price, :unserved_penalty, :shift_cost, :events_per_year, :sigma_max)
        push!(pairs, Symbol("input_", field) => getproperty(data, field))
    end
    return (; pairs...)
end
