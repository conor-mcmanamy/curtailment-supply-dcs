# Notebook display of one solved case.

_html_escape(value) = replace(string(value),
    "&" => "&amp;", "<" => "&lt;", ">" => "&gt;", "\"" => "&quot;", "'" => "&#39;")

function _html_table(headers, rows)
    header_html = join(("<th>$(_html_escape(h))</th>" for h in headers))
    rows_html = join(("<tr>" * join(("<td>$(_html_escape(v))</td>" for v in row)) * "</tr>"
        for row in rows))
    return HTML("<table style='border-collapse:collapse'><thead><tr>" * header_html *
        "</tr></thead><tbody>" * rows_html * "</tbody></table>")
end

"""
    display_diagnostics(data, results; max_scenarios = 3)

Print cost components and build by resource, then hourly dispatch tables for up
to `max_scenarios` representative scenarios (highest annual cost, longest
duration, deepest curtailment).
"""
function display_diagnostics(data, results; max_scenarios = 3)
    max_scenarios >= 1 || throw(ArgumentError("max_scenarios must be at least 1"))
    nω = length(data.duration)
    labels = resource_labels(data)
    s = summarize(data, results)

    println("Termination status: ", results.termination_status)
    println(@sprintf("Total objective cost: %.2f", results.objective))
    println(@sprintf("  Power capacity investment (incl. fixed O&M): %.2f", results.power_investment_cost))
    println(@sprintf("  Energy capacity investment: %.2f", results.energy_investment_cost))
    println(@sprintf("  Annual expected operating cost: %.2f", results.annual_expected_operating_cost))
    println(@sprintf("    running %.2f | carbon %.2f | load shift %.2f | unserved %.2f",
        s.cost_running, s.cost_carbon, s.cost_shift, s.cost_unserved))
    println(@sprintf("Clean share: %.1f%% of backup energy, %.1f%% of installed MW",
        100 * s.clean_energy_share, 100 * s.clean_capacity_share))
    isempty(s.failed_checks) || println("FAILED CHECKS: ", s.failed_checks)

    capacity_rows = Vector{Vector{String}}()
    for label in unique(labels)
        p_mw = sum(results.power_capacity_mw[g] for g in eachindex(labels) if labels[g] == label)
        e_mwh = sum((results.energy_capacity_mwh[i]
            for (i, g) in enumerate(results.energy_indices) if labels[g] == label); init = 0.0)
        push!(capacity_rows, [label, @sprintf("%.3f", p_mw), @sprintf("%.3f", e_mwh)])
    end
    println("\nBuilt capacity by resource type:")
    display(_html_table(["Resource type", "Power (MW)", "Energy (MWh)"], capacity_rows))

    if nω <= max_scenarios
        selected = collect(1:nω)
    else
        candidates = unique([argmax(results.scenario_operating_cost), argmax(data.duration),
            argmax(data.kappa)])
        selected = candidates[1:min(max_scenarios, length(candidates))]
    end
    println("\nShowing hourly dispatch for scenario(s): ", join(selected, ", "),
        " (", length(selected), " of ", nω, ").")

    for ω in selected
        println("\nScenario $ω: start hour $(data.start_hour[ω]), duration $(data.duration[ω]) h, " *
            "depth $(data.kappa[ω]), weight $(round(data.scenario_weight[ω]; digits = 4))")
        headers = ["Hour", "Demand MW", "Load shift %", "Curtailment MW"]
        append!(headers, ["$label MW" for label in unique(labels)])
        append!(headers, ["Unserved MW", "Balance dual \$/MWh"])
        rows = Vector{Vector{String}}()
        scale = data.events_per_year * data.scenario_weight[ω]
        for t in 1:data.duration[ω]
            hour = mod(data.start_hour[ω] + t - 1, 24)
            curtailed = (data.kappa[ω] - results.load_shift_fraction[ω, t]) * data.demand[ω, t]
            cells = [string(hour), @sprintf("%.3f", data.demand[ω, t]),
                @sprintf("%.1f%%", 100 * results.load_shift_fraction[ω, t]),
                @sprintf("%.3f", curtailed)]
            for label in unique(labels)
                mw = sum(results.dispatch_mw[g, ω, t] for g in eachindex(labels) if labels[g] == label)
                push!(cells, @sprintf("%.3f", mw))
            end
            append!(cells, [@sprintf("%.3f", results.unserved_mw[ω, t]),
                @sprintf("%.2f", results.power_balance_shadow_price[ω, t] / scale)])
            push!(rows, cells)
        end
        display(_html_table(headers, rows))
    end

    println("\nBalance duals are shown per MWh of that event-hour: the raw JuMP dual of " *
        "`dispatch + unserved = remaining curtailed load` divided by events_per_year x scenario weight.")
    return nothing
end
