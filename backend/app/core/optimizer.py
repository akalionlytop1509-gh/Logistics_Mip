import math
import networkx as nx
import pandas as pd
from ortools.linear_solver import pywraplp


def _compute_crf(r: float, T: float) -> float:
    """Capital Recovery Factor CRF(r, T) = r*(1+r)^T / ((1+r)^T - 1) to annualize CAPEX."""
    if T is None or T <= 0:
        return 1.0
    if r is None or r <= 0:
        return 1.0 / float(T)
    factor = (1.0 + float(r)) ** float(T)
    return float(r) * factor / (factor - 1.0)


class HubLogisticsOptimizer:
    def __init__(
        self,
        data,
        k_road=1.0,
        hub_capacity=None,
        use_co2=False,
        use_empty_reposition=False,
        empty_cost_ratio=0.7,
        annualize_fixed_cost=False,
        discount_rate=None,
        project_life_years=None,
        carbon_price_per_ton=None,
    ):
        self.k_road = float(k_road) if k_road is not None else 1.0
        self.use_co2 = bool(use_co2)
        self.use_empty_reposition = bool(use_empty_reposition)
        self.empty_cost_ratio = float(empty_cost_ratio)
        self.annualize_fixed_cost = bool(annualize_fixed_cost)
        self._discount_rate_override = discount_rate
        self._project_life_override = project_life_years
        self._carbon_price_override = carbon_price_per_ton
        self.hub_capacity = hub_capacity or {}

        self.last_flow_breakdown = {}
        self.solver_status = None
        self.mip_gap = None
        self.cost_breakdown = {}
        self.empty_metrics = {}

        def get_col(df, *aliases):
            if df is None or df.empty and len(df.columns) == 0:
                return None
            low_cols = {c: str(c).lower().strip() for c in df.columns}
            for alias in aliases:
                al = alias.lower().strip()
                exact = next((c for c, lc in low_cols.items() if lc == al), None)
                if exact:
                    return exact
                partial = next((c for c, lc in low_cols.items() if al in lc), None)
                if partial:
                    return partial
            return None

        s_df = data['Supply']
        node_s = get_col(s_df, 'IP', 'Source', 'From', 'Node', 'Nguồn')
        val_s = get_col(s_df, 'SupplyValue', 'Supply', 'Cung', 'Value')
        self.supply_map = {}
        if node_s and val_s:
            self.supply_map = {
                str(r[node_s]).strip(): float(r[val_s])
                for _, r in s_df.iterrows()
                if pd.notna(r[node_s]) and pd.notna(r[val_s])
            }

        d_df = data['Demand']
        node_d = get_col(d_df, 'DC', 'Destination', 'To', 'Node', 'Đích')
        val_d = get_col(d_df, 'DemandValue', 'Demand', 'Cầu', 'Cau', 'Value')
        self.demand_map = {}
        if node_d and val_d:
            self.demand_map = {
                str(r[node_d]).strip(): float(r[val_d])
                for _, r in d_df.iterrows()
                if pd.notna(r[node_d]) and pd.notna(r[val_d])
            }

        arcs_df = data['Arcs'].copy().reset_index(drop=True)
        from_col = get_col(arcs_df, 'From', 'Từ', 'Origin')
        to_col = get_col(arcs_df, 'To', 'Đến', 'Destination')
        mode_col = get_col(arcs_df, 'Mode', 'Phương thức', 'Type', 'Loại')
        cap_col = get_col(arcs_df, 'Cap', 'Capacity', 'Công suất', 'Sức chứa')
        uc_col = get_col(arcs_df, 'UnitCost', 'Chi phí', 'Cost', 'Đơn giá')
        dist_col = get_col(arcs_df, 'Distance', 'Khoảng cách', 'Km', 'Dist')
        fc_col = get_col(arcs_df, 'FixedCost', 'Fixed', 'Phí mở', 'Cố định')
        en_col = get_col(arcs_df, 'Enabled', 'Active', 'Sử dụng')
        isexport_col = get_col(arcs_df, 'IsExport', 'Export', 'Xuất khẩu')

        if en_col and en_col in arcs_df.columns:
            en_num = pd.to_numeric(arcs_df[en_col], errors='coerce')
            en_bool = arcs_df[en_col].astype(str).str.strip().str.lower().isin(['true', '1', '1.0'])
            if en_num.notna().any() or en_bool.any():
                arcs_df = arcs_df[(en_num == 1) | en_bool]

        required_cols = [c for c in (from_col, to_col, mode_col) if c is not None]
        if required_cols:
            arcs_df = arcs_df.dropna(subset=required_cols)

        arcs_df[from_col] = arcs_df[from_col].astype(str).str.strip()
        arcs_df[to_col] = arcs_df[to_col].astype(str).str.strip()
        arcs_df[mode_col] = arcs_df[mode_col].astype(str).str.strip()

        if cap_col and cap_col in arcs_df.columns:
            arcs_df[cap_col] = pd.to_numeric(arcs_df[cap_col], errors='coerce').fillna(1000.0)
        else:
            arcs_df['Cap'] = 1000.0
            cap_col = 'Cap'

        if uc_col and uc_col in arcs_df.columns:
            arcs_df[uc_col] = pd.to_numeric(arcs_df[uc_col], errors='coerce').fillna(0.0)
        else:
            arcs_df['UnitCost'] = 0.0
            uc_col = 'UnitCost'

        if fc_col and fc_col in arcs_df.columns and fc_col not in (from_col, to_col, mode_col):
            arcs_df[fc_col] = pd.to_numeric(arcs_df[fc_col], errors='coerce').fillna(0.0)
        else:
            arcs_df['FixedCost'] = 0.0
            fc_col = 'FixedCost'

        if dist_col and dist_col in arcs_df.columns and dist_col not in (from_col, to_col, mode_col):
            arcs_df[dist_col] = pd.to_numeric(arcs_df[dist_col], errors='coerce').fillna(1.0)
        else:
            arcs_df['fallback_dist'] = 1.0
            dist_col = 'fallback_dist'

        if isexport_col and isexport_col in arcs_df.columns and isexport_col not in (from_col, to_col, mode_col):
            arcs_df[isexport_col] = pd.to_numeric(arcs_df[isexport_col], errors='coerce').fillna(0).astype(int)
        else:
            arcs_df['IsExport'] = 0
            isexport_col = 'IsExport'

        self.arcs = arcs_df
        self.arc_from = from_col
        self.arc_to = to_col
        self.arc_mode = mode_col
        self.arc_cap = cap_col
        self.arc_uc = uc_col
        self.arc_dist = dist_col
        self.arc_fc = fc_col
        self.arc_isexport = isexport_col

        self.nodes_info = data.get('nodes_info', {})
        self.port_nodes = set(
            arcs_df.loc[arcs_df[isexport_col] == 1, to_col]
            .astype(str).str.strip().unique()
        )
        for nid, info in self.nodes_info.items():
            node_type = str(info.get('node_type', '')).lower().strip()
            tier = pd.to_numeric(info.get('tier'), errors='coerce')
            if node_type == 'port' or (pd.notna(tier) and int(tier) == 0):
                self.port_nodes.add(str(nid).strip())

        p_df = data.get('Params', pd.DataFrame())
        self.params = {}
        if p_df is not None and not p_df.empty:
            p_key = get_col(p_df, 'Key', 'Param', 'Parameter', 'Tham số', 'Name')
            p_val = get_col(p_df, 'Value', 'Val', 'Giá trị')
            if p_key and p_val:
                self.params = {
                    str(r[p_key]).strip(): pd.to_numeric(r[p_val], errors='coerce')
                    for _, r in p_df.iterrows()
                    if pd.notna(r[p_key])
                }
        self.params_lower = {k.strip().lower(): v for k, v in self.params.items()}

        self.emission_factors = {}
        for key, val in self.params.items():
            k_lower = key.strip().lower()
            if k_lower.startswith('ef_') or k_lower.startswith('emissionfactor_'):
                sep = k_lower.index('_')
                mode_name_lower = k_lower[sep + 1:]
                if pd.notna(val) and float(val) > 0:
                    self.emission_factors[mode_name_lower] = float(val)
        self.co2_data_available = bool(self.emission_factors)

        total_s = sum(self.supply_map.values())
        total_d = sum(self.demand_map.values())
        raw_export = self._read_export_demand(data, total_s, total_d)
        self.export_demand_total = (
            float(raw_export)
            if raw_export is not None and not pd.isna(raw_export)
            else max(0.0, float(total_s - total_d))
        )

        existing_port_demand = sum(self.demand_map.get(port, 0) for port in self.port_nodes)
        port_demand_shortfall = max(0.0, self.export_demand_total - existing_port_demand)
        if port_demand_shortfall > 0 and self.port_nodes:
            export_per_port = int(port_demand_shortfall // len(self.port_nodes))
            remainder = int(port_demand_shortfall % len(self.port_nodes))
            for i, port in enumerate(sorted(self.port_nodes)):
                self.demand_map[port] = self.demand_map.get(port, 0) + export_per_port + (1 if i < remainder else 0)

        self.nodes = set(self.arcs[self.arc_from]) | set(self.arcs[self.arc_to])
        self.nodes.update(self.supply_map)
        self.nodes.update(self.demand_map)

        non_zero_costs = self.arcs[self.arc_uc][self.arcs[self.arc_uc] > 0]
        mean_uc = float(non_zero_costs.mean()) if not non_zero_costs.empty else 1.0
        self.loop_penalty = max(1e-4, mean_uc * 1e-4)

        self.arc_tuples = []
        for _, row in self.arcs.iterrows():
            u = str(row[self.arc_from]).strip()
            v = str(row[self.arc_to]).strip()
            if u == v:
                continue
            self.arc_tuples.append((
                u,
                v,
                str(row[self.arc_mode]).strip(),
                float(row[self.arc_cap]),
                float(row[self.arc_uc]),
                float(row[self.arc_dist]),
                float(row[self.arc_fc]),
                int(row[self.arc_isexport]),
            ))

        self.arc_lookup = {
            (u, v, m): {'is_export': is_export, 'dist': dist, 'uc': uc, 'fc': fc}
            for u, v, m, _, uc, dist, fc, is_export in self.arc_tuples
        }

        self.export_demand_by_port = self._allocate_export_to_ports()
        self.domestic_demand_total = sum(
            demand for node, demand in self.demand_map.items()
            if node not in self.port_nodes
        )

        self.discount_rate = (
            float(self._discount_rate_override)
            if self._discount_rate_override is not None
            else self._get_param_ci('discountrate (r)', 'discountrate', 'discount_rate', 'r', default=0.08)
        )
        self.project_life_years = (
            float(self._project_life_override)
            if self._project_life_override is not None
            else self._get_param_ci('projectlife (t)', 'projectlife', 'project_life', 't', default=30.0)
        )
        self.crf = (
            _compute_crf(self.discount_rate, self.project_life_years)
            if self.annualize_fixed_cost
            else 1.0
        )
        self.annualization_info = {
            'enabled': self.annualize_fixed_cost,
            'discount_rate': float(self.discount_rate),
            'project_life_years': float(self.project_life_years),
            'crf': round(float(self.crf), 6),
        }
        self.carbon_price_per_ton = (
            float(self._carbon_price_override)
            if self._carbon_price_override is not None
            else self._get_param_ci('carbonprice_usd_per_ton', 'carbonprice', 'carbon_price', 'lambdaco2', 'lambda_co2', default=0.0)
        )

    def _get_param_ci(self, *keys, default=None):
        for k in keys:
            val = self.params_lower.get(k.strip().lower())
            if val is not None and not pd.isna(val):
                return float(val)
        return default

    def _read_export_demand(self, data, total_s, total_d):
        parsed_export = data.get('ExportDemand', None)
        if parsed_export is not None and not pd.isna(parsed_export) and parsed_export > 0:
            return parsed_export
        for k, v in self.params.items():
            k_clean = str(k).lower().replace(' ', '').replace('_', '')
            if k_clean == 'exportdemand' and pd.notna(v):
                return v
        return max(0.0, total_s - total_d)

    def _allocate_export_to_ports(self):
        if not self.port_nodes or self.export_demand_total <= 0:
            return {}

        ports = sorted(self.port_nodes)
        weights = [max(0.0, float(self.demand_map.get(port, 0))) for port in ports]
        weight_total = sum(weights)
        if weight_total <= 0:
            weights = [1.0 for _ in ports]
            weight_total = float(len(ports))

        raw = [self.export_demand_total * weight / weight_total for weight in weights]
        base = [int(value) for value in raw]
        remainder = int(round(self.export_demand_total - sum(base)))
        fractions = sorted(
            range(len(ports)),
            key=lambda i: raw[i] - base[i],
            reverse=True,
        )
        for i in fractions[:max(0, remainder)]:
            base[i] += 1
        return {port: float(amount) for port, amount in zip(ports, base)}

    def _classify_node_type(self, node):
        info = self.nodes_info.get(node, {})
        explicit_type = str(info.get('node_type', '')).lower().strip()
        tier = pd.to_numeric(info.get('tier'), errors='coerce')
        if explicit_type == 'transshipment':
            return 'transship'
        if explicit_type in ('source', 'sink', 'port', 'transship'):
            return explicit_type
        if pd.notna(tier) and int(tier) == 0:
            return 'port'
        if node in self.port_nodes:
            return 'port'
        has_supply = self.supply_map.get(node, 0) > 0
        has_demand = self.demand_map.get(node, 0) > 0
        if has_supply and not has_demand:
            return 'source'
        if has_demand and not has_supply:
            return 'sink'
        return 'transship'

    def _is_sink(self, node):
        return self._classify_node_type(node) == 'sink'

    def _mode_limit_value(self, mode_name):
        m_low = str(mode_name).strip().lower()
        aliases = [f'k_{m_low}']
        if m_low in ('barge', 'water', 'waterway'):
            aliases.extend(['k_barge', 'k_water', 'k_waterway'])

        if m_low == 'road':
            if 0.0 <= self.k_road < 1.0:
                return self.k_road
            val = self._get_param_ci('k_road')
            if val is not None and math.isfinite(val) and 0.0 <= val < 1.0:
                return val
            return None

        val = self._get_param_ci(*aliases)
        if val is not None and math.isfinite(val) and 0.0 <= val < 1.0:
            return val
        return None

    def _required_total_flow(self):
        return float(self.domestic_demand_total + self.export_demand_total)

    def _validate_supply_need(self):
        total_supply = sum(self.supply_map.values())
        required = self._required_total_flow()
        if total_supply + 1e-6 < required:
            return False
        port_supply = sum(self.supply_map.get(port, 0) for port in self.port_nodes)
        return port_supply <= self.domestic_demand_total + 1e-6

    def solve(self):
        df, obj, y_sol = self._solve_linear_or_mip(use_integer=True)
        return df, obj, y_sol

    def solve_two_stage(self):
        df, obj, _ = self._solve_linear_or_mip(use_integer=True)
        return df, obj

    def solve_lp(self, fixed_y=None, use_arc_filtering=False):
        df, obj, _ = self._solve_linear_or_mip(use_integer=False, fixed_y=fixed_y)
        return df, obj

    def _solve_linear_or_mip(self, use_integer: bool, fixed_y=None):
        self.solver_status = "infeasible"
        self.mip_gap = None
        self.cost_breakdown = {}
        self.empty_metrics = {}

        if not self._validate_supply_need():
            return None, 0, None

        if use_integer:
            solver = pywraplp.Solver.CreateSolver('SCIP') or pywraplp.Solver.CreateSolver('CBC')
        else:
            solver = pywraplp.Solver.CreateSolver('GLOP')

        if not solver:
            return None, 0, None

        solver.SuppressOutput()
        time_limit = self._get_param_ci('timelimit', default=60.0)
        solver.SetTimeLimit(int(time_limit * 1000))

        dom, exp, mt, y = {}, {}, {}, {}
        out_arcs = {n: [] for n in self.nodes}
        in_arcs = {n: [] for n in self.nodes}

        for u, v, m, cap, _, _, _, _ in self.arc_tuples:
            key = (u, v, m)
            if not use_integer and fixed_y is not None and fixed_y.get(key, 0) == 0:
                cap_val = 0.0
            else:
                cap_val = float(cap)

            dom[key] = solver.NumVar(0.0, cap_val, f'dom_{u}_{v}_{m}')
            exp[key] = solver.NumVar(0.0, cap_val, f'exp_{u}_{v}_{m}')
            if self.use_empty_reposition:
                mt[key] = solver.NumVar(0.0, cap_val, f'mt_{u}_{v}_{m}')

            if use_integer:
                y[key] = solver.BoolVar(f'y_{u}_{v}_{m}')
                total_var = dom[key] + exp[key] + (mt[key] if self.use_empty_reposition else 0)
                solver.Add(total_var <= cap_val * y[key])
            else:
                total_var = dom[key] + exp[key] + (mt[key] if self.use_empty_reposition else 0)
                solver.Add(total_var <= cap_val)

            out_arcs[u].append(key)
            in_arcs[v].append(key)

        active_sinks = {n for n in self.nodes if self._is_sink(n) and len(out_arcs[n]) > 0}
        excluded_sinks = sorted(
            n for n in self.nodes
            if self._is_sink(n) and len(out_arcs[n]) == 0 and self.demand_map.get(n, 0) > 0
        )

        dom_gen_vars, exp_gen_vars = {}, {}
        inland_gen_terms = []

        for node in self.nodes:
            supply = float(self.supply_map.get(node, 0))
            demand = float(0 if node in self.port_nodes else self.demand_map.get(node, 0))
            dom_in = sum(dom[arc] for arc in in_arcs[node])
            dom_out = sum(dom[arc] for arc in out_arcs[node])
            exp_in = sum(exp[arc] for arc in in_arcs[node])
            exp_out = sum(exp[arc] for arc in out_arcs[node])

            if node in self.port_nodes:
                solver.Add(dom_in == 0)
                solver.Add(dom_out == supply)
                solver.Add(exp_in == float(self.export_demand_by_port.get(node, 0)))
                solver.Add(exp_out == 0)
                continue

            if self._is_sink(node):
                solver.Add(dom_in == demand)
                solver.Add(dom_out == 0)
                solver.Add(exp_in == 0)
                solver.Add(exp_out == 0)
                if self.use_empty_reposition:
                    mt_in = sum(mt[arc] for arc in in_arcs[node])
                    mt_out = sum(mt[arc] for arc in out_arcs[node])
                    target_empty_gen = demand if node in active_sinks else 0.0
                    solver.Add(mt_out - mt_in == target_empty_gen)
                continue

            dg = solver.NumVar(0.0, supply, f'dom_gen_{node}')
            eg = solver.NumVar(0.0, supply, f'exp_gen_{node}')
            dom_gen_vars[node] = dg
            exp_gen_vars[node] = eg
            solver.Add(dg + eg <= supply)
            solver.Add(dom_out - dom_in == dg - demand)
            solver.Add(exp_out - exp_in == eg)
            inland_gen_terms.append(dg + eg)

            if self.use_empty_reposition:
                mt_in = sum(mt[arc] for arc in in_arcs[node])
                mt_out = sum(mt[arc] for arc in out_arcs[node])
                solver.Add(mt_out - mt_in == demand - (dg + eg))

        if self.use_empty_reposition and self.port_nodes:
            active_sink_demand = sum(float(self.demand_map.get(n, 0)) for n in active_sinks)
            port_net_empty_out = sum(
                sum(mt[arc] for arc in out_arcs[p]) - sum(mt[arc] for arc in in_arcs[p])
                for p in self.port_nodes
            )
            solver.Add(port_net_empty_out == sum(inland_gen_terms) - active_sink_demand)

        self._add_side_constraints(solver, dom, exp, mt)

        objective = solver.Objective()
        self._set_objective(objective, dom, exp, mt, y if use_integer else None, fixed_y)
        objective.SetMinimization()

        status = solver.Solve()
        if status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            self.solver_status = "infeasible"
            return None, 0, None

        self.solver_status = "optimal" if status == pywraplp.Solver.OPTIMAL else "feasible"
        if use_integer:
            obj_val = objective.Value()
            try:
                best_bound = objective.BestBound()
                if abs(obj_val) > 1e-9:
                    self.mip_gap = max(0.0, abs(obj_val - best_bound) / abs(obj_val))
                else:
                    self.mip_gap = 0.0
            except Exception:
                self.mip_gap = 0.0
        else:
            self.mip_gap = 0.0

        def get_dom(k):
            return float(dom[k].solution_value())

        def get_exp(k):
            return float(exp[k].solution_value())

        def get_mt(k):
            return float(mt[k].solution_value()) if self.use_empty_reposition else 0.0

        if use_integer:
            y_sol = {k: int(round(y[k].solution_value())) for k in y}

            def get_y(k):
                flow_k = get_dom(k) + get_exp(k) + get_mt(k)
                return 1 if (y_sol[k] == 1 and flow_k > 1e-6) else 0
        else:
            y_sol = None

            def get_y(k):
                if fixed_y is not None:
                    flow_k = get_dom(k) + get_exp(k) + get_mt(k)
                    return 1 if (fixed_y.get(k, 0) == 1 and flow_k > 1e-6) else 0
                flow_k = get_dom(k) + get_exp(k) + get_mt(k)
                return 1 if flow_k > 1e-6 else 0

        df, real_total_cost = self._build_result_rows(
            get_dom=get_dom,
            get_exp=get_exp,
            get_mt=get_mt,
            get_y=get_y,
            include_fixed=(use_integer or fixed_y is not None),
        )

        if self.use_empty_reposition:
            self._compute_empty_metrics(get_mt, active_sinks, excluded_sinks)

        return df, real_total_cost, y_sol

    def _add_side_constraints(self, solver, dom, exp, mt):
        all_modes = {str(m).lower() for (_, _, m) in dom}
        total_loaded_teu_km = sum(
            (dom[key] + exp[key]) * self.arc_lookup[key]['dist']
            for key in dom
        )

        for mode_name in all_modes:
            k_val = self._mode_limit_value(mode_name)
            if k_val is not None:
                mode_loaded_teu_km = sum(
                    (dom[key] + exp[key]) * self.arc_lookup[key]['dist']
                    for key in dom
                    if str(key[2]).lower() == mode_name
                )
                solver.Add(mode_loaded_teu_km <= total_loaded_teu_km * float(k_val))

        for hub_node, cap_val in self.hub_capacity.items():
            matched = next(
                (
                    n for n in self.nodes
                    if n.lower().replace('-', '').replace(' ', '')
                    == hub_node.lower().replace('-', '').replace(' ', '')
                ),
                None,
            )
            if matched and cap_val is not None and float(cap_val) > 0:
                if matched in self.port_nodes:
                    # Port throughput = export inflow arriving at port + domestic import outflow leaving port
                    port_throughput = (
                        sum(exp[key] for key in dom if key[1] == matched)
                        + sum(dom[key] for key in dom if key[0] == matched)
                    )
                    solver.Add(port_throughput <= float(cap_val))
                else:
                    hub_inflow = sum(
                        dom[key] + exp[key] + (mt[key] if self.use_empty_reposition else 0)
                        for key in dom
                        if key[1] == matched
                    )
                    solver.Add(hub_inflow <= float(cap_val))

        if self.use_co2:
            raw_emax = self._get_param_ci('e_max', 'emax')
            if raw_emax is not None and math.isfinite(raw_emax) and raw_emax >= 0:
                ef_terms = []
                for u, v, m, _, _, dist, _, _ in self.arc_tuples:
                    ef = float(self.emission_factors.get(str(m).lower(), 0))
                    if ef > 0:
                        key = (u, v, m)
                        flow_expr = dom[key] + exp[key]
                        if self.use_empty_reposition:
                            flow_expr = flow_expr + self.empty_cost_ratio * mt[key]
                        ef_terms.append(flow_expr * (ef * dist))
                if ef_terms:
                    # E_max in Params is in tons CO2; ef is kg CO2/TEU-km -> *1000 kg
                    solver.Add(sum(ef_terms) <= float(raw_emax) * 1000.0)

    def _set_objective(self, objective, dom, exp, mt, y, fixed_y):
        carbon_price = self.carbon_price_per_ton if self.use_co2 else 0.0
        fixed_cost_offset = 0.0

        for u, v, m, _, uc, dist, fc, _ in self.arc_tuples:
            key = (u, v, m)
            ef = float(self.emission_factors.get(str(m).lower(), 0))
            loaded_coeff = (uc * dist) + (self.loop_penalty * dist)
            if self.use_co2 and ef > 0 and carbon_price > 0:
                # ef is kg CO2/TEU-km -> /1000 tons; carbon_price is USD/ton CO2
                loaded_coeff += (ef * dist / 1000.0) * carbon_price

            objective.SetCoefficient(dom[key], loaded_coeff)
            objective.SetCoefficient(exp[key], loaded_coeff)

            if self.use_empty_reposition:
                empty_coeff = (self.empty_cost_ratio * uc * dist) + (self.loop_penalty * dist)
                if self.use_co2 and ef > 0 and carbon_price > 0:
                    empty_coeff += self.empty_cost_ratio * (ef * dist / 1000.0) * carbon_price
                objective.SetCoefficient(mt[key], empty_coeff)

            fc_eff = float(fc) * self.crf
            if y is not None:
                objective.SetCoefficient(y[key], fc_eff)
            elif fixed_y is not None and fixed_y.get(key, 0) == 1:
                fixed_cost_offset += fc_eff

        if fixed_cost_offset > 0:
            objective.SetOffset(fixed_cost_offset)

    def _build_result_rows(self, get_dom, get_exp, get_mt, get_y, include_fixed: bool):
        rows = []
        self.last_flow_breakdown = {}
        carbon_price = self.carbon_price_per_ton if self.use_co2 else 0.0

        total_transport_cost = 0.0
        total_empty_cost = 0.0
        total_fixed_cost = 0.0
        total_raw_fixed_cost = 0.0
        total_co2_penalty_cost = 0.0

        for u, v, m, _, uc, dist, fc, _ in self.arc_tuples:
            key = (u, v, m)
            dom_flow = get_dom(key)
            exp_flow = get_exp(key)
            mt_flow = get_mt(key)
            loaded_flow = dom_flow + exp_flow
            total_flow = loaded_flow + mt_flow
            is_open = get_y(key)

            self.last_flow_breakdown[key] = {
                'domestic': dom_flow,
                'export': exp_flow,
                'empty': mt_flow,
                'total': total_flow,
            }

            if total_flow <= 1e-6:
                continue

            var_transport = loaded_flow * uc * dist
            var_empty = mt_flow * self.empty_cost_ratio * uc * dist
            raw_arc_fixed = float(fc) if (include_fixed and is_open) else 0.0
            arc_fixed = raw_arc_fixed * self.crf
            arc_real_cost = var_transport + var_empty + arc_fixed

            ef = float(self.emission_factors.get(str(m).lower(), 0))
            co2_tons = ((loaded_flow + self.empty_cost_ratio * mt_flow) * ef * dist / 1000.0) if (self.use_co2 and ef > 0) else 0.0
            co2_pen = (co2_tons * carbon_price) if (self.use_co2 and carbon_price > 0) else 0.0

            total_transport_cost += var_transport
            total_empty_cost += var_empty
            total_fixed_cost += arc_fixed
            total_raw_fixed_cost += raw_arc_fixed
            total_co2_penalty_cost += co2_pen

            has_dom = dom_flow > 1e-6
            has_exp = exp_flow > 1e-6
            has_mt = mt_flow > 1e-6
            active_types = sum([has_dom, has_exp, has_mt])
            if active_types > 1:
                flow_type = "Mixed"
            elif has_exp:
                flow_type = "Outbound/Export"
            elif has_mt:
                flow_type = "Empty Reposition"
            else:
                flow_type = "Inbound/Domestic"

            clean_total = int(round(total_flow)) if abs(total_flow - round(total_flow)) <= 1e-6 else float(total_flow)
            row_data = {
                'From': u,
                'To': v,
                'Mode': m,
                'Distance': round(dist, 2),
                'Flow': clean_total,
                'Loaded_Flow': round(loaded_flow, 2),
                'Loaded_TEU_km': round(loaded_flow * dist, 2),
                'Empty_TEU_km': round(mt_flow * dist, 2),
                'Domestic_Flow': round(dom_flow, 2),
                'Export_Flow': round(exp_flow, 2),
                'Empty_Flow': round(mt_flow, 2),
                'Flow_Type': flow_type,
                'Is_Open': int(is_open),
                # 0 = tuyến hiện trạng (FixedCost = 0 trong Excel), 1 = tuyến cần đầu tư mới (FixedCost > 0)
                'New_Investment': 1 if float(fc or 0) > 0 else 0,
                'Is_Export': 1 if (has_exp or v in self.port_nodes) else 0,
                'Variable_Cost': round(var_transport, 4),
                'Cost': round(arc_real_cost, 4),
                'FixedCost': round(arc_fixed, 4),
                'Raw_FixedCost': round(raw_arc_fixed, 4),
                'Empty_Cost': round(var_empty, 4),
            }
            if self.use_co2:
                row_data['CO2_Emission'] = round(co2_tons, 4)
            rows.append(row_data)

        total_real_cost = total_transport_cost + total_empty_cost + total_fixed_cost
        self.cost_breakdown = {
            'transport_cost': round(total_transport_cost, 2),
            'empty_reposition_cost': round(total_empty_cost, 2),
            'fixed_cost': round(total_fixed_cost, 2),
            'raw_fixed_cost': round(total_raw_fixed_cost, 2),
            'crf': round(float(self.crf), 6),
            'annualize_fixed_cost': self.annualize_fixed_cost,
            'co2_penalty_cost': round(total_co2_penalty_cost, 2),
            'total_real_cost': round(total_real_cost, 2),
        }

        return pd.DataFrame(rows), total_real_cost

    def _compute_empty_metrics(self, get_mt, active_sinks, excluded_sinks):
        empty_flow_total = 0.0
        port_empty_supply_teu = 0.0
        port_empty_return_teu = 0.0
        actual_empty_cost = 0.0

        for u, v, m, _, uc, dist, _, _ in self.arc_tuples:
            key = (u, v, m)
            mt_val = get_mt(key)
            if mt_val <= 1e-6:
                continue
            empty_flow_total += mt_val
            actual_empty_cost += mt_val * self.empty_cost_ratio * uc * dist
            if u in self.port_nodes:
                port_empty_supply_teu += mt_val
            if v in self.port_nodes:
                port_empty_return_teu += mt_val

        active_sink_demand = sum(float(self.demand_map.get(n, 0)) for n in active_sinks)
        street_turn_teu = max(0.0, active_sink_demand - port_empty_return_teu)

        # Estimate baseline cost if all street-turned TEUs had to return to port first
        baseline_extra_cost = 0.0
        if street_turn_teu > 1e-6 and self.port_nodes:
            G = nx.DiGraph()
            for u, v, m, _, uc, dist, _, _ in self.arc_tuples:
                w = self.empty_cost_ratio * uc * dist
                if not G.has_edge(u, v) or w < G[u][v]['weight']:
                    G.add_edge(u, v, weight=w)

            sink_costs = []
            for s_node in active_sinks:
                best_to_port = min(
                    (nx.shortest_path_length(G, s_node, p, weight='weight')
                     for p in self.port_nodes if nx.has_path(G, s_node, p)),
                    default=None,
                )
                if best_to_port is not None:
                    sink_costs.append((float(self.demand_map.get(s_node, 0)), best_to_port))

            if sink_costs:
                total_w = sum(d for d, _ in sink_costs)
                avg_return_unit_cost = sum(d * c for d, c in sink_costs) / total_w if total_w > 0 else 0.0
                baseline_extra_cost = street_turn_teu * avg_return_unit_cost

        self.empty_metrics = {
            'enabled': True,
            'empty_cost_ratio': self.empty_cost_ratio,
            'empty_flow_total': round(empty_flow_total, 2),
            'active_sink_empty_generated': round(active_sink_demand, 2),
            'street_turn_teu': round(street_turn_teu, 2),
            'port_empty_supply_teu': round(port_empty_supply_teu, 2),
            'port_empty_return_teu': round(port_empty_return_teu, 2),
            'empty_reposition_cost': round(actual_empty_cost, 2),
            'estimated_savings': round(max(0.0, baseline_extra_cost), 2),
            'excluded_sinks': excluded_sinks,
        }
