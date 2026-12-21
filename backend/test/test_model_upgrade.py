import sys
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("ortools")

from app.core.optimizer import HubLogisticsOptimizer
from app.services.solver_service import run_optimization
from app.utils.excel_parser import load_logistics_data


def _sample_data(k_rail="inf", e_max=None):
    params = [
        ("exportDemand", 40),
        ("TimeLimit", 10),
        ("EF_road", 0.12),
        ("EF_rail", 0.05),
        ("EF_barge", 0.03),
        ("lambdaCO2", 1.0),
    ]
    if k_rail is not None:
        params.append(("K_rail", k_rail))
    if e_max is not None:
        params.append(("E_max", e_max))

    return {
        "Supply": pd.DataFrame({"IP": ["PORT", "SRC"], "Supply": [30, 70]}),
        "Demand": pd.DataFrame({"DC": ["SINK"], "Demand": [60]}),
        "Arcs": pd.DataFrame({
            "From": ["PORT", "SRC", "SRC", "SRC", "SINK", "SINK"],
            "To": ["SINK", "SINK", "PORT", "PORT", "SRC", "PORT"],
            "Mode": ["Road", "Rail", "Rail", "Road", "Road", "Road"],
            "Distance": [10, 10, 10, 10, 10, 20],
            "UnitCost": [1.5, 0.8, 0.8, 1.5, 1.5, 1.5],
            "Cap": [100, 100, 100, 100, 100, 100],
            "FixedCost": [0, 50, 50, 0, 0, 0],
            "Enabled": [1, 1, 1, 1, 1, 1],
            "IsExport": [0, 0, 1, 1, 0, 0],
        }),
        "Params": pd.DataFrame(params, columns=["Key", "Value"]),
        "nodes_info": {
            "PORT": {"node_type": "port", "tier": 0},
            "SRC": {"node_type": "source", "tier": 1},
            "SINK": {"node_type": "sink", "tier": 2},
        },
        "ExportDemand": 40,
    }


def test_fide_exact_scip_objective_and_k_road_unconstrained():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    data = load_logistics_data(str(fide_path))
    opt = HubLogisticsOptimizer(data, k_road=1.0, use_empty_reposition=False)
    df, obj = opt.solve_two_stage()

    assert df is not None and not df.empty
    assert opt.solver_status == "optimal"
    assert obj == pytest.approx(254_173_000, rel=1e-5)
    assert df["Cost"].sum() == pytest.approx(obj, rel=1e-5)


def test_lp_mode_only_marks_used_arcs_and_cost_matches_objective():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    data = load_logistics_data(str(fide_path))
    opt = HubLogisticsOptimizer(data, k_road=1.0, use_empty_reposition=False)
    df, obj = opt.solve_lp()

    assert df is not None and not df.empty
    assert (df["Flow"] > 1e-6).all()
    assert (df["Is_Open"] == 1).all()
    assert (df["FixedCost"] == 0).all()
    assert df["Cost"].sum() == pytest.approx(obj, rel=1e-5)


def test_uppercase_k_rail_and_emax_enforced_in_both_mip_and_lp():
    data = _sample_data(k_rail=0.3, e_max=1.5)
    for use_int in (True, False):
        opt = HubLogisticsOptimizer(data, k_road=1.0, use_co2=True)
        df, obj, _ = opt._solve_linear_or_mip(use_integer=use_int)
        assert df is not None and not df.empty
        total_arc_flow = df["Flow"].sum()
        rail_flow = df.loc[df["Mode"] == "Rail", "Flow"].sum()
        assert rail_flow <= total_arc_flow * 0.3 + 1e-5
        assert df["CO2_Emission"].sum() <= 1.5 + 1e-5
        assert df["Cost"].sum() == pytest.approx(obj, rel=1e-5)


def test_fide_empty_container_repositioning_real_arcs_only():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    data = load_logistics_data(str(fide_path))
    opt = HubLogisticsOptimizer(data, k_road=1.0, use_empty_reposition=True, empty_cost_ratio=0.7)
    df, obj = opt.solve_two_stage()

    assert df is not None and not df.empty
    assert opt.solver_status == "optimal"
    assert obj == pytest.approx(298_627_375, rel=1e-4)
    assert opt.empty_metrics["street_turn_teu"] == pytest.approx(2_065_000, abs=1.0)
    assert opt.empty_metrics["port_empty_return_teu"] == pytest.approx(0.0, abs=1.0)
    assert opt.empty_metrics["excluded_sinks"] == []

    # Check empty conservation at every sink
    for node in opt.nodes:
        mt_in = sum(
            info["empty"]
            for (_, v, _), info in opt.last_flow_breakdown.items()
            if v == node
        )
        mt_out = sum(
            info["empty"]
            for (u, _, _), info in opt.last_flow_breakdown.items()
            if u == node
        )
        if node in ("DC2-BN", "KCN2-HN", "KCN2-HY", "MASAN", "AEON"):
            assert mt_out - mt_in == pytest.approx(opt.demand_map[node], abs=1e-3)


def test_containers_specs_and_fleet_math():
    frontend_dir = str(Path(__file__).resolve().parents[2] / "frontend")
    if frontend_dir not in sys.path:
        sys.path.insert(0, frontend_dir)

    from components import containers

    assert containers.CONTAINER_COLOR == "#E53935"
    assert containers.CONTAINER_SPEC["hex"] == "#E53935"
    assert containers.CONTAINER_SPEC["teu"] == 2
    assert "<svg" in containers.get_container_svg()
    assert containers.get_container_svg_data_uri().startswith("data:image/svg+xml;base64,")

    assert containers.teu_to_containers(1000) == pytest.approx(500.0)
    fleet = containers.compute_container_fleet(1000)
    assert fleet["container_count"] == pytest.approx(500.0)


def test_solver_service_end_to_end_with_fide():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    res = run_optimization(
        file_bytes=fide_path.read_bytes(),
        k_road=1.0,
        solve_mode="MIP",
        use_hub_capacity=False,
        use_co2=True,
        use_empty_reposition=True,
        empty_cost_ratio=0.7,
    )
    assert res["status"] == "optimal"
    assert res["solver_status"] == "optimal"
    assert res["empty_metrics"]["street_turn_teu"] > 0
    assert res["container_summary"]["container_count"] > 0
    assert any(nb.get("inflow_cont", 0) > 0 for nb in res["node_balance"])
    assert isinstance(res["warnings"], list)

    rows = res["results_flow"]
    assert all(r.get("New_Investment") in (0, 1) for r in rows)
    assert any(r["New_Investment"] == 0 and (r.get("FixedCost") or 0) == 0 for r in rows)
    assert any(r["New_Investment"] == 1 and (r.get("FixedCost") or 0) > 0 for r in rows)


def test_route_visualizations_and_charts_build():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    frontend_dir = str(Path(__file__).resolve().parents[2] / "frontend")
    if frontend_dir not in sys.path:
        sys.path.insert(0, frontend_dir)

    import plotly.graph_objects as go
    from components import map as viz_map
    from components import charts as viz_charts

    res = run_optimization(
        file_bytes=fide_path.read_bytes(),
        k_road=1.0,
        solve_mode="MIP",
        use_hub_capacity=False,
        use_co2=False,
        use_empty_reposition=True,
        empty_cost_ratio=0.7,
    )
    results_df = pd.DataFrame(res["results_flow"])
    net_data = res["network_data"]
    all_arcs_df = pd.DataFrame(net_data["all_arcs"])

    routes_df, info, supply, demand, ports = viz_map.prepare_routes(
        results_df,
        all_arcs_df,
        net_data["supply_map"],
        net_data["demand_map"],
        set(net_data["port_nodes"]),
        net_data["nodes_info"],
    )
    all_nodes = sorted(set(routes_df["From"]) | set(routes_df["To"]))

    for flow_type in ("domestic", "export", "empty"):
        segs = viz_map.filter_segments(routes_df, flow_type=flow_type)
        assert len(segs) > 0
        sankey_fig = viz_map.build_sankey_figure(segs, info, supply, demand, ports)
        geo_fig = viz_map.build_geo_figure(segs, info, supply, demand, ports, all_nodes=all_nodes)
        assert isinstance(sankey_fig, go.Figure)
        assert isinstance(geo_fig, go.Figure)

    assert isinstance(viz_charts.create_container_by_mode_chart(results_df), go.Figure)
    assert isinstance(viz_charts.create_node_container_chart(res["node_balance"]), go.Figure)
    assert isinstance(
        viz_charts.create_flow_direction_container_chart(res["metrics"], res["empty_metrics"]),
        go.Figure,
    )


def test_fide_distances_symmetric_and_no_nan_fixed_cost():
    fide_path = Path("data/Fide.xlsx")
    if not fide_path.exists():
        pytest.skip("data/Fide.xlsx not found")

    arcs = pd.read_excel(fide_path, "Arcs")
    assert arcs["FixedCost"].isna().sum() == 0

    dist_map = {
        (str(r["From"]).strip(), str(r["To"]).strip(), str(r["Mode"]).strip()): float(r["Distance (km)"])
        for _, r in arcs.iterrows()
    }
    for (u, v, m), d1 in dist_map.items():
        if (v, u, m) in dist_map:
            assert d1 == pytest.approx(dist_map[(v, u, m)], abs=1e-6)
