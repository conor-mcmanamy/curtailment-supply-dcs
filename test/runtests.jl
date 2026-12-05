# Run with: julia --project test/runtests.jl
include(joinpath(@__DIR__, "..", "src", "CurtailmentModel.jl"))
using .CurtailmentModel
using Test

# Two candidates (one BESS, one VPP) and one two-hour event.
smoke_data() = (
    p_max = [4.0, 4.0],
    p_cap_cost = [40.0, 80.0],
    resource_type = ["BESS", "VPP"],
    energy_indices = [1],
    e_max = [1.0, 0],
    e_cap_cost = [10.0, 0.0],
    eta = [0.9, 1.0],
    marginal_cost = [5.0, 20.0],
    emissions_rate = [0.0, 0.5],
    availability = reshape([1.0, 1.0, 0.8, 0.8], 1, 2, 2),
    scenario_weight = [1.0],
    duration = [2],
    kappa = [0.5],
    start_hour = [16],
    demand = [8.0 8.0],
    sigma_max = 0.02,
    shift_cost = 10.0,
    events_per_year = 19.0,
    carbon_price = 50.0,
    unserved_penalty = 1000.0,
)

@testset "smoke test" begin
    data = smoke_data()
    res = solve_model(data)
    @test isempty(check_solution(data, res))
    s = summarize(data, res)
    @test s.checks_passed
    # Shifting (10 $/MWh) is cheaper than any backup, so it is used to the limit.
    @test all(isapprox.(res.load_shift_fraction, data.sigma_max; atol = 1e-7))
    @test isapprox(s.cost_shift, 19 * 2 * 0.02 * 8 * 10; rtol = 1e-8)
    @test 0 <= s.clean_energy_share <= 1
end

@testset "load shift cost above backup cost turns shifting off" begin
    data = merge(smoke_data(), (shift_cost = 1e5,))
    res = solve_model(data)
    @test isempty(check_solution(data, res))
    @test all(res.load_shift_fraction .<= 1e-7)
end

@testset "fixed-duration storage" begin
    data = merge(smoke_data(), (fixed_duration = [3.0, 0.0], e_max = [100.0, 0.0]))
    res = solve_model(data)
    @test isempty(check_solution(data, res))
    @test isapprox(res.energy_capacity_mwh[1], 3.0 * res.power_capacity_mw[1]; atol = 1e-6)
end

@testset "negative power cost with minimum duration" begin
    data = merge(smoke_data(), (p_cap_cost = [-40.0, 80.0], min_duration = [2.0, 0.0], e_max = [100.0, 0.0]))
    res = solve_model(data)
    @test isempty(check_solution(data, res))
    @test isapprox(res.power_capacity_mw[1], data.p_max[1]; atol = 1e-6)
    @test res.energy_capacity_mwh[1] >= 2.0 * res.power_capacity_mw[1] - 1e-6
end
