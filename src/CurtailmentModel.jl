"""
    CurtailmentModel

Two-stage stochastic capacity-expansion LP for data-center backup supply under
grid curtailment (formulation in Section 3 of the report). Load with

    include("src/CurtailmentModel.jl"); using .CurtailmentModel

Main entry points:

- `load_case(path)`: model data from a prepared `inputs.json`
- `solve_model(data)`: build and solve; returns a results NamedTuple
- `check_solution(data, results)`: list of failed consistency checks (empty = pass)
- `summarize(data, results)`: flat scalar summary used for batch comparisons
- `write_results(dir, data, results)`: CSV and JSON outputs for one case
- `display_diagnostics(data, results)`: notebook tables
"""
module CurtailmentModel

using JuMP
using Gurobi
using JSON3
using CSV
using DataFrames
using Printf

export validate_data, build_model, solve_model, check_solution, summarize,
    load_case, write_results, write_json, display_diagnostics, resource_labels

include("model.jl")
include("results.jl")
include("io.jl")
include("display.jl")

end
