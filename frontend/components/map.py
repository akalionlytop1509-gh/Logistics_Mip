"""Biểu đồ lộ trình tuyến: Sơ đồ luồng (Sankey) và Bản đồ địa lý.

Nguyên tắc hiển thị (giữ thống nhất ở cả 2 dạng):
- Màu = phương thức vận tải (Road/Rail/Barge/Sea).
- Độ dày = lưu lượng (TEU).
- Mỗi lần chỉ xem 1 chiều luồng (đi / về / rỗng) để tránh đan chéo.
"""
import math
from collections import defaultdict

import plotly.graph_objects as go

import components.network as net
import components.containers as cont

MODE_COLOR = {
    "road": "#868e96",
    "rail": "#2b8a3e",
    "waterway": "#e64980",
    "barge": "#e64980",
    "water": "#e64980",
    "sea": "#7950f2",
}

# key -> (nhãn hiển thị, cột dữ liệu)
FLOW_TYPES = {
    "domestic": ("Chiều đi (nhập / nội địa)", "Domestic_Flow"),
    "export": ("Chiều về (xuất khẩu)", "Export_Flow"),
    "empty": ("Container rỗng (street-turn)", "Empty_Flow"),
    "all": ("Tất cả luồng", "Flow"),
}

NODE_STYLE = {
    "port": {"color": "#f59f00", "label": "Cảng"},
    "source": {"color": "#e03131", "label": "Nguồn hàng (KCN)"},
    "sink": {"color": "#1971c2", "label": "Điểm nhận hàng"},
    "transship": {"color": "#495057", "label": "ICD / Trung chuyển"},
}
_FALLBACK_STYLE = {"color": "#868e96", "label": "Node"}


def mode_color(mode: str) -> str:
    return MODE_COLOR.get(str(mode).lower(), "#868e96")


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def prepare_routes(results_df, all_arcs_df, supply_map, demand_map, port_nodes, nodes_info):
    """Gộp node IMPORT/EXPORT và trả về (routes_df, info, supply, demand, ports)."""
    results_m, _, supply_m, demand_m, port_m, info_m = net.prepare_network_data(
        results_df, all_arcs_df, supply_map, demand_map, port_nodes, nodes_info
    )
    return results_m, info_m, supply_m, demand_m, port_m


def filter_segments(routes_df, flow_type="domestic", modes=None, focus_node=None):
    """Trả về list các đoạn tuyến cần vẽ theo bộ lọc."""
    if routes_df is None or routes_df.empty:
        return []
    col = FLOW_TYPES.get(flow_type, FLOW_TYPES["all"])[1]
    if col not in routes_df.columns:
        col = "Flow"
    segs = []
    for _, r in routes_df.iterrows():
        u, v, m = str(r["From"]), str(r["To"]), str(r["Mode"])
        val = float(r.get(col) or 0)
        if val <= 1e-3:
            continue
        if modes and m not in modes:
            continue
        if focus_node and focus_node not in (u, v):
            continue
        segs.append({
            "u": u, "v": v, "mode": m, "teu": val,
            "dom": float(r.get("Domestic_Flow") or 0),
            "exp": float(r.get("Export_Flow") or 0),
            "mt": float(r.get("Empty_Flow") or 0),
        })
    return segs


def _hover_segment(s):
    txt = (
        f"<b>{s['u']} → {s['v']}</b> ({s['mode']})<br>"
        f"{s['teu']:,.0f} TEU ≈ <b>{cont.teu_to_containers(s['teu']):,.0f} cont 40'</b>"
    )
    parts = [(s["dom"], "đi"), (s["exp"], "về"), (s["mt"], "rỗng")]
    if sum(1 for p, _ in parts if p > 1e-3) > 1:
        txt += "<br>Gồm: " + " | ".join(f"{lbl} {p:,.0f}" for p, lbl in parts if p > 1e-3)
    return txt


def _node_type(node, info, supply, demand, ports):
    return net.resolve_node_type(node, info, supply, demand, ports)


# ─────────────────────────────────────────────────────────────────────────────
# 1) SƠ ĐỒ LUỒNG (SANKEY) — không bao giờ đan chéo
# ─────────────────────────────────────────────────────────────────────────────
def build_sankey_figure(segments, info, supply, demand, ports, title=""):
    if not segments:
        return None

    nodes = []
    idx = {}
    for s in segments:
        for n in (s["u"], s["v"]):
            if n not in idx:
                idx[n] = len(nodes)
                nodes.append(n)

    node_in = defaultdict(float)
    node_out = defaultdict(float)
    for s in segments:
        node_out[s["u"]] += s["teu"]
        node_in[s["v"]] += s["teu"]

    node_colors, node_hover = [], []
    for n in nodes:
        style = NODE_STYLE.get(_node_type(n, info, supply, demand, ports), _FALLBACK_STYLE)
        node_colors.append(style["color"])
        node_hover.append(
            f"<b>{n}</b> — {style['label']}<br>"
            f"Vào: {node_in[n]:,.0f} TEU ({cont.teu_to_containers(node_in[n]):,.0f} cont)<br>"
            f"Ra: {node_out[n]:,.0f} TEU ({cont.teu_to_containers(node_out[n]):,.0f} cont)"
        )

    fig = go.Figure(go.Sankey(
        arrangement="snap",
        valueformat=",.0f",
        valuesuffix=" TEU",
        node=dict(
            label=nodes,
            color=node_colors,
            pad=22,
            thickness=18,
            line=dict(color="#1e293b", width=0.6),
            customdata=node_hover,
            hovertemplate="%{customdata}<extra></extra>",
        ),
        link=dict(
            source=[idx[s["u"]] for s in segments],
            target=[idx[s["v"]] for s in segments],
            value=[s["teu"] for s in segments],
            color=[_rgba(mode_color(s["mode"]), 0.55) for s in segments],
            customdata=[_hover_segment(s) for s in segments],
            hovertemplate="%{customdata}<extra></extra>",
        ),
    ))
    fig.update_layout(
        title=dict(text=title, x=0.5, font=dict(size=15)),
        height=max(480, 46 * len(nodes)),
        font=dict(size=13, family="Inter, sans-serif", color="#0f172a"),
        margin=dict(l=10, r=10, t=50, b=10),
        paper_bgcolor="white",
    )
    return fig


# ─────────────────────────────────────────────────────────────────────────────
# 2) BẢN ĐỒ ĐỊA LÝ — vị trí thật theo Latitude/Longitude trong sheet Nodes
# ─────────────────────────────────────────────────────────────────────────────
def has_coordinates(info, nodes):
    return bool(nodes) and all(
        info.get(n, {}).get("latitude") is not None and info.get(n, {}).get("longitude") is not None
        for n in nodes
    )


def _curve(p0, p1, offset_frac, n_pts=24):
    """Đường cong Bezier bậc 2 giữa p0, p1 (toạ độ đã chiếu phẳng)."""
    (x0, y0), (x1, y1) = p0, p1
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy) or 1e-9
    nx_, ny_ = -dy / length, dx / length
    cx = (x0 + x1) / 2 + nx_ * offset_frac * length
    cy = (y0 + y1) / 2 + ny_ * offset_frac * length
    pts = []
    for i in range(n_pts + 1):
        t = i / n_pts
        a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t ** 2
        pts.append((a * x0 + b * cx + c * x1, a * y0 + b * cy + c * y1))
    return pts, (cx, cy), length


def _arrow_head(pts, length, at=0.62):
    """2 nét mũi tên tại vị trí `at` của đường cong."""
    i = max(1, min(len(pts) - 1, int(at * (len(pts) - 1))))
    (xa, ya), (xb, yb) = pts[i - 1], pts[i]
    ang = math.atan2(yb - ya, xb - xa)
    size = min(0.06 * length, 0.035)
    left = (xb - size * math.cos(ang - 0.45), yb - size * math.sin(ang - 0.45))
    right = (xb - size * math.cos(ang + 0.45), yb - size * math.sin(ang + 0.45))
    return [left, (xb, yb), right]


def build_geo_figure(segments, info, supply, demand, ports, all_nodes=None, show_labels=True, title=""):
    nodes = set(all_nodes or [])
    for s in segments:
        nodes.update([s["u"], s["v"]])
    if not has_coordinates(info, nodes):
        return None

    lat0 = sum(info[n]["latitude"] for n in nodes) / len(nodes)
    kx = math.cos(math.radians(lat0))

    def proj(n):
        return (info[n]["longitude"] * kx, info[n]["latitude"])

    def unproj(p):
        return (p[0] / kx, p[1])  # (lon, lat)

    # Gom nhóm theo cặp node để tách đường song song
    pair_groups = defaultdict(list)
    for i, s in enumerate(segments):
        pair_groups[tuple(sorted([s["u"], s["v"]]))].append(i)

    max_teu = max((s["teu"] for s in segments), default=1.0) or 1.0
    traces, mid_lon, mid_lat, mid_txt, mid_hover, mid_color = [], [], [], [], [], []
    modes_in_legend = set()

    for pair, ids in pair_groups.items():
        a, b = pair
        same_dir_count = defaultdict(int)
        for i in ids:
            s = segments[i]
            forward = (s["u"], s["v"]) == (a, b)
            k = same_dir_count[forward]
            same_dir_count[forward] += 1
            # Chiều a→b cong một phía, chiều b→a cong phía còn lại
            offset = (0.14 + 0.10 * k) * (1 if forward else -1)
            p0, p1 = proj(a), proj(b)
            pts, ctrl, length = _curve(p0, p1, offset)
            if not forward:
                pts = pts[::-1]
            head = _arrow_head(pts, length)

            coords = [unproj(p) for p in pts] + [(None, None)] + [unproj(p) for p in head]
            color = mode_color(s["mode"])
            width = 1.8 + 7.0 * math.sqrt(s["teu"] / max_teu)
            traces.append(go.Scattermap(
                lon=[c[0] for c in coords], lat=[c[1] for c in coords],
                mode="lines",
                line=dict(color=color, width=width),
                hoverinfo="skip",
                name=s["mode"], legendgroup=s["mode"],
                showlegend=s["mode"] not in modes_in_legend,
            ))
            modes_in_legend.add(s["mode"])

            mid = unproj(pts[len(pts) // 2])
            mid_lon.append(mid[0])
            mid_lat.append(mid[1])
            mid_txt.append(f"{s['teu'] / 1000:,.0f}k" if s["teu"] >= 1000 else f"{s['teu']:,.0f}")
            mid_hover.append(_hover_segment(s))
            mid_color.append(color)

    traces.append(go.Scattermap(
        lon=mid_lon, lat=mid_lat,
        mode="markers+text" if show_labels else "markers",
        marker=dict(size=9, color=mid_color),
        text=mid_txt, textposition="top center",
        textfont=dict(size=11, color="#0f172a"),
        hovertext=mid_hover, hoverinfo="text",
        showlegend=False,
    ))

    node_in, node_out = defaultdict(float), defaultdict(float)
    for s in segments:
        node_out[s["u"]] += s["teu"]
        node_in[s["v"]] += s["teu"]

    by_type = defaultdict(list)
    for n in sorted(nodes):
        by_type[_node_type(n, info, supply, demand, ports)].append(n)
    for ntype, group in by_type.items():
        style = NODE_STYLE.get(ntype, _FALLBACK_STYLE)
        traces.append(go.Scattermap(
            lon=[info[n]["longitude"] for n in group],
            lat=[info[n]["latitude"] for n in group],
            mode="markers+text",
            marker=dict(size=16, color=style["color"]),
            text=group, textposition="bottom right",
            textfont=dict(size=12, color="#0f172a"),
            hovertext=[
                f"<b>{n}</b> — {style['label']}<br>"
                f"Vào: {node_in[n]:,.0f} TEU ({cont.teu_to_containers(node_in[n]):,.0f} cont 40')<br>"
                f"Ra: {node_out[n]:,.0f} TEU ({cont.teu_to_containers(node_out[n]):,.0f} cont 40')"
                for n in group
            ],
            hoverinfo="text",
            name=style["label"],
        ))

    lons = [info[n]["longitude"] for n in nodes]
    lats = [info[n]["latitude"] for n in nodes]
    span_lon = max(max(lons) - min(lons), 0.02) * 1.35
    span_lat = max(max(lats) - min(lats), 0.02) * 1.35
    zoom = min(math.log2(360 * (1100 / 256) / span_lon), math.log2(170 * (620 / 256) / span_lat))

    fig = go.Figure(traces)
    fig.update_layout(
        title=dict(text=title, x=0.5, font=dict(size=15)),
        map=dict(
            style="carto-positron",
            center=dict(lon=(max(lons) + min(lons)) / 2, lat=(max(lats) + min(lats)) / 2),
            zoom=max(1.0, min(zoom, 14.0)),
        ),
        height=680,
        margin=dict(l=0, r=0, t=45, b=0),
        legend=dict(
            orientation="h", yanchor="bottom", y=0.01, xanchor="left", x=0.01,
            bgcolor="rgba(255,255,255,0.88)", bordercolor="#cbd5e1", borderwidth=1,
        ),
    )
    return fig
