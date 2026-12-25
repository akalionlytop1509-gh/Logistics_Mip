import sys
import os
import io
import glob
import hashlib
from pathlib import Path

# Enforce UTF-8 for Windows stdout before anything else
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import importlib
import inspect

import streamlit as st
import pandas as pd

import api_client
import scenario_manager

import components.map as viz_map
import components.charts as viz_charts
import components.containers as viz_cont

if (
    "annualize_fixed_cost" not in inspect.signature(api_client.optimize_network).parameters
    or not hasattr(viz_charts, "create_pareto_tradeoff_chart")
    or len(getattr(scenario_manager, "SCENARIOS", [])) > 0
):
    for _mod_name in (
        "app.core.optimizer",
        "app.core.postprocess",
        "app.services.solver_service",
        "api_client",
        "scenario_manager",
        "components.charts",
        "utils.export",
    ):
        _mod = sys.modules.get(_mod_name)
        if _mod is not None:
            try:
                importlib.reload(_mod)
            except Exception:
                pass
    api_client = importlib.reload(api_client)
    scenario_manager = importlib.reload(scenario_manager)
    viz_charts = importlib.reload(viz_charts)
    st.cache_data.clear()


# ─────────────────────────────────────────────────────────────────────────────
# PAGE CONFIG & STYLE
# ─────────────────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Multimodal Network Optimizer",
    page_icon="🚚",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [data-testid="stAppViewContainer"], .stText, .stMarkdown { font-family: 'Inter', sans-serif; }
h1, h2, h3, h4, [data-testid="stMetricValue"], [data-testid="stMetricLabel"] { font-family: 'Inter', sans-serif !important; }
div[data-testid="stMetric"] { border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.8rem 1rem; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
.stTabs [data-baseweb="tab-list"] { gap: 8px; }
.stTabs [aria-selected="true"] { border-bottom: 2px solid #3b82f6 !important; font-weight: 600 !important; }
#MainMenu, footer, .stDeployButton { visibility: hidden; }
[data-testid="stHeader"] { background-color: transparent !important; }
[data-testid="stDecoration"] { display: none !important; }
.step-badge { display:inline-block; width:26px; height:26px; line-height:26px; border-radius:50%;
              text-align:center; font-weight:700; color:white; margin-right:8px; }
.legend-dot { display:inline-block; width:12px; height:12px; border-radius:50%; margin-right:6px; vertical-align:middle; }
.legend-line { display:inline-block; width:22px; height:4px; border-radius:2px; margin-right:6px; vertical-align:middle; }
</style>
""",
    unsafe_allow_html=True,
)

_candidate_root = Path(__file__).parent.parent
root_path = _candidate_root if (_candidate_root / "data").exists() else Path(__file__).parent

for key, default in (("results", None), ("run_params", None), ("run_file_id", None)):
    st.session_state.setdefault(key, default)


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────
def _find_sheet(xls, *names):
    wanted = {n.lower() for n in names}
    return next((s for s in xls.sheet_names if s.strip().lower() in wanted), None)


def _find_col(df, *keys):
    for k in keys:
        for c in df.columns:
            if k.lower() in str(c).lower():
                return c
    return None


@st.cache_data(show_spinner=False)
def summarize_input(file_bytes: bytes) -> dict:
    """Đọc nhanh file Excel để tóm tắt dữ liệu đầu vào và nhận diện đơn vị tiền."""
    out = {"currency": "VND", "sheets": {}, "n_nodes": 0, "n_arcs": 0, "n_existing": 0,
           "n_new": 0, "supply": 0.0, "demand": 0.0, "error": None}
    try:
        xls = pd.ExcelFile(io.BytesIO(file_bytes))
        for s in xls.sheet_names:
            df = pd.read_excel(xls, sheet_name=s)
            if not df.empty:
                out["sheets"][s] = df

        arcs_s = _find_sheet(xls, "arcs", "arcs (mip)", "arcs (lp)", "cung đường")
        params_s = _find_sheet(xls, "params", "parameters", "tham số")
        if arcs_s:
            arcs = out["sheets"].get(arcs_s, pd.DataFrame())
            if any("usd" in str(c).lower() or "$" in str(c) for c in arcs.columns):
                out["currency"] = "USD"
            en_col = _find_col(arcs, "enabled", "active")
            if en_col is not None:
                arcs = arcs[pd.to_numeric(arcs[en_col], errors="coerce").fillna(0) == 1]
            fc_col = _find_col(arcs, "fixedcost", "fixed")
            from_col, to_col = _find_col(arcs, "from"), _find_col(arcs, "to")
            out["n_arcs"] = len(arcs)
            if fc_col is not None:
                fc = pd.to_numeric(arcs[fc_col], errors="coerce").fillna(0)
                out["n_new"] = int((fc > 0).sum())
                out["n_existing"] = int((fc <= 0).sum())
            if from_col is not None and to_col is not None:
                out["n_nodes"] = len(set(arcs[from_col].astype(str)) | set(arcs[to_col].astype(str)))
        if out["currency"] == "VND" and params_s:
            p = out["sheets"].get(params_s, pd.DataFrame())
            if any(p[c].astype(str).str.contains(r"usd|\$", case=False, regex=True).any() for c in p.columns):
                out["currency"] = "USD"
        sup_s, dem_s = _find_sheet(xls, "supply", "cung"), _find_sheet(xls, "demand", "cầu")
        for sheet, key in ((sup_s, "supply"), (dem_s, "demand")):
            if sheet:
                df = out["sheets"].get(sheet, pd.DataFrame())
                col = _find_col(df, key, "value")
                if col is not None:
                    out[key] = float(pd.to_numeric(df[col], errors="coerce").fillna(0).sum())
    except Exception as e:  # pragma: no cover - chỉ để hiển thị
        out["error"] = str(e)
    return out


def money(x, currency):
    if not isinstance(x, (int, float)) or pd.isna(x):
        return "—"
    return f"\\${x:,.0f}" if currency == "USD" else f"{x:,.0f} VND"


def step_header(num, title, done, active):
    color = "#16a34a" if done else ("#2563eb" if active else "#94a3b8")
    icon = "✓" if done else str(num)
    st.markdown(
        f"<h4 style='margin:0'><span class='step-badge' style='background:{color}'>{icon}</span>{title}</h4>",
        unsafe_allow_html=True,
    )


# ─────────────────────────────────────────────────────────────────────────────
# SIDEBAR — HƯỚNG DẪN & CHÚ GIẢI
# ─────────────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### 🚚 Multimodal Network Optimizer")
    st.caption("Tối ưu mạng lưới vận tải container đa phương thức")
    st.divider()
    st.markdown("#### Quy trình 3 bước")
    st.markdown(
        "1. **Chọn dữ liệu** — file Excel (Nodes, Arcs, Supply, Demand, Params).\n"
        "2. **Thiết lập kịch bản** — kéo thanh trượt hoặc bật/tắt ràng buộc.\n"
        "3. **Xem kết quả** — tự động tính lại và cập nhật lộ trình, bảng tuyến, phân tích."
    )
    st.caption("Mô hình tự động chạy lại mỗi khi bạn thay đổi thiết lập ở Bước 2.")
    st.divider()
    st.markdown("#### Chú giải màu")
    st.markdown(
        "".join(
            f"<div><span class='legend-line' style='background:{c}'></span>{m}</div>"
            for m, c in (("Road (đường bộ)", "#868e96"), ("Rail (đường sắt)", "#2b8a3e"),
                         ("Barge (thuỷ nội địa)", "#e64980"), ("Sea (biển)", "#7950f2"))
        )
        + "<div style='height:6px'></div>"
        + "".join(
            f"<div><span class='legend-dot' style='background:{s['color']}'></span>{s['label']}</div>"
            for s in viz_map.NODE_STYLE.values()
        )
        + f"<div style='height:6px'></div><div><span class='legend-dot' style='background:{viz_cont.CONTAINER_COLOR};border-radius:2px'></span>Container 40' (1 cont = 2 TEU)</div>",
        unsafe_allow_html=True,
    )


# ─────────────────────────────────────────────────────────────────────────────
# HEADER
# ─────────────────────────────────────────────────────────────────────────────
st.title("Multimodal Network Optimizer")
st.caption("Chọn dữ liệu → thiết lập kịch bản → tự động tối ưu → đọc kết quả.")

# ─────────────────────────────────────────────────────────────────────────────
# BƯỚC 1 — DỮ LIỆU
# ─────────────────────────────────────────────────────────────────────────────
file_bytes, file_id = None, None
with st.container(border=True):
    step_header(1, "Chọn dữ liệu đầu vào", done=True, active=False)
    c_src, c_pick = st.columns([1, 3])
    with c_src:
        source = st.radio("Nguồn dữ liệu", ["File có sẵn", "Tải file lên"], label_visibility="collapsed")
    with c_pick:
        if source == "File có sẵn":
            local_files = sorted(glob.glob(str(root_path / "data" / "*.xlsx")))
            names = [os.path.relpath(f, str(root_path)) for f in local_files]
            if names:
                chosen = st.selectbox("Chọn file", names, label_visibility="collapsed")
                with open(root_path / chosen, "rb") as f:
                    file_bytes = f.read()
            else:
                st.info("Thư mục `data/` chưa có file .xlsx — hãy chọn **Tải file lên**.")
        else:
            up = st.file_uploader("Tải file Excel (.xlsx)", type=["xlsx"], label_visibility="collapsed")
            if up:
                file_bytes = up.getvalue()

    if file_bytes:
        file_id = hashlib.sha256(file_bytes).hexdigest()
        summary = summarize_input(file_bytes)
        if summary["error"]:
            st.error(f"Không đọc được file: {summary['error']}")
        m1, m2, m3 = st.columns(3)
        m1.metric("Số node", summary["n_nodes"])
        m2.metric("Tuyến khả dụng", summary["n_arcs"])
        m3.metric("Tuyến hiện trạng (0)", summary["n_existing"], help="FixedCost = 0 trong Excel: tuyến đã có, không cần đầu tư.")
        m4, m5, m6 = st.columns(3)
        m4.metric("Tuyến đầu tư mới (1)", summary["n_new"], help="FixedCost > 0 trong Excel: phải trả chi phí đầu tư nếu mô hình chọn mở.")
        m5.metric("Tổng cung", f"{summary['supply']:,.0f}", help="Theo đơn vị trong sheet Supply (thường là 1000 TEU).")
        m6.metric("Tổng cầu", f"{summary['demand']:,.0f}", help="Theo đơn vị trong sheet Demand (thường là 1000 TEU).")
        with st.expander("🔎 Xem dữ liệu gốc trong file"):
            for sheet_name, df in summary["sheets"].items():
                st.markdown(f"**{sheet_name}** · {len(df)} dòng")
                st.dataframe(df, width="stretch", hide_index=True, height=220)
    else:
        summary = None

if not file_bytes:
    st.stop()

currency = summary["currency"] if summary else "VND"

# Đổi file → xoá kết quả cũ
if st.session_state["run_file_id"] and st.session_state["run_file_id"] != file_id:
    st.session_state["results"] = None
    st.session_state["run_params"] = None
    st.session_state["run_file_id"] = None
    st.session_state.pop("scenario_comparison_rows", None)

# ─────────────────────────────────────────────────────────────────────────────
# BƯỚC 2 — THIẾT LẬP KỊCH BẢN
# ─────────────────────────────────────────────────────────────────────────────
with st.container(border=True):
    step_header(2, "Thiết lập kịch bản", done=True, active=False)
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("**Cơ bản**")
        solve_label = st.radio(
            "Phương pháp giải",
            ["MIP — chính xác, có tính phí đầu tư tuyến (khuyến nghị)", "LP — nhanh, bỏ qua phí đầu tư"],
            index=0,
        )
        max_road_pct = st.slider(
            "Giới hạn tỷ trọng đường bộ", 0, 100, 100, 5, format="%d%%",
            help="100% = không giới hạn. 50% = ít nhất một nửa luồng phải đi Rail/Barge/Sea. 0% = cấm đường bộ.",
        )
        use_hub_capacity = st.toggle(
            "Áp dụng công suất hub (Design_Cap trong sheet Nodes)", value=False,
        )
    with col_b:
        st.markdown("**Nâng cao**")
        use_empty_reposition = st.toggle(
            "Điều tiết container rỗng (street-turn)", value=True,
            help="Vỏ rỗng sau khi dỡ hàng được chuyển thẳng sang KCN cần đóng hàng trên các tuyến có trong Excel, thay vì quay về cảng.",
        )
        empty_cost_pct = st.slider(
            "Chi phí chở rỗng so với hàng đầy", 30, 100, 70, 5, format="%d%%",
            help="Chỉ dùng khi bật điều tiết container rỗng.",
        )
        use_co2 = st.toggle(
            "Tính phát thải CO₂", value=False,
            help="Cần các khoá EF_road, EF_rail, EF_barge… trong sheet Params.",
        )
        annualize_fixed_cost = st.toggle(
            "Quy đổi vốn đầu tư hàng năm (EAC theo r, T)",
            value=False,
            help="Nhân FixedCost với hệ số thu hồi vốn CRF(r, T) từ sheet Params để đồng bộ kỳ tài chính 1 năm.",
        )

params = {
    "k_road": max_road_pct / 100.0,
    "solve_mode": "MIP" if solve_label.startswith("MIP") else "LP",
    "use_hub_capacity": use_hub_capacity,
    "use_co2": use_co2,
    "use_empty_reposition": use_empty_reposition,
    "empty_cost_ratio": empty_cost_pct / 100.0,
    "annualize_fixed_cost": annualize_fixed_cost,
}

if (
    st.session_state["results"] is None
    or st.session_state["run_file_id"] != file_id
    or st.session_state["run_params"] != params
):
    with st.spinner("Đang giải mô hình tối ưu…"):
        try:
            st.session_state["results"] = api_client.optimize_network(file_bytes=file_bytes, **params)
            st.session_state["run_params"] = params
            st.session_state["run_file_id"] = file_id
            st.session_state.pop("scenario_comparison_rows", None)
        except Exception as e:
            st.error(f"❌ Lỗi khi chạy mô hình: {e}")
            st.stop()

response = st.session_state["results"]
run_params = st.session_state["run_params"]

# ─────────────────────────────────────────────────────────────────────────────
# BƯỚC 3 — KẾT QUẢ
# ─────────────────────────────────────────────────────────────────────────────
step_header(3, "Kết quả tối ưu", done=False, active=True)

if response.get("status") == "infeasible" or not response.get("results_flow"):
    st.error(f"❌ **Không tìm được lời giải**: {response.get('message', 'Kiểm tra tổng cung ≥ tổng cầu + xuất khẩu.')}")
    st.stop()

metrics = response.get("metrics", {})
results_df = pd.DataFrame(response.get("results_flow", []))
network_data = response.get("network_data", {})
active_df = results_df[results_df["Flow"] > 0].copy()
if "New_Investment" not in active_df.columns:
    active_df["New_Investment"] = (pd.to_numeric(active_df.get("FixedCost", 0), errors="coerce").fillna(0) > 0).astype(int)

obj_val = response.get("objective_value", 0)
co2_total = response.get("co2_total")
cost_bd = response.get("cost_breakdown") or {}
empty_metrics = response.get("empty_metrics") or {}
solver_st = (response.get("solver_status") or "optimal").upper()

status_txt = "✅ Lời giải tối ưu" if solver_st != "FEASIBLE" else "⚠️ Lời giải khả thi (hết thời gian giải)"
st.caption(
    f"{status_txt} · {run_params['solve_mode']} · Đường bộ ≤ {run_params['k_road']*100:.0f}% · "
    f"Hub: {'có giới hạn' if run_params['use_hub_capacity'] else 'không giới hạn'} · "
    f"Rỗng: {'bật' if run_params['use_empty_reposition'] else 'tắt'} · CO₂: {'bật' if run_params['use_co2'] else 'tắt'}"
)

n_new = int(active_df["New_Investment"].sum())
k1, k2 = st.columns(2)
k1.metric("Tổng chi phí", money(obj_val, currency).replace("\\", ""))
k2.metric("Hàng phục vụ", f"{metrics.get('Total_Flow', 0):,.0f} TEU")
k3, k4 = st.columns(2)
k3.metric("Quy đổi container 40'", f"{viz_cont.teu_to_containers(metrics.get('Total_Flow', 0)):,.0f} cont")
k4.metric("Tuyến được dùng", f"{len(active_df)}", f"{n_new} tuyến đầu tư mới", delta_color="off")

if cost_bd:
    ann_info = response.get("annualization_info") or {}
    eac_note = (
        f" (EAC r={ann_info.get('discount_rate', 0.08)*100:.1f}%, T={ann_info.get('project_life_years', 30):.0f} năm, CRF={ann_info.get('crf', 1):.4f}; CAPEX gốc {money(cost_bd.get('raw_fixed_cost', 0), currency)})"
        if ann_info.get("enabled") and cost_bd.get("raw_fixed_cost", 0) > 0
        else ""
    )
    st.caption(
        f"Cơ cấu chi phí: vận chuyển hàng **{money(cost_bd.get('transport_cost', 0), currency)}** · "
        f"đầu tư mở tuyến **{money(cost_bd.get('fixed_cost', 0), currency)}**{eac_note} · "
        f"chở rỗng **{money(cost_bd.get('empty_reposition_cost', 0), currency)}**"
        + (f" · CO₂ **{co2_total:,.2f} tấn**" if (run_params["use_co2"] and co2_total is not None) else "")
    )
if run_params["use_empty_reposition"] and empty_metrics:
    st.caption(
        f"🔄 Street-turn: tái sử dụng **{empty_metrics.get('street_turn_teu', 0):,.0f} TEU** rỗng "
        f"(≈ {viz_cont.teu_to_containers(empty_metrics.get('street_turn_teu', 0)):,.0f} cont) · "
        f"tiết kiệm ước tính **{money(empty_metrics.get('estimated_savings', 0), currency)}** so với trả rỗng về cảng."
    )
warns = response.get("warnings") or []
if run_params["use_co2"] and not co2_total:
    warns = list(warns) + ["Đã bật CO₂ nhưng phát thải = 0: kiểm tra EF_road/EF_rail/EF_barge và lambdaCO2 trong sheet Params."]
if warns:
    with st.expander(f"ℹ️ {len(warns)} lưu ý từ mô hình"):
        for w in warns:
            st.markdown(f"- {w}")

tab_route, tab_table, tab_analysis, tab_compare = st.tabs(
    ["🗺️ Lộ trình tuyến", "📋 Bảng tuyến", "📊 Phân tích", "🔄 So sánh kịch bản"]
)

# ── TAB: LỘ TRÌNH ────────────────────────────────────────────────────────────
with tab_route:
    @st.fragment
    def render_routes():
        routes_df, info, supply, demand, ports = viz_map.prepare_routes(
            results_df,
            pd.DataFrame(network_data.get("all_arcs", [])),
            network_data.get("supply_map", {}),
            network_data.get("demand_map", {}),
            set(network_data.get("port_nodes", [])),
            network_data.get("nodes_info", {}),
        )
        all_nodes = sorted(set(routes_df["From"]) | set(routes_df["To"])) if not routes_df.empty else []
        geo_ok = viz_map.has_coordinates(info, all_nodes)

        c1, c2 = st.columns([1.2, 2])
        with c1:
            view_opts = ["Sơ đồ luồng"] + (["Bản đồ địa lý"] if geo_ok else [])
            view = st.radio("Kiểu biểu đồ", view_opts, horizontal=True,
                            help="Sơ đồ luồng: xếp node theo thứ tự đi của hàng, không có đường cắt nhau. "
                                 "Bản đồ địa lý: vị trí thật theo Latitude/Longitude trong sheet Nodes.")
        with c2:
            ft_keys = ["domestic", "export", "empty"] + (["all"] if view == "Bản đồ địa lý" else [])
            if not run_params["use_empty_reposition"]:
                ft_keys = [k for k in ft_keys if k != "empty"]
            flow_type = st.radio("Chiều luồng", ft_keys, horizontal=True,
                                 format_func=lambda k: viz_map.FLOW_TYPES[k][0])
        c3, c4, c5 = st.columns([2, 1.5, 1])
        with c3:
            mode_opts = sorted(routes_df["Mode"].unique()) if not routes_df.empty else []
            modes = st.multiselect("Phương thức", mode_opts, default=mode_opts)
        with c4:
            focus = st.selectbox("Xem riêng một node", ["(Tất cả)"] + all_nodes)
        with c5:
            show_labels = st.toggle("Hiện số TEU", value=True, disabled=(view != "Bản đồ địa lý"))

        segs = viz_map.filter_segments(
            routes_df, flow_type, modes, None if focus == "(Tất cả)" else focus
        )
        title = viz_map.FLOW_TYPES[flow_type][0]
        if not segs:
            st.info("Không có tuyến nào khớp bộ lọc đang chọn.")
            return
        if view == "Sơ đồ luồng":
            fig = viz_map.build_sankey_figure(segs, info, supply, demand, ports, title=title)
            st.caption("Hàng chảy từ trái sang phải · màu dải = phương thức · độ rộng dải = số TEU · rê chuột để xem TEU và số cont 40'.")
        else:
            fig = viz_map.build_geo_figure(segs, info, supply, demand, ports, all_nodes=all_nodes,
                                           show_labels=show_labels, title=title)
            st.caption("Mũi tên chỉ chiều đi · hai chiều ngược nhau cong về hai phía · độ dày = số TEU (k = nghìn TEU) · cuộn chuột để phóng to.")
        if fig is not None:
            st.plotly_chart(fig, width="stretch", config={"scrollZoom": True})

    render_routes()

# ── TAB: BẢNG TUYẾN ──────────────────────────────────────────────────────────
with tab_table:
    tbl = pd.DataFrame({
        "Từ": active_df["From"],
        "Đến": active_df["To"],
        "Phương thức": active_df["Mode"],
        "Đầu tư mới": active_df["New_Investment"].astype(int),
        "Hàng đi (TEU)": active_df.get("Domestic_Flow", 0),
        "Hàng về (TEU)": active_df.get("Export_Flow", 0),
        "Rỗng (TEU)": active_df.get("Empty_Flow", 0),
        "Tổng (TEU)": active_df["Flow"].astype(float),
        "Cont 40'": (active_df["Flow"].astype(float) / viz_cont.TEU_PER_CONTAINER).round(0),
        "Chi phí vận chuyển": active_df["Cost"].astype(float) - active_df.get("FixedCost", 0),
        "Phí đầu tư": active_df.get("FixedCost", 0),
        "Tổng chi phí": active_df["Cost"].astype(float),
    })
    if "CO2_Emission" in active_df.columns:
        tbl["CO₂ (tấn)"] = active_df["CO2_Emission"]
    if not run_params["use_empty_reposition"]:
        tbl = tbl.drop(columns=["Rỗng (TEU)"])

    f1, f2 = st.columns([1.4, 2])
    with f1:
        inv_filter = st.radio("Lọc tuyến", ["Tất cả", "Hiện trạng (0)", "Đầu tư mới (1)"], horizontal=True)
    with f2:
        tbl_modes = st.multiselect("Phương thức ", sorted(tbl["Phương thức"].unique()),
                                   default=sorted(tbl["Phương thức"].unique()))
    view_tbl = tbl[tbl["Phương thức"].isin(tbl_modes)]
    if inv_filter.startswith("Hiện trạng"):
        view_tbl = view_tbl[view_tbl["Đầu tư mới"] == 0]
    elif inv_filter.startswith("Đầu tư"):
        view_tbl = view_tbl[view_tbl["Đầu tư mới"] == 1]
    view_tbl = view_tbl.sort_values(["Đầu tư mới", "Tổng (TEU)"], ascending=[False, False])

    st.caption(
        f"**{(tbl['Đầu tư mới'] == 0).sum()}** tuyến hiện trạng · **{(tbl['Đầu tư mới'] == 1).sum()}** tuyến đầu tư mới · "
        f"tổng phí đầu tư {money(float(tbl['Phí đầu tư'].sum()), currency)}. "
        "Cột **Đầu tư mới**: 0 = tuyến đã có (FixedCost = 0 trong Excel), 1 = tuyến cần chi phí đầu tư."
    )
    cur = "USD" if currency == "USD" else "VND"
    money_fmt = "dollar" if currency == "USD" else "localized"
    st.dataframe(
        view_tbl,
        width="stretch",
        hide_index=True,
        column_config={
            "Đầu tư mới": st.column_config.NumberColumn(
                "Đầu tư mới (0/1)", format="%d",
                help="0 = tuyến hiện trạng đã có · 1 = tuyến cần chi phí đầu tư mới",
            ),
            **{c: st.column_config.NumberColumn(c, format="localized")
               for c in ("Hàng đi (TEU)", "Hàng về (TEU)", "Rỗng (TEU)", "Tổng (TEU)", "Cont 40'")},
            **{c: st.column_config.NumberColumn(f"{c} ({cur})", format=money_fmt)
               for c in ("Chi phí vận chuyển", "Phí đầu tư", "Tổng chi phí")},
        },
    )
    st.download_button(
        "⬇️ Tải bảng tuyến (CSV)", view_tbl.to_csv(index=False).encode("utf-8-sig"),
        "bang_tuyen.csv", "text/csv",
    )

# ── TAB: PHÂN TÍCH ───────────────────────────────────────────────────────────
with tab_analysis:
    node_balance = response.get("node_balance", [])
    st.markdown("#### Cân bằng tại từng node")
    if node_balance:
        nb = pd.DataFrame(node_balance)
        cols = {
            "node_name": "Node", "node_type": "Loại", "supply": "Cung (TEU)", "demand": "Cầu (TEU)",
            "inflow": "Vào (TEU)", "outflow": "Ra (TEU)", "inflow_cont": "Cont vào", "outflow_cont": "Cont ra",
            "empty_in": "Rỗng vào (TEU)", "empty_out": "Rỗng ra (TEU)", "design_cap": "Công suất thiết kế",
        }
        if not run_params["use_empty_reposition"]:
            cols.pop("empty_in"), cols.pop("empty_out")
        nb = nb[[c for c in cols if c in nb.columns]].rename(columns=cols)
        st.dataframe(
            nb, width="stretch", hide_index=True,
            column_config={c: st.column_config.NumberColumn(c, format="localized")
                           for c in nb.columns if c not in ("Node", "Loại")},
        )
        fig_node = viz_charts.create_node_container_chart(node_balance)
        if fig_node:
            st.plotly_chart(fig_node, width="stretch")

    st.divider()
    a1, a2 = st.columns(2)
    with a1:
        st.markdown("#### Tỷ trọng phương thức (TEU-km — hàng đầy)")
        teu_km_dist = metrics.get("Mode_Distribution_TEU_km") or metrics.get("Mode_Distribution", {})
        fig_pie = viz_charts.create_modal_split_pie_chart(teu_km_dist, unit_label="TEU-km")
        if fig_pie:
            st.plotly_chart(fig_pie, width="stretch")
        st.caption(
            f"Tính theo sản lượng luân chuyển hàng đầy (TEU-km), loại bỏ hoàn toàn tính lặp đa chặng và không trộn container rỗng. "
            f"Tổng hàng thực O-D: {metrics.get('Total_Flow', 0):,.0f} TEU."
        )
    with a2:
        fig_mode = viz_charts.create_container_by_mode_chart(results_df)
        if fig_mode:
            st.plotly_chart(fig_mode, width="stretch")

    a3, a4 = st.columns([2, 1])
    with a3:
        fig_dir = viz_charts.create_flow_direction_container_chart(metrics, empty_metrics)
        if fig_dir:
            st.plotly_chart(fig_dir, width="stretch")
    with a4:
        fleet = response.get("container_summary") or viz_cont.compute_container_fleet(metrics.get("Total_Flow", 0))
        st.markdown(
            f"""<div style="border:2px solid {viz_cont.CONTAINER_COLOR};border-radius:10px;padding:12px;background:#fff5f5;text-align:center;">
            {viz_cont.get_container_svg(width=240)}
            <div style="font-weight:700;color:{viz_cont.CONTAINER_DARK};margin-top:4px;">Container 40' (2 TEU)</div>
            <div style="font-size:13px;color:#475569;">{fleet.get('container_count', 0):,.0f} cont · {fleet.get('volume_m3', 0):,.0f} m³ · tải tối đa {fleet.get('max_payload_tons', 0):,.0f} tấn</div>
            </div>""",
            unsafe_allow_html=True,
        )
        with st.expander("Thông số container 40'"):
            st.dataframe(viz_cont.get_container_specs_dataframe(), width="stretch", hide_index=True)

# ── TAB: SO SÁNH KỊCH BẢN (THỦ CÔNG) ─────────────────────────────────────────
with tab_compare:
    st.markdown("#### Tự thiết lập và so sánh kịch bản")
    st.caption(
        "Thêm từng kịch bản thủ công (hoặc lấy từ thiết lập Bước 2), chỉnh sửa trực tiếp trong bảng rồi bấm chạy. "
        "Tỷ trọng đường bộ được tính theo TEU-km hàng đầy (không tính lặp đa chặng)."
    )

    st.session_state.setdefault("custom_scenarios", [])

    with st.expander("➕ Thêm kịch bản mới vào danh sách", expanded=True):
        with st.form("add_scenario_form", clear_on_submit=False):
            sc1, sc2, sc3 = st.columns([2.0, 1.0, 1.0])
            default_sc_name = f"Scenario {len(st.session_state['custom_scenarios'])}"
            sc_name = sc1.text_input("Tên kịch bản", value=default_sc_name)
            sc_k_road_pct = sc2.number_input("K-road (%)", min_value=0, max_value=100, value=100, step=5)
            sc_strategy = sc3.selectbox("Phương pháp", ["MIP", "LP"], index=0)

            sc5, sc6, sc7, sc8 = st.columns(4)
            sc_hub = sc5.checkbox("Công suất Hub", value=True)
            sc_co2 = sc6.checkbox("Tính CO₂", value=True)
            sc_empty = sc7.checkbox("Container rỗng (Street-turn)", value=False)
            sc_eac = sc8.checkbox("Quy đổi EAC (r, T)", value=False)

            b_add, b_copy = st.columns([1, 1])
            submitted_add = b_add.form_submit_button("➕ Thêm kịch bản", type="primary", use_container_width=True)
            submitted_copy = b_copy.form_submit_button("📋 Thêm từ thiết lập Bước 2", use_container_width=True)

            if submitted_add:
                st.session_state["custom_scenarios"].append(
                    scenario_manager.make_scenario_config(
                        name=sc_name,
                        k_road=sc_k_road_pct / 100.0,
                        solver_strategy=sc_strategy,
                        use_hub_capacity=sc_hub,
                        use_co2=sc_co2,
                        use_empty_reposition=sc_empty,
                        empty_cost_ratio=params["empty_cost_ratio"],
                        annualize_fixed_cost=sc_eac,
                    )
                )
                st.rerun()
            elif submitted_copy:
                st.session_state["custom_scenarios"].append(
                    scenario_manager.make_scenario_config(
                        name=sc_name,
                        k_road=params["k_road"],
                        solver_strategy=params["solve_mode"],
                        use_hub_capacity=params["use_hub_capacity"],
                        use_co2=params["use_co2"],
                        use_empty_reposition=params["use_empty_reposition"],
                        empty_cost_ratio=params["empty_cost_ratio"],
                        annualize_fixed_cost=params["annualize_fixed_cost"],
                    )
                )
                st.rerun()

    custom_list = st.session_state.get("custom_scenarios", [])
    if custom_list:
        cfg_df = pd.DataFrame(custom_list)
        cfg_df["k_road_pct"] = (cfg_df["k_road"].astype(float) * 100.0).round(1)
        edit_cols = [
            "name", "k_road_pct", "solver_strategy", "use_hub_capacity",
            "use_co2", "use_empty_reposition", "annualize_fixed_cost",
        ]
        edited_df = st.data_editor(
            cfg_df[edit_cols],
            num_rows="dynamic",
            width="stretch",
            hide_index=True,
            key="scenario_queue_editor",
            column_config={
                "name": st.column_config.TextColumn("Tên kịch bản"),
                "k_road_pct": st.column_config.NumberColumn("K-road (%)", min_value=0.0, max_value=100.0, step=5.0, format="%.0f%%"),
                "solver_strategy": st.column_config.SelectboxColumn("Phương pháp", options=["MIP", "LP"]),
                "use_hub_capacity": st.column_config.CheckboxColumn("Công suất Hub"),
                "use_co2": st.column_config.CheckboxColumn("Tính CO₂"),
                "use_empty_reposition": st.column_config.CheckboxColumn("Street-turn rỗng"),
                "annualize_fixed_cost": st.column_config.CheckboxColumn("Quy đổi EAC"),
            },
        )
        # Sync edits back to session_state
        synced_list = []
        for _, r in edited_df.iterrows():
            if pd.isna(r.get("name")) or str(r.get("name")).strip() == "":
                continue
            synced_list.append(
                scenario_manager.make_scenario_config(
                    name=str(r["name"]),
                    k_road=float(r.get("k_road_pct", 100.0)) / 100.0,
                    solver_strategy=str(r.get("solver_strategy", "MIP")),
                    use_hub_capacity=bool(r.get("use_hub_capacity", True)),
                    use_co2=bool(r.get("use_co2", True)),
                    use_empty_reposition=bool(r.get("use_empty_reposition", False)),
                    empty_cost_ratio=params["empty_cost_ratio"],
                    annualize_fixed_cost=bool(r.get("annualize_fixed_cost", False)),
                )
            )
        st.session_state["custom_scenarios"] = synced_list
        custom_list = synced_list
    else:
        st.info("Danh sách kịch bản đang trống. Hãy thêm ít nhất 1 kịch bản ở khung trên rồi bấm Giải.")

    c_run, c_clear = st.columns([3, 1])
    run_clicked = c_run.button(
        "▶ Chạy so sánh kịch bản",
        type="primary",
        disabled=(len(custom_list) == 0),
        use_container_width=True,
    )
    if c_clear.button("🗑️ Xóa toàn bộ", disabled=(len(custom_list) == 0), use_container_width=True):
        st.session_state["custom_scenarios"] = []
        st.session_state.pop("scenario_comparison_rows", None)
        st.session_state.pop("scenario_comparison_errors", None)
        st.session_state.pop("scenario_comparison_flows", None)
        st.rerun()

    if run_clicked and custom_list:
        rows, flows, errors = [], {}, []
        progress = st.progress(0)
        for i, cfg in enumerate(custom_list, start=1):
            strategy = cfg.get("solver_strategy", "MIP")
            try:
                res = api_client.optimize_network(
                    file_bytes=file_bytes,
                    k_road=cfg["k_road"],
                    solve_mode=strategy,
                    use_hub_capacity=cfg["use_hub_capacity"],
                    use_co2=cfg["use_co2"],
                    use_empty_reposition=cfg.get("use_empty_reposition", False),
                    empty_cost_ratio=cfg.get("empty_cost_ratio", params["empty_cost_ratio"]),
                    annualize_fixed_cost=cfg.get("annualize_fixed_cost", False),
                )
            except Exception as e:
                errors.append(f"{cfg['name']}: {e}")
                res = {"status": "error", "message": str(e), "objective_value": 0, "metrics": {}, "results_flow": []}
            rows.append(
                scenario_manager.summarize_scenario_result(
                    cfg["name"],
                    res,
                    k_road=cfg["k_road"],
                    solver_strategy=strategy,
                    annualize_fixed_cost=cfg.get("annualize_fixed_cost", False),
                    use_empty_reposition=cfg.get("use_empty_reposition", False),
                )
            )
            flows[cfg["name"]] = res.get("results_flow", [])
            progress.progress(i / len(custom_list))
        rows = scenario_manager.compute_pareto_and_mac(rows)
        st.session_state["scenario_comparison_rows"] = rows
        st.session_state["scenario_comparison_errors"] = errors
        st.session_state["scenario_comparison_flows"] = flows

    rows = st.session_state.get("scenario_comparison_rows", [])
    for err in st.session_state.get("scenario_comparison_errors", []):
        st.warning(err)

    if rows:
        sdf = pd.DataFrame(rows)
        sdf["co2_total"] = sdf["co2_total"].fillna(0)
        sdf["k_road_pct"] = sdf["k_road_limit"].astype(float) * 100
        display_cols = [
            "scenario", "status", "k_road_pct", "road_share_teu_km_pct",
            "transport_cost", "fixed_cost", "objective_value",
            "co2_total", "incremental_mac", "active_routes",
        ]
        show = sdf[[c for c in display_cols if c in sdf.columns]]
        money_col_fmt = "dollar" if currency == "USD" else "localized"
        st.dataframe(
            show, width="stretch", hide_index=True,
            column_config={
                "scenario": "Kịch bản",
                "status": "Trạng thái",
                "k_road_pct": st.column_config.NumberColumn("K-road", format="%.0f%%"),
                "road_share_teu_km_pct": st.column_config.NumberColumn("Road % (TEU-km)", format="%.1f%%"),
                "transport_cost": st.column_config.NumberColumn(f"Vận chuyển ({currency})", format=money_col_fmt),
                "fixed_cost": st.column_config.NumberColumn(f"Đầu tư ({currency})", format=money_col_fmt),
                "objective_value": st.column_config.NumberColumn(f"Tổng chi phí ({currency})", format=money_col_fmt),
                "co2_total": st.column_config.NumberColumn("CO₂ (tấn)", format="%.2f"),
                "incremental_mac": st.column_config.NumberColumn(f"MAC ({currency}/tấn)", format="%.1f"),
                "active_routes": "Số tuyến",
            },
        )
        feasible = sdf[sdf["status"] == "optimal"].copy()
        if not feasible.empty:
            g1, g2 = st.columns(2)
            with g1:
                st.plotly_chart(viz_charts.create_scenario_cost_chart(feasible, currency=currency), width="stretch")
            has_co2 = feasible["co2_total"].sum() > 0
            with g2:
                fig_stack = viz_charts.create_scenario_modal_split_stacked_bar(feasible)
                if fig_stack:
                    st.plotly_chart(fig_stack, width="stretch")
                else:
                    st.plotly_chart(viz_charts.create_scenario_road_chart(feasible), width="stretch")

            if has_co2:
                st.markdown("#### 🌿 Phân tích đánh đổi Pareto & Độ nhạy giá Carbon thực tế")
                p1, p2 = st.columns(2)
                with p1:
                    fig_pareto = viz_charts.create_pareto_tradeoff_chart(feasible, currency=currency)
                    if fig_pareto:
                        st.plotly_chart(fig_pareto, width="stretch")
                with p2:
                    fig_carbon_sens = viz_charts.create_carbon_sensitivity_social_cost_chart(
                        feasible, carbon_prices=(0, 50, 100, 190), currency=currency
                    )
                    if fig_carbon_sens:
                        st.plotly_chart(fig_carbon_sens, width="stretch")

            e1, e2 = st.columns(2)
            with e1:
                try:
                    from utils.export import generate_scenario_excel
                    st.download_button(
                        "📊 Tải báo cáo Excel (.xlsx)",
                        generate_scenario_excel(sdf, st.session_state.get("scenario_comparison_flows", {}), currency=currency),
                        "Logistics_Scenario_Comparison_Report.xlsx",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        width="stretch",
                    )
                except Exception as ex:
                    st.error(f"Lỗi tạo file Excel: {ex}")
            with e2:
                st.download_button(
                    "📄 Tải tóm tắt (.csv)", sdf.to_csv(index=False).encode("utf-8-sig"),
                    "Logistics_Scenario_Comparison_Summary.csv", "text/csv", width="stretch",
                )
