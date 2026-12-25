import plotly.express as px

COLOR_MAP = {
    "Road": "#868e96",
    "Rail": "#2b8a3e",
    "Waterway": "#e64980",
    "Barge": "#e64980",
    "Water": "#e64980",
    "Sea": "#7950f2",
}

def create_modal_split_pie_chart(mode_dist, unit_label="TEU-km"):
    """
    Creates a donut chart for modal split (defaults to non-overlapping TEU-km).
    """
    if not mode_dist:
        return None
    
    fig = px.pie(
        names=list(mode_dist.keys()),
        values=list(mode_dist.values()),
        hole=0.55,
        color=list(mode_dist.keys()),
        color_discrete_map=COLOR_MAP
    )
    fig.update_traces(
        textinfo="label+percent",
        hovertemplate=f"%{{label}}<br>%{{value:,.0f}} {unit_label} (%{{percent}})<extra></extra>",
    )
    fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), showlegend=True)
    return fig

def create_flow_volume_bar_chart(mode_dist):
    """
    Creates a bar chart for flow volume by mode.
    """
    if not mode_dist:
        return None
        
    fig = px.bar(
        x=list(mode_dist.keys()),
        y=list(mode_dist.values()),
        text=list(mode_dist.values()),
        labels={'x': 'Transport Mode', 'y': 'Flow (TEU)'},
        color=list(mode_dist.keys()),
        color_discrete_map=COLOR_MAP
    )
    fig.update_traces(
        texttemplate='%{text:,.0f}', 
        textposition='outside'
    )
    fig.update_layout(
        plot_bgcolor="rgba(0,0,0,0)", 
        paper_bgcolor="rgba(0,0,0,0)", 
        showlegend=False,
        margin=dict(t=50)
    )
    return fig

def create_scenario_cost_chart(feasible_df, currency="VND"):
    """
    Creates a bar chart comparing scenario objective costs with labels.
    """
    fig = px.bar(
        feasible_df,
        x="scenario",
        y="objective_value",
        color="scenario",
        text="objective_value",
        labels={"objective_value": f"Objective Cost ({currency})", "scenario": "Scenario"},
    )
    text_template = '%{text:,.2f}' if currency == "USD" else '%{text:,.0f}'
    fig.update_traces(
        texttemplate=text_template, 
        textposition='outside'
    )
    fig.update_layout(
        showlegend=False, 
        xaxis_tickangle=-25,
        uniformtext_minsize=8, 
        uniformtext_mode='hide',
        margin=dict(t=50) # Extra space for labels
    )
    return fig

def create_scenario_co2_chart(feasible_df, currency="VND"):
    """
    Creates a scatter plot with a line connecting scenarios for CO2 vs Cost, with labels.
    """
    if feasible_df.empty:
        return None
        
    df_sorted = feasible_df.sort_values("objective_value")
    
    # Create combined text label: Scenario + CO2 value
    df_sorted["display_text"] = df_sorted.apply(
        lambda r: f"{r['scenario']}<br>{r['co2_total']:,.2f}", axis=1
    )
    
    fig = px.line(
        df_sorted,
        x="objective_value",
        y="co2_total",
        text="display_text",
        markers=True,
        labels={"objective_value": f"Objective Cost ({currency})", "co2_total": "CO₂ (tons)"},
    )
    fig.update_traces(
        textposition="top center",
        line=dict(width=3, color='#3b82f6'),
        marker=dict(size=10)
    )
    fig.update_layout(
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(showgrid=True, gridcolor='#e2e8f0'),
        yaxis=dict(showgrid=True, gridcolor='#e2e8f0'),
        margin=dict(t=50)
    )
    return fig

def create_scenario_road_chart(feasible_df):
    """
    Creates a bar chart for road share % comparison with labels.
    """
    fig = px.bar(
        feasible_df,
        x="scenario",
        y="road_share_pct",
        color="scenario",
        text="road_share_pct",
        labels={"road_share_pct": "Road Share %", "scenario": "Scenario"},
    )
    fig.update_traces(
        texttemplate='%{text:,.1f}%', 
        textposition='outside'
    )
    fig.update_layout(
        showlegend=False, 
        xaxis_tickangle=-25,
        margin=dict(t=50)
    )
    return fig

def create_pareto_tradeoff_chart(pareto_df, currency="USD"):
    """
    Objective Cost vs CO2 Pareto trade-off frontier with Marginal Abatement Cost (MAC)
    and Pareto Knee Point (Eco-Sweet Spot).
    """
    if pareto_df is None or pareto_df.empty or "co2_total" not in pareto_df.columns:
        return None

    import pandas as pd
    import plotly.graph_objects as go

    df = pareto_df.sort_values("objective_value").copy()
    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=df["objective_value"],
        y=df["co2_total"],
        mode="lines+markers+text",
        name="Đường biên kịch bản",
        line=dict(color="#3b82f6", width=3),
        marker=dict(size=10, color="#3b82f6"),
        text=[
            f"{r['scenario']}<br>MAC: {r['incremental_mac']:,.1f} {currency}/t"
            if pd.notna(r.get("incremental_mac"))
            else str(r["scenario"])
            for _, r in df.iterrows()
        ],
        textposition="top center",
        hovertemplate=f"%{{text}}<br>Chi phí: %{{x:,.0f}} {currency}<br>CO₂: %{{y:,.2f}} tấn<extra></extra>",
    ))

    if "is_pareto_knee" in df.columns and df["is_pareto_knee"].any():
        knee = df[df["is_pareto_knee"]].iloc[0]
        fig.add_trace(go.Scatter(
            x=[knee["objective_value"]],
            y=[knee["co2_total"]],
            mode="markers",
            name="Eco-Sweet Spot (Pareto Knee)",
            marker=dict(size=18, color="#10b981", symbol="star", line=dict(color="#065f46", width=2)),
            hovertemplate=f"Eco-Sweet Spot: {knee['scenario']}<br>Chi phí: %{{x:,.0f}} {currency}<br>CO₂: %{{y:,.2f}} tấn<extra></extra>",
        ))

    fig.update_layout(
        title=dict(text="Đường biên Pareto: Chi phí – CO₂", x=0.5, xanchor="center"),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(title=f"Tổng chi phí ({currency})", showgrid=True, gridcolor="#e2e8f0"),
        yaxis=dict(title="Phát thải CO₂ (tấn/năm)", showgrid=True, gridcolor="#e2e8f0"),
        legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=55, b=80, l=50, r=20),
    )
    return fig


def create_carbon_sensitivity_social_cost_chart(feasible_df, carbon_prices=(0, 50, 100, 190), currency="USD"):
    """
    Total Social Cost = Operating Cost + P_CO2 * CO2 evaluated at realistic exogenous
    carbon prices (e.g., 0, 50, 100, 190 USD/ton) instead of circular back-solved prices.
    """
    if feasible_df is None or feasible_df.empty or "co2_total" not in feasible_df.columns:
        return None

    import plotly.graph_objects as go

    df = feasible_df.copy()
    df["co2_total"] = df["co2_total"].fillna(0)
    fig = go.Figure()
    palette = ["#64748b", "#3b82f6", "#10b981", "#f59e0b", "#ef4444"]

    for idx, p in enumerate(carbon_prices):
        social_vals = df["objective_value"] + df["co2_total"] * float(p)
        fig.add_trace(go.Bar(
            x=df["scenario"],
            y=social_vals,
            name=f"P_CO₂ = {p:,.0f} {currency}/tấn",
            marker_color=palette[idx % len(palette)],
            text=[f"{v/1e6:,.1f}M" for v in social_vals],
            textposition="outside",
        ))

    fig.update_layout(
        title=dict(text="Tổng chi phí xã hội theo Giá Carbon", x=0.5, xanchor="center"),
        barmode="group",
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(showgrid=True, gridcolor="#e2e8f0"),
        yaxis=dict(title=f"Tổng chi phí xã hội ({currency})", showgrid=True, gridcolor="#e2e8f0"),
        legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=55, b=80, l=50, r=20),
    )
    return fig


def create_scenario_modal_split_stacked_bar(feasible_df):
    """100% stacked bar chart comparing TEU-km modal share across scenarios."""
    if feasible_df is None or feasible_df.empty:
        return None
    required = {"road_share_teu_km_pct", "water_share_teu_km_pct", "rail_share_teu_km_pct"}
    if not required.issubset(feasible_df.columns):
        return None

    import plotly.graph_objects as go

    fig = go.Figure()
    modes = [
        ("road_share_teu_km_pct", "Road", COLOR_MAP["Road"]),
        ("water_share_teu_km_pct", "Barge / Thủy", COLOR_MAP["Barge"]),
        ("rail_share_teu_km_pct", "Rail", COLOR_MAP["Rail"]),
    ]
    for col, label, color in modes:
        vals = feasible_df[col].fillna(0)
        fig.add_trace(go.Bar(
            x=feasible_df["scenario"],
            y=vals,
            name=label,
            marker_color=color,
            text=[f"{v:.1f}%" if v >= 3 else "" for v in vals],
            textposition="inside",
        ))

    fig.update_layout(
        title=dict(text="Cơ cấu tỷ trọng phương thức theo sản lượng luân chuyển (TEU-km)", x=0.5, xanchor="center"),
        barmode="stack",
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        yaxis=dict(title="Tỷ trọng (%)", range=[0, 105], showgrid=True, gridcolor="#e2e8f0"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(t=70, b=40, l=40, r=20),
    )
    return fig


def create_scenario_social_cost_chart(feasible_df, currency="USD", carbon_price=100.0):
    """
    Backward-compatible wrapper computing Total Social Cost at an explicit exogenous carbon price.
    """
    return create_carbon_sensitivity_social_cost_chart(
        feasible_df, carbon_prices=(0.0, float(carbon_price)), currency=currency
    )



# ── Container 40' (1 loại chung, màu đỏ) ─────────────────────────────────────
def _red_bar_figure(x, y, title, y_title="Số container 40' (cont)", tickangle=0):
    import plotly.graph_objects as go
    import components.containers as cont

    fig = go.Figure(go.Bar(
        x=x, y=y,
        marker_color=cont.CONTAINER_COLOR,
        text=[f"{v:,.0f}" for v in y],
        textposition="outside",
        hovertemplate="%{x}<br>%{y:,.0f} cont 40'<extra></extra>",
    ))
    fig.update_layout(
        title=dict(text=title, x=0.5, xanchor="center", y=0.95),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(tickangle=tickangle),
        yaxis=dict(title=y_title, showgrid=True, gridcolor="#e2e8f0"),
        showlegend=False,
        margin=dict(t=55, b=40, l=40, r=20),
    )
    return fig


def create_container_by_mode_chart(results_df):
    """Số container 40' theo phương thức vận tải."""
    if results_df is None or results_df.empty:
        return None
    import components.containers as cont

    df = results_df[results_df["Flow"] > 0]
    if df.empty:
        return None
    by_mode = df.groupby("Mode")["Flow"].sum()
    counts = [cont.teu_to_containers(v) for v in by_mode.values]
    return _red_bar_figure(list(by_mode.index), counts, "Container 40' theo phương thức")


def create_node_container_chart(node_balance: list):
    """Số container 40' đi vào từng node."""
    if not node_balance:
        return None
    import pandas as pd

    df = pd.DataFrame(node_balance)
    if df.empty or "inflow_cont" not in df.columns:
        return None
    df = df[df["inflow_cont"] > 0].sort_values("inflow_cont", ascending=False)
    if df.empty:
        return None
    return _red_bar_figure(
        list(df["node_name"]), list(df["inflow_cont"]),
        "Container 40' đi vào từng node", tickangle=-20,
    )


def create_flow_direction_container_chart(metrics: dict, empty_metrics: dict):
    """Container 40' theo chiều luồng: đi / về / rỗng."""
    import components.containers as cont

    dom_teu = float((metrics or {}).get("Domestic_Flow") or 0)
    exp_teu = float((metrics or {}).get("Export_Flow") or 0)
    mt_teu = float((empty_metrics or {}).get("empty_flow_total") or (metrics or {}).get("Empty_Flow") or 0)
    if dom_teu + exp_teu + mt_teu <= 0:
        return None
    cats = ["Chiều đi (nhập/nội địa)", "Chiều về (xuất khẩu)", "Container rỗng"]
    counts = [cont.teu_to_containers(t) for t in (dom_teu, exp_teu, mt_teu)]
    return _red_bar_figure(cats, counts, "Container 40' theo chiều luồng")
