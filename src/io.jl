# Reading prepared inputs and writing case results.

_floats(x) = Float64[Float64(v) for v in x]

"""
    load_case(path) -> NamedTuple

Read model data from an `inputs.json` written by `prepare_inputs.py` (or a
case directory containing one). Nested JSON arrays are `[ω][g][t]` for
`availability` and `[ω][t]` for `demand`.
"""
function load_case(path::AbstractString)
    isdir(path) && (path = joinpath(path, "inputs.json"))
    raw = JSON3.read(read(path, String))
    nω = length(raw.availability)
    ng = length(raw.availability[1])
    nt = length(raw.availability[1][1])
    availability = Array{Float64}(undef, nω, ng, nt)
    demand = Matrix{Float64}(undef, nω, nt)
    for ω in 1:nω
        for g in 1:ng, t in 1:nt
            availability[ω, g, t] = raw.availability[ω][g][t]
        end
        for t in 1:nt
            demand[ω, t] = raw.demand[ω][t]
        end
    end
    pairs = Pair{Symbol,Any}[
        :p_max => _floats(raw.p_max),
        :p_cap_cost => _floats(raw.p_cap_cost),
        :energy_indices => Int[Int(g) for g in raw.energy_indices],
        :e_max => _floats(raw.e_max),
        :e_cap_cost => _floats(raw.e_cap_cost),
        :eta => _floats(raw.eta),
        :marginal_cost => _floats(raw.marginal_cost),
        :emissions_rate => _floats(raw.emissions_rate),
        :resource_type => String[string(s) for s in raw.resource_type],
        :availability => availability,
        :scenario_weight => _floats(raw.scenario_weight),
        :duration => Int[Int(d) for d in raw.duration],
        :kappa => _floats(raw.kappa),
        :start_hour => Int[Int(h) for h in raw.start_hour],
        :demand => demand,
    ]
    for field in (:sigma_max, :shift_cost, :events_per_year, :carbon_price, :unserved_penalty)
        push!(pairs, field => Float64(raw[field]))
    end
    for field in (:fixed_duration, :min_duration, :p_fixed_om_cost)
        haskey(raw, field) && push!(pairs, field => _floats(raw[field]))
    end
    haskey(raw, :resource_name) &&
        push!(pairs, :resource_name => String[string(s) for s in raw.resource_name])
    return (; pairs...)
end

_jsonable(x::AbstractFloat) = isfinite(x) ? x : nothing
_jsonable(x) = x

"Write a NamedTuple or Dict as pretty JSON, with NaN/Inf written as null."
function write_json(path, value)
    clean = value isa NamedTuple ?
        NamedTuple{keys(value)}(map(_jsonable, values(value))) :
        Dict(k => _jsonable(v) for (k, v) in value)
    open(path, "w") do io
        JSON3.pretty(io, clean)
        println(io)
    end
end

"""
    write_results(dir, data, results; summary = summarize(data, results))

Write one case's outputs:

- `summary.json`: scalar summary (see `summarize`)
- `capacity.csv`: build, cost, and annual delivery by resource
- `dispatch.csv`: one row per scenario-hour (t <= duration) with demand, shift,
  dispatch by resource, unserved MW, and the balance dual (raw, and divided by
  `N * w` to give \$/MWh for that event-hour)
- `scenario_results.csv`: per-scenario event totals and annual operating cost
- `soc.csv`: state of charge of energy-limited resources at each step
"""
function write_results(dir, data, res; summary = summarize(data, res))
    mkpath(dir)
    labels = resource_labels(data)
    ng = length(labels)
    nω = length(data.duration)
    clean = clean_mask(data)

    write_json(joinpath(dir, "summary.json"), summary)

    E = zeros(ng)
    for (i, g) in enumerate(res.energy_indices)
        E[g] = res.energy_capacity_mwh[i]
    end
    capacity = DataFrame(
        resource = labels,
        resource_name = hasproperty(data, :resource_name) ? data.resource_name : labels,
        clean = clean,
        power_mw = res.power_capacity_mw,
        energy_mwh = E,
        duration_h = [P > 1e-9 ? E[g] / P : 0.0 for (g, P) in enumerate(res.power_capacity_mw)],
        power_cost = res.power_cost_by_generator,
        energy_cost = res.energy_cost_by_generator,
        delivered_mwh = res.energy_delivered_mwh,
        running_cost = res.running_cost_by_generator,
        emissions_t = res.energy_delivered_mwh .* data.emissions_rate,
    )
    CSV.write(joinpath(dir, "capacity.csv"), capacity)

    dispatch_rows = NamedTuple[]
    scenario_rows = NamedTuple[]
    soc_rows = NamedTuple[]
    for ω in 1:nω
        scale = data.events_per_year * data.scenario_weight[ω]
        event_energy = zeros(ng)
        event_unserved = event_shift = event_emissions = 0.0
        for t in 1:data.duration[ω]
            D = data.demand[ω, t]
            σ = res.load_shift_fraction[ω, t]
            dual_raw = res.power_balance_shadow_price[ω, t]
            row = Pair{Symbol,Any}[
                :scenario => ω,
                :t => t,
                :hour => mod(data.start_hour[ω] + t - 1, 24),
                :demand_mw => D,
                :curtailment_mw => data.kappa[ω] * D,
                :shift_mw => σ * D,
                :net_curtailment_mw => (data.kappa[ω] - σ) * D,
            ]
            for g in 1:ng
                push!(row, Symbol(labels[g], "_mw") => res.dispatch_mw[g, ω, t])
                event_energy[g] += res.dispatch_mw[g, ω, t]
                event_emissions += data.emissions_rate[g] * res.dispatch_mw[g, ω, t]
            end
            push!(row, :unserved_mw => res.unserved_mw[ω, t])
            push!(row, :balance_dual => dual_raw)
            push!(row, :balance_dual_per_mwh => scale > 0 ? dual_raw / scale : NaN)
            push!(dispatch_rows, (; row...))
            event_unserved += res.unserved_mw[ω, t]
            event_shift += σ * D
        end
        srow = Pair{Symbol,Any}[
            :scenario => ω,
            :start_hour => data.start_hour[ω],
            :end_hour => data.start_hour[ω] + data.duration[ω],
            :duration_h => data.duration[ω],
            :depth => data.kappa[ω],
            :weight => data.scenario_weight[ω],
            :annual_operating_cost => res.scenario_operating_cost[ω],
            :event_operating_cost => scale > 0 ? res.scenario_operating_cost[ω] / scale : NaN,
            :event_unserved_mwh => event_unserved,
            :event_shifted_mwh => event_shift,
            :event_emissions_t => event_emissions,
        ]
        for g in 1:ng
            push!(srow, Symbol("event_", labels[g], "_mwh") => event_energy[g])
        end
        push!(scenario_rows, (; srow...))
        for (i, g) in enumerate(res.energy_indices), t in 1:(data.duration[ω] + 1)
            push!(soc_rows, (scenario = ω, step = t - 1, resource = labels[g],
                soc_mwh = res.state_of_charge_mwh[i, ω, t]))
        end
    end
    CSV.write(joinpath(dir, "dispatch.csv"), DataFrame(dispatch_rows))
    CSV.write(joinpath(dir, "scenario_results.csv"), DataFrame(scenario_rows))
    CSV.write(joinpath(dir, "soc.csv"), DataFrame(soc_rows))
    return summary
end
