import io
import hashlib
import pandas as pd
from app.utils.excel_parser import load_logistics_data
from app.core.optimizer import HubLogisticsOptimizer
from app.core.postprocess import analyze_results
from app.utils.validator import validate_logistics_data

_PARSED_DATA_CACHE = {}


def get_data_from_bytes(file_hash: str, file_bytes: bytes):
    if file_hash in _PARSED_DATA_CACHE:
        return _PARSED_DATA_CACHE[file_hash]

    data = load_logistics_data(io.BytesIO(file_bytes))
    if len(_PARSED_DATA_CACHE) > 10:
        _PARSED_DATA_CACHE.clear()
    _PARSED_DATA_CACHE[file_hash] = data
    return data


# Container chuẩn dùng để quy đổi: 40'DC (1 cont = 2 TEU)
TEU_PER_CONTAINER = 2.0


def _compute_container_fleet(total_teu: float) -> dict:
    teu = max(0.0, float(total_teu or 0.0))
    count = round(teu / TEU_PER_CONTAINER, 1)
    return {
        "total_teu": round(teu, 2),
        "teu_per_container": TEU_PER_CONTAINER,
        "container_count": count,
        "tare_tons": round(count * 3700.0 / 1000.0, 2),
        "max_payload_tons": round(count * 26780.0 / 1000.0, 2),
        "volume_m3": round(count * 67.7, 1),
    }


def run_optimization(
    file_bytes: bytes,
    k_road: float,
    solve_mode: str,
    use_hub_capacity: bool,
    use_co2: bool = False,
    use_empty_reposition: bool = False,
    empty_cost_ratio: float = 0.7,
    annualize_fixed_cost: bool = False,
    discount_rate: float = None,
    project_life_years: float = None,
    carbon_price_per_ton: float = None,
):
    """
    Orchestrates the optimization process:
    1. Parse Excel data
    2. Validate & Run Optimizer (SCIP MIP or GLOP LP)
    3. Post-process metrics, container fleet & node balances
    """
    try:
        file_hash = hashlib.sha256(file_bytes).hexdigest()
        data = get_data_from_bytes(file_hash, file_bytes)
    except Exception as e:
        raise ValueError(f"Failed to parse Excel file: {str(e)}")

    hub_cap = data.get('HubCapacity', {}) if use_hub_capacity else {}

    try:
        optimizer = HubLogisticsOptimizer(
            data,
            k_road=k_road,
            hub_capacity=hub_cap,
            use_co2=use_co2,
            use_empty_reposition=use_empty_reposition,
            empty_cost_ratio=empty_cost_ratio,
            annualize_fixed_cost=annualize_fixed_cost,
            discount_rate=discount_rate,
            project_life_years=project_life_years,
            carbon_price_per_ton=carbon_price_per_ton,
        )
    except Exception as e:
        raise ValueError(f"Failed to initialize optimizer: {str(e)}")

    is_valid, validation_errors, validation_warnings = validate_logistics_data(data, optimizer)
    if not is_valid:
        return {
            "status": "infeasible",
            "solver_status": "infeasible",
            "mip_gap": None,
            "message": "Dữ liệu không hợp lệ. Vui lòng sửa các lỗi sau:\n- " + "\n- ".join(validation_errors),
            "objective_value": 0,
            "warnings": validation_warnings,
            "metrics": {},
            "results_flow": [],
            "network_data": {"warnings": validation_warnings},
        }

    if solve_mode.upper() == "MIP":
        results_df, obj_val = optimizer.solve_two_stage()
    else:
        results_df, obj_val = optimizer.solve_lp()

    if results_df is None or results_df.empty:
        total_s = sum(optimizer.supply_map.values())
        total_d = sum(optimizer.demand_map.values())
        if total_s < total_d:
            msg = f"Dữ liệu không hợp lệ: Tổng Cung ({total_s:,.0f}) nhỏ hơn Tổng Cầu + Xuất khẩu ({total_d:,.0f})."
        else:
            msg = (
                f"Mô hình Infeasible (Không tìm thấy lời giải). Tổng Cung ({total_s:,.0f}) >= Tổng Cầu ({total_d:,.0f}), "
                "nhưng mạng lưới bị tắc nghẽn. Hãy kiểm tra: 1) Capacity các tuyến (Arcs); "
                "2) Kết nối từ Nguồn đến Đích; 3) Ràng buộc k_road, E_max hoặc Hub Capacity."
            )
        return {
            "status": "infeasible",
            "solver_status": optimizer.solver_status or "infeasible",
            "mip_gap": None,
            "message": msg,
            "objective_value": 0,
            "warnings": validation_warnings,
            "metrics": {},
            "results_flow": [],
            "network_data": {},
        }

    metrics = analyze_results(
        results_df,
        obj_val,
        port_nodes=optimizer.port_nodes,
        demand_map=optimizer.demand_map,
        export_demand_total=optimizer.export_demand_total,
    )

    co2_total = None
    if use_co2 and "CO2_Emission" in results_df.columns:
        co2_total = float(results_df["CO2_Emission"].sum())

    # Quy đổi số container 40' trên từng tuyến
    results_df["Containers"] = (results_df["Flow"].astype(float) / TEU_PER_CONTAINER).round(1)
    results_df = results_df.where(pd.notna(results_df), None)

    container_summary = _compute_container_fleet(metrics.get("Total_Flow", 0))
    empty_metrics = optimizer.empty_metrics if use_empty_reposition else {}
    excluded_sinks = empty_metrics.get("excluded_sinks", []) if empty_metrics else []
    if excluded_sinks:
        validation_warnings = list(validation_warnings) + [
            f"Các điểm dỡ hàng sau chưa có tuyến đi ra trong Excel nên không thể điều tiết container rỗng: {', '.join(excluded_sinks)}."
        ]

    nodes_info = data.get('nodes_info', {})
    node_balance = []
    inflow_map = {}
    outflow_map = {}
    empty_in_map = {}
    empty_out_map = {}
    if not results_df.empty:
        valid_flows = results_df[pd.notna(results_df['Flow'])]
        if not valid_flows.empty:
            inflow_map = valid_flows.groupby('To')['Flow'].sum().to_dict()
            outflow_map = valid_flows.groupby('From')['Flow'].sum().to_dict()
            if 'Empty_Flow' in valid_flows.columns:
                empty_in_map = valid_flows.groupby('To')['Empty_Flow'].sum().to_dict()
                empty_out_map = valid_flows.groupby('From')['Empty_Flow'].sum().to_dict()

    for node in optimizer.nodes:
        inflow = float(inflow_map.get(node, 0.0))
        outflow = float(outflow_map.get(node, 0.0))
        empty_in = float(empty_in_map.get(node, 0.0))
        empty_out = float(empty_out_map.get(node, 0.0))
        supply = float(optimizer.supply_map.get(node, 0))
        demand = float(optimizer.demand_map.get(node, 0))
        info = nodes_info.get(node, {})
        node_balance.append({
            'node': node,
            'node_name': info.get('node_name', node),
            'node_type': info.get('node_type', 'transship'),
            'tier': info.get('tier', None),
            'design_cap': info.get('design_cap', None),
            'supply': supply,
            'demand': demand,
            'inflow': inflow,
            'outflow': outflow,
            'inflow_cont': round(inflow / TEU_PER_CONTAINER, 1),
            'outflow_cont': round(outflow / TEU_PER_CONTAINER, 1),
            'empty_in': round(empty_in, 2),
            'empty_out': round(empty_out, 2),
            'balance': round(inflow - outflow + supply - demand, 4),
        })

    return {
        "status": "optimal",
        "solver_status": optimizer.solver_status or "optimal",
        "mip_gap": optimizer.mip_gap,
        "objective_value": obj_val,
        "co2_total": co2_total,
        "cost_breakdown": optimizer.cost_breakdown,
        "annualization_info": optimizer.annualization_info,
        "empty_metrics": empty_metrics,
        "container_summary": container_summary,
        "warnings": validation_warnings,
        "metrics": metrics,
        "results_flow": results_df.to_dict(orient="records"),
        "node_balance": node_balance,
        "network_data": {
            "supply_map": optimizer.supply_map,
            "demand_map": optimizer.demand_map,
            "port_nodes": list(optimizer.port_nodes),
            "export_demand_total": optimizer.export_demand_total,
            "nodes": list(optimizer.nodes),
            "all_arcs": data['Arcs'].to_dict(orient="records"),
            "nodes_info": nodes_info,
        },
    }
