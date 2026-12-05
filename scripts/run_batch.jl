#!/usr/bin/env julia
# Solve every case in one or more prepared batch folders.
#
#     julia --project scripts/run_batch.jl runs/<batch> [runs/<batch2> ...] [--force]
#
# For each runs/<batch>/cases/<case>/ this writes summary.json, capacity.csv,
# dispatch.csv, scenario_results.csv and soc.csv, then collects every case into
# runs/<batch>/summary.csv. Cases that already have summary.json are skipped
# unless --force is given. If the batch spec has a [bisect] table, it also
# writes runs/<batch>/bisect.json.

include(joinpath(@__DIR__, "..", "src", "CurtailmentModel.jl"))
using .CurtailmentModel
using Gurobi, JSON3, CSV, DataFrames, Printf, Dates

function solve_case(case_dir, optimizer)
    data = load_case(case_dir)
    res = solve_model(data; optimizer)
    failures = check_solution(data, res)
    summary = summarize(data, res; failures)
    write_results(case_dir, data, res; summary)
    return summary
end

function collect_summaries(batch_dir)
    rows = Dict{String,Any}[]
    for name in sort(readdir(joinpath(batch_dir, "cases")))
        case_dir = joinpath(batch_dir, "cases", name)
        isfile(joinpath(case_dir, "summary.json")) || continue
        row = Dict{String,Any}("case" => name)
        case = JSON3.read(read(joinpath(case_dir, "case.json"), String))
        row["swept_param"] = isempty(case.swept) ? "base" : join(string.(keys(case.swept)), "+")
        for (k, v) in pairs(case.swept)
            row["swept_" * string(k)] = v
        end
        for (k, v) in pairs(JSON3.read(read(joinpath(case_dir, "summary.json"), String)))
            row[string(k)] = v === nothing ? missing : v
        end
        push!(rows, row)
    end
    isempty(rows) && return DataFrame()
    # Keep a stable column order: case info, swept values, then summary fields.
    first_keys = ["case", "swept_param"]
    swept = sort(unique(k for r in rows for k in keys(r) if startswith(k, "swept_") && k != "swept_param"))
    seen = Set(vcat(first_keys, swept))
    rest = String[]
    for r in rows
        summary_path = joinpath(batch_dir, "cases", r["case"], "summary.json")
        for k in keys(JSON3.read(read(summary_path, String)))
            ks = string(k)
            ks in seen || (push!(rest, ks); push!(seen, ks))
        end
    end
    columns = vcat(first_keys, swept, rest)
    return DataFrame([c => [get(r, c, missing) for r in rows] for c in columns])
end

"""
Find the smallest value of a scalar model field at which a summary metric is
at or below a threshold, assuming the metric is nonincreasing in the field
(e.g. emitting MW falls as the carbon price rises).
"""
function bisect(batch_dir, spec, optimizer)
    field = Symbol(spec.field)
    metric = Symbol(spec.metric)
    threshold = Float64(spec.threshold)
    lo, hi, tol = Float64(spec.lo), Float64(spec.hi), Float64(spec.tol)
    base_dir = joinpath(batch_dir, "cases", "base")
    isdir(base_dir) || error("bisect needs the base case (set include_base = true)")
    data = load_case(base_dir)
    evaluations = []
    function metric_at(x)
        s = summarize(merge(data, NamedTuple{(field,)}((x,))),
            solve_model(merge(data, NamedTuple{(field,)}((x,))); optimizer))
        value = getproperty(s, metric)
        push!(evaluations, (value = x, metric = value, status = s.status))
        @printf("  bisect %s = %.4f -> %s = %.6g\n", field, x, metric, value)
        return value
    end

    if metric_at(hi) > threshold
        result = (reached = false, value = nothing,
            note = "metric stays above threshold at hi; widen the range")
    elseif metric_at(lo) <= threshold
        result = (reached = true, value = lo, note = "threshold already met at lo")
    else
        while hi - lo > tol
            mid = (lo + hi) / 2
            metric_at(mid) <= threshold ? (hi = mid) : (lo = mid)
        end
        result = (reached = true, value = hi, note = "smallest value within tol")
    end
    out = (field = string(field), metric = string(metric), threshold = threshold,
        tol = tol, reached = result.reached, value = result.value, note = result.note,
        bracket = [lo, hi], evaluations = evaluations)
    open(joinpath(batch_dir, "bisect.json"), "w") do io
        JSON3.pretty(io, out)
        println(io)
    end
    return out
end

function run_batch(batch_dir; force = false, env = Gurobi.Env())
    optimizer = () -> Gurobi.Optimizer(env)
    batch = JSON3.read(read(joinpath(batch_dir, "batch.json"), String))
    case_names = sort(readdir(joinpath(batch_dir, "cases")))
    println("Batch $(batch.batch_id): $(length(case_names)) case(s)")
    log = open(joinpath(batch_dir, "run.log"), "a")
    println(log, "== run started ", now(), " (force = $force)")
    for (i, name) in enumerate(case_names)
        case_dir = joinpath(batch_dir, "cases", name)
        if !force && isfile(joinpath(case_dir, "summary.json"))
            @printf("[%d/%d] %-40s skipped (already solved)\n", i, length(case_names), name)
            continue
        end
        try
            s = solve_case(case_dir, optimizer)
            msg = @sprintf("[%d/%d] %-40s %s  cost %.4g  clean %.1f%%  %.2fs%s", i,
                length(case_names), name, s.status, s.cost_total,
                100 * coalesce(s.clean_energy_share, NaN), s.solve_time_s,
                s.checks_passed ? "" : "  CHECKS FAILED: " * s.failed_checks)
            println(msg)
            println(log, msg)
        catch err
            msg = sprint(showerror, err)
            @printf("[%d/%d] %-40s ERROR %s\n", i, length(case_names), name, msg)
            println(log, "$name ERROR $msg")
            write_json(joinpath(case_dir, "error.json"), (case = name, error = msg))
        end
    end

    summary = collect_summaries(batch_dir)
    CSV.write(joinpath(batch_dir, "summary.csv"), summary)
    println("Wrote ", joinpath(batch_dir, "summary.csv"), " (", nrow(summary), " rows)")

    spec = get(batch.spec, :bisect, nothing)
    if spec !== nothing && (force || !isfile(joinpath(batch_dir, "bisect.json")))
        println("Bisecting $(spec.field) on $(spec.metric) <= $(spec.threshold)")
        out = bisect(batch_dir, spec, optimizer)
        println("  -> ", out.reached ? "$(out.field) = $(out.value)" : out.note)
        println(log, "bisect: ", out.reached ? "$(out.field) = $(out.value)" : out.note)
    end
    close(log)
    return summary
end

function main(args)
    force = "--force" in args
    dirs = filter(a -> !startswith(a, "--"), args)
    isempty(dirs) && error("usage: julia --project scripts/run_batch.jl runs/<batch> [...] [--force]")
    env = Gurobi.Env()
    for dir in dirs
        run_batch(abspath(dir); force, env)
    end
end

if abspath(PROGRAM_FILE) == @__FILE__
    main(ARGS)
end
