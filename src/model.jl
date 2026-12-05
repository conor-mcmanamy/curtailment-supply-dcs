# Model data validation, formulation, and solve.

# Optional per-generator fields default to zeros when absent.
_optional_vector(data, field, ng) =
    hasproperty(data, field) ? getproperty(data, field) : zeros(ng)

"Resource labels used in outputs: `resource_type` (e.g. Diesel, BESS, LDES, PV, VPP)."
resource_labels(data) = string.(data.resource_type)

"True for generators with zero emissions."
clean_mask(data) = data.emissions_rate .== 0

function validate_data(data)
    required = (
        :p_max, :p_cap_cost, :energy_indices, :e_max, :e_cap_cost, :eta,
        :marginal_cost, :emissions_rate, :resource_type, :availability, :scenario_weight,
        :duration, :kappa, :start_hour, :demand, :sigma_max, :shift_cost,
        :events_per_year, :carbon_price, :unserved_penalty,
    )
    for field in required
        hasproperty(data, field) || throw(ArgumentError("missing data field: $field"))
    end

    ng = length(data.p_max)
    nω = length(data.duration)
    nt = size(data.demand, 2)
    energy_indices = data.energy_indices
    ng > 0 || throw(ArgumentError("at least one generator candidate is required"))
    nω > 0 || throw(ArgumentError("at least one scenario is required"))
    nt > 0 || throw(ArgumentError("at least one padded time period is required"))
    length(unique(energy_indices)) == length(energy_indices) ||
        throw(ArgumentError("energy_indices must not contain duplicates"))
    all(g -> 1 <= g <= ng, energy_indices) ||
        throw(ArgumentError("energy_indices must refer to existing generators"))

    length(data.resource_type) == ng ||
        throw(ArgumentError("resource_type must have one label per generator"))
    for field in (:p_cap_cost, :e_max, :e_cap_cost, :eta, :marginal_cost, :emissions_rate)
        length(getproperty(data, field)) == ng ||
            throw(ArgumentError("$field must have one value per generator"))
    end
    for field in (:fixed_duration, :min_duration, :p_fixed_om_cost)
        hasproperty(data, field) || continue
        values = getproperty(data, field)
        length(values) == ng ||
            throw(ArgumentError("$field must have one value per generator"))
        all(x -> isfinite(x) && x >= 0, values) ||
            throw(ArgumentError("$field values must be finite and nonnegative"))
    end
    for field in (:scenario_weight, :kappa, :start_hour)
        length(getproperty(data, field)) == nω ||
            throw(ArgumentError("$field must have one value per scenario"))
    end
    size(data.demand, 1) == nω ||
        throw(ArgumentError("demand must have one row per scenario"))
    size(data.availability) == (nω, ng, nt) ||
        throw(ArgumentError("availability must have shape (scenarios, generators, padded periods)"))
    all(t -> t isa Integer && 1 <= t <= nt, data.duration) ||
        throw(ArgumentError("each scenario duration must be an integer in 1:padded_horizon"))

    for field in (:p_max, :marginal_cost, :emissions_rate, :scenario_weight)
        all(x -> isfinite(x) && x >= 0, getproperty(data, field)) ||
            throw(ArgumentError("$field values must be finite and nonnegative"))
    end
    # p_cap_cost may be negative when a market-revenue credit exceeds cost;
    # P is still bounded by p_max, so the LP stays bounded.
    all(isfinite, data.p_cap_cost) ||
        throw(ArgumentError("p_cap_cost values must be finite"))
    all(g -> isfinite(data.e_max[g]) && data.e_max[g] >= 0, energy_indices) ||
        throw(ArgumentError("e_max values for energy-limited generators must be finite and nonnegative"))
    all(g -> isfinite(data.e_cap_cost[g]) && data.e_cap_cost[g] >= 0, energy_indices) ||
        throw(ArgumentError("e_cap_cost values for energy-limited generators must be finite and nonnegative"))
    all(g -> isfinite(data.eta[g]) && 0 < data.eta[g] <= 1, energy_indices) ||
        throw(ArgumentError("eta values for energy-limited generators must be in (0, 1]"))
    isapprox(sum(data.scenario_weight), 1.0; atol = 1e-8) ||
        throw(ArgumentError("scenario_weight values must sum to 1"))
    all(x -> isfinite(x) && 0 <= x <= 1, data.kappa) ||
        throw(ArgumentError("kappa values must be in [0, 1]"))
    all(x -> isfinite(x) && x >= 0, data.demand) ||
        throw(ArgumentError("demand values must be finite and nonnegative"))
    all(x -> isfinite(x) && 0 <= x <= 1, data.availability) ||
        throw(ArgumentError("availability values must be in [0, 1]"))
    for field in (:sigma_max, :shift_cost, :events_per_year, :carbon_price, :unserved_penalty)
        x = getproperty(data, field)
        isfinite(x) && x >= 0 ||
            throw(ArgumentError("$field must be finite and nonnegative"))
    end
    return nothing
end

"""
    build_model(data; optimizer = Gurobi.Optimizer, silent = true)

Build the LP. `optimizer` is anything `JuMP.Model` accepts, e.g.
`() -> Gurobi.Optimizer(env)` to reuse one Gurobi environment across solves.
"""
function build_model(data; optimizer = Gurobi.Optimizer, silent = true)
    validate_data(data)
    ng = length(data.p_max)
    nω = length(data.duration)
    nt = size(data.demand, 2)
    energy_indices = data.energy_indices
    fixed_duration = _optional_vector(data, :fixed_duration, ng)
    min_duration = _optional_vector(data, :min_duration, ng)

    model = Model(optimizer)
    silent && set_silent(model)

    @variable(model, P[1:ng] >= 0)
    @variable(model, E[g in energy_indices] >= 0)
    @variable(model, theta[1:ng, 1:nω, 1:nt] >= 0)
    @variable(model, bE[g in energy_indices, ω in 1:nω, t in 1:(nt + 1)] >= 0)
    @variable(model, 0 <= sigma[1:nω, 1:nt] <= data.sigma_max)
    @variable(model, u[1:nω, 1:nt] >= 0)

    @constraint(model, [g in 1:ng], P[g] <= data.p_max[g])
    @constraint(model, [g in energy_indices], E[g] <= data.e_max[g])
    # Fixed-duration storage (iron-air, 100 h): MWh is tied to MW, E = duration x P.
    for g in energy_indices
        if fixed_duration[g] > 0
            @constraint(model, E[g] == fixed_duration[g] * P[g])
        end
        # Minimum duration (Li-ion, 2 h): at least this many MWh per MW.
        if min_duration[g] > 0
            @constraint(model, E[g] >= min_duration[g] * P[g])
        end
    end

    balance = Dict{Tuple{Int,Int},ConstraintRef}()
    for ω in 1:nω
        for g in 1:ng, t in 1:nt
            @constraint(model, theta[g, ω, t] <= data.availability[ω, g, t] * P[g])
        end
        for g in energy_indices
            @constraint(model, bE[g, ω, 1] == E[g])
            for t in 1:(nt + 1)
                @constraint(model, bE[g, ω, t] <= E[g])
            end
            for t in 1:data.duration[ω]
                @constraint(model,
                    bE[g, ω, t + 1] == bE[g, ω, t] - theta[g, ω, t] / data.eta[g])
            end
        end
        for t in 1:data.duration[ω]
            balance[(ω, t)] = @constraint(model,
                sum(theta[g, ω, t] for g in 1:ng) + u[ω, t] ==
                (data.kappa[ω] - sigma[ω, t]) * data.demand[ω, t])
        end
    end

    # Operating cost per event-hour: dispatch running + carbon cost, load-shift
    # cost on the shifted MWh (sigma x D), and the unserved-energy penalty.
    @objective(model, Min,
        sum(data.p_cap_cost[g] * P[g] for g in 1:ng) +
        sum(data.e_cap_cost[g] * E[g] for g in energy_indices) +
        data.events_per_year * sum(data.scenario_weight[ω] * (
                sum((data.marginal_cost[g] + data.carbon_price * data.emissions_rate[g]) *
                    theta[g, ω, t] for g in 1:ng) +
                data.shift_cost * sigma[ω, t] * data.demand[ω, t] +
                data.unserved_penalty * u[ω, t])
            for ω in 1:nω for t in 1:data.duration[ω]))

    return model, (P = P, E = E, theta = theta, sigma = sigma, u = u, bE = bE, balance = balance)
end

"""
    solve_model(data; optimizer = Gurobi.Optimizer)

Solve and return a NamedTuple of decisions, cost components, and expected
annual quantities. "Annual" quantities are expected values per year:
`events_per_year * sum_ω w_ω * (per-event value)`.
"""
function solve_model(data; optimizer = Gurobi.Optimizer)
    model, v = build_model(data; optimizer)
    optimize!(model)
    has_values(model) || error("No feasible solution returned (status: $(termination_status(model)))")

    ng = length(data.p_max)
    nω, nt = size(data.demand)
    N = data.events_per_year
    power_capacity = value.(v.P)
    energy_capacity = [value(v.E[g]) for g in data.energy_indices]
    dispatch = value.(v.theta)
    unserved = value.(v.u)
    shift = value.(v.sigma)
    energy_state = Array{Float64}(undef, length(data.energy_indices), nω, nt + 1)
    for (i, g) in enumerate(data.energy_indices), ω in 1:nω, t in 1:(nt + 1)
        energy_state[i, ω, t] = value(v.bE[g, ω, t])
    end

    balance_dual = fill(NaN, nω, nt)
    scenario_operating_cost = zeros(nω)
    running_cost = zeros(ng)          # annual expected, by generator
    energy_delivered = zeros(ng)      # annual expected MWh, by generator
    carbon_cost = shift_cost = unserved_cost = 0.0
    emissions = unserved_mwh = shifted_mwh = required_mwh = 0.0
    for ω in 1:nω
        scale = N * data.scenario_weight[ω]
        for t in 1:data.duration[ω]
            balance_dual[ω, t] = dual(v.balance[(ω, t)])
            D = data.demand[ω, t]
            for g in 1:ng
                θ = dispatch[g, ω, t]
                running_cost[g] += scale * data.marginal_cost[g] * θ
                energy_delivered[g] += scale * θ
                carbon_cost += scale * data.carbon_price * data.emissions_rate[g] * θ
                emissions += scale * data.emissions_rate[g] * θ
                scenario_operating_cost[ω] += scale *
                    (data.marginal_cost[g] + data.carbon_price * data.emissions_rate[g]) * θ
            end
            shift_cost += scale * data.shift_cost * shift[ω, t] * D
            unserved_cost += scale * data.unserved_penalty * unserved[ω, t]
            scenario_operating_cost[ω] += scale *
                (data.shift_cost * shift[ω, t] * D + data.unserved_penalty * unserved[ω, t])
            unserved_mwh += scale * unserved[ω, t]
            shifted_mwh += scale * shift[ω, t] * D
            required_mwh += scale * data.kappa[ω] * D
        end
    end

    p_fixed_om = _optional_vector(data, :p_fixed_om_cost, ng)
    power_cost_by_generator = data.p_cap_cost .* power_capacity
    energy_cost_by_generator = zeros(ng)
    for (i, g) in enumerate(data.energy_indices)
        energy_cost_by_generator[g] = data.e_cap_cost[g] * energy_capacity[i]
    end

    return (
        termination_status = termination_status(model),
        solve_time_s = solve_time(model),
        objective = objective_value(model),
        power_investment_cost = sum(power_cost_by_generator),
        power_fixed_om_cost = sum(p_fixed_om .* power_capacity),
        energy_investment_cost = sum(energy_cost_by_generator),
        annual_expected_operating_cost = sum(scenario_operating_cost),
        power_cost_by_generator = power_cost_by_generator,
        energy_cost_by_generator = energy_cost_by_generator,
        running_cost_by_generator = running_cost,
        carbon_cost = carbon_cost,
        shift_cost = shift_cost,
        unserved_cost = unserved_cost,
        energy_delivered_mwh = energy_delivered,
        emissions_t = emissions,
        unserved_mwh = unserved_mwh,
        shifted_mwh = shifted_mwh,
        required_mwh = required_mwh,
        power_capacity_mw = power_capacity,
        energy_indices = copy(data.energy_indices),
        energy_capacity_mwh = energy_capacity,
        dispatch_mw = dispatch,
        load_shift_fraction = shift,
        unserved_mw = unserved,
        state_of_charge_mwh = energy_state,
        power_balance_shadow_price = balance_dual,
        scenario_operating_cost = scenario_operating_cost,
    )
end
