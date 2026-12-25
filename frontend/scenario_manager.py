import math


SCENARIOS = []


def make_scenario_config(
    name: str,
    k_road: float = 1.0,
    solver_strategy: str = "MIP",
    use_hub_capacity: bool = True,
    use_co2: bool = True,
    use_empty_reposition: bool = False,
    empty_cost_ratio: float = 0.7,
    annualize_fixed_cost: bool = True,
    carbon_price_per_ton: float = 0.0,
) -> dict:
    return {
        "name": str(name).strip() or "Scenario",
        "k_road": float(k_road),
        "solver_strategy": str(solver_strategy).upper(),
        "use_hub_capacity": bool(use_hub_capacity),
        "use_co2": bool(use_co2),
        "use_empty_reposition": bool(use_empty_reposition),
        "empty_cost_ratio": float(empty_cost_ratio),
        "annualize_fixed_cost": bool(annualize_fixed_cost),
        "carbon_price_per_ton": float(carbon_price_per_ton),
    }


def _mode_value(mode_distribution, *names):
    wanted = {name.lower() for name in names}
    total = 0.0
    for mode, value in (mode_distribution or {}).items():
        if str(mode).strip().lower() in wanted:
            total += float(value or 0)
    return total


def summarize_scenario_result(
    scenario_name,
    response,
    k_road=None,
    solver_strategy=None,
    annualize_fixed_cost=None,
    use_empty_reposition=None,
    carbon_price_per_ton=None,
):
    metrics = response.get("metrics") or {}
    mode_distribution = metrics.get("Mode_Distribution") or {}
    mode_dist_teu_km = metrics.get("Mode_Distribution_TEU_km") or mode_distribution

    total_flow = float(metrics.get("Total_Flow") or 0)
    road_flow = _mode_value(mode_distribution, "road")
    rail_flow = _mode_value(mode_distribution, "rail")
    water_flow = _mode_value(mode_distribution, "sea", "barge", "water", "waterway")

    road_teu_km = _mode_value(mode_dist_teu_km, "road")
    rail_teu_km = _mode_value(mode_dist_teu_km, "rail")
    water_teu_km = _mode_value(mode_dist_teu_km, "sea", "barge", "water", "waterway")
    total_teu_km = sum(float(v or 0) for v in mode_dist_teu_km.values())

    road_share_teu_km = (road_teu_km / total_teu_km * 100.0) if total_teu_km > 0 else 0.0
    rail_share_teu_km = (rail_teu_km / total_teu_km * 100.0) if total_teu_km > 0 else 0.0
    water_share_teu_km = (water_teu_km / total_teu_km * 100.0) if total_teu_km > 0 else 0.0

    results_flow = response.get("results_flow") or []
    active_routes = sum(1 for row in results_flow if float(row.get("Flow") or 0) > 0)
    cost_bd = response.get("cost_breakdown") or {}

    return {
        "scenario": scenario_name,
        "k_road_limit": k_road,
        "solver_strategy": solver_strategy,
        "status": response.get("status", "unknown"),
        "solver_status": response.get("solver_status"),
        "mip_gap": response.get("mip_gap"),
        "objective_value": float(response.get("objective_value") or 0),
        "transport_cost": float(cost_bd.get("transport_cost") or 0),
        "fixed_cost": float(cost_bd.get("fixed_cost") or 0),
        "raw_fixed_cost": float(cost_bd.get("raw_fixed_cost") or 0),
        "empty_cost": float(cost_bd.get("empty_reposition_cost") or 0),
        "co2_total": response.get("co2_total"),
        "total_flow": total_flow,
        "total_teu_km": total_teu_km,
        "active_routes": active_routes,
        "road_flow": road_flow,
        "rail_flow": rail_flow,
        "water_flow": water_flow,
        "road_teu_km": road_teu_km,
        "rail_teu_km": rail_teu_km,
        "water_teu_km": water_teu_km,
        "road_share_pct": road_share_teu_km,
        "road_share_teu_km_pct": road_share_teu_km,
        "rail_share_teu_km_pct": rail_share_teu_km,
        "water_share_teu_km_pct": water_share_teu_km,
        "export_flow": float(metrics.get("Export_Flow") or 0),
        "domestic_flow": float(metrics.get("Domestic_Flow") or 0),
        "annualize_fixed_cost": annualize_fixed_cost,
        "use_empty_reposition": use_empty_reposition,
        "carbon_price_per_ton": carbon_price_per_ton,
        "message": response.get("message", ""),
    }


def compute_pareto_and_mac(rows: list) -> list:
    """
    Sort feasible scenarios by cost, compute % changes and Marginal Abatement Cost (MAC),
    and objectively identify the Pareto frontier and knee point (Eco-Sweet Spot).
    """
    if not rows:
        return []

    enriched = [dict(r) for r in rows]
    for r in enriched:
        r.setdefault("cost_change_pct", None)
        r.setdefault("co2_reduction_pct", None)
        r.setdefault("incremental_mac", None)
        r.setdefault("avg_mac_vs_base", None)
        r["is_pareto"] = False
        r["is_pareto_knee"] = False

    feasible = [
        r for r in enriched
        if r.get("status") == "optimal" and r.get("co2_total") is not None
    ]
    if not feasible:
        return enriched

    feasible.sort(key=lambda r: float(r["objective_value"]))
    base_cost = float(feasible[0]["objective_value"])
    base_co2 = float(feasible[0]["co2_total"])

    for idx, r in enumerate(feasible):
        cost = float(r["objective_value"])
        co2 = float(r["co2_total"])
        r["cost_change_pct"] = ((cost - base_cost) / base_cost * 100.0) if base_cost > 0 else 0.0
        r["co2_reduction_pct"] = ((base_co2 - co2) / base_co2 * 100.0) if base_co2 > 0 else 0.0
        if idx > 0:
            prev_cost = float(feasible[idx - 1]["objective_value"])
            prev_co2 = float(feasible[idx - 1]["co2_total"])
            dc = cost - prev_cost
            de = prev_co2 - co2
            r["incremental_mac"] = (dc / de) if de > 1e-6 else None
            de_base = base_co2 - co2
            r["avg_mac_vs_base"] = ((cost - base_cost) / de_base) if de_base > 1e-6 else None

    # Pareto frontier: non-dominated in (minimize cost, minimize co2)
    pareto = []
    min_co2_so_far = float("inf")
    for r in feasible:
        co2 = float(r["co2_total"])
        if co2 < min_co2_so_far - 1e-6:
            r["is_pareto"] = True
            pareto.append(r)
            min_co2_so_far = co2

    # Objective knee point on normalized Pareto frontier (max perpendicular distance to chord)
    if len(pareto) >= 3:
        c_min = float(pareto[0]["objective_value"])
        c_max = float(pareto[-1]["objective_value"])
        e_max = float(pareto[0]["co2_total"])
        e_min = float(pareto[-1]["co2_total"])
        c_span = max(c_max - c_min, 1e-9)
        e_span = max(e_max - e_min, 1e-9)

        # Normalized endpoints: P0 = (0, 1), P_last = (1, 0) -> line x + y - 1 = 0
        best_dist = -1.0
        best_pt = None
        for r in pareto[1:-1]:
            xn = (float(r["objective_value"]) - c_min) / c_span
            yn = (float(r["co2_total"]) - e_min) / e_span
            # Distance to chord from (0,1) to (1,0), positive when below chord (convex trade-off)
            dist = (1.0 - xn - yn) / math.sqrt(2.0)
            if dist > best_dist:
                best_dist = dist
                best_pt = r
        if best_pt is not None and best_dist > 0:
            best_pt["is_pareto_knee"] = True

    return enriched
