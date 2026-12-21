"""Container quy đổi chung: 1 loại container 40'DC (= 2 TEU), màu đỏ."""
import base64
import pandas as pd

CONTAINER_COLOR = "#E53935"
CONTAINER_DARK = "#B71C1C"
CONTAINER_LIGHT = "#EF5350"
TEU_PER_CONTAINER = 2.0

CONTAINER_SPEC = {
    "name": "Container 40' Standard Dry (40'DC)",
    "short_name": "Cont 40'",
    "hex": CONTAINER_COLOR,
    "rgb": "229, 57, 53",
    "teu": 2,
    "external_size": "12,192 × 2,438 × 2,591 mm",
    "internal_size": "12,032 × 2,352 × 2,393 mm",
    "door_size": "2,340 × 2,280 mm",
    "internal_volume_m3": 67.7,
    "tare_weight_kg": 3700,
    "max_gross_weight_kg": 30480,
    "max_payload_kg": 26780,
}


def teu_to_containers(teu) -> float:
    try:
        return float(teu or 0.0) / TEU_PER_CONTAINER
    except (TypeError, ValueError):
        return 0.0


def get_container_svg(width: int = 260) -> str:
    """SVG minh hoạ container 40' màu đỏ."""
    start_x, body_w, door_w = 15, 210, 24
    end_x = start_x + body_w
    ribs = "\n".join(
        f'<rect x="{x}" y="28" width="4" height="58" fill="{CONTAINER_DARK}" opacity="0.45" rx="1"/>'
        for x in range(start_x + 8, end_x - door_w - 4, 9)
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 110" style="width:100%;max-width:{width}px;height:auto;display:block;margin:0 auto;">
  <ellipse cx="120" cy="96" rx="113" ry="5" fill="#0f172a" opacity="0.14"/>
  <polygon points="{start_x+8},14 {end_x+8},14 {end_x},22 {start_x},22" fill="{CONTAINER_LIGHT}" stroke="{CONTAINER_DARK}" stroke-width="1.2"/>
  <rect x="{end_x - door_w}" y="22" width="{door_w}" height="70" fill="{CONTAINER_COLOR}" stroke="{CONTAINER_DARK}" stroke-width="1.5"/>
  <line x1="{end_x - door_w // 2}" y1="22" x2="{end_x - door_w // 2}" y2="92" stroke="{CONTAINER_DARK}" stroke-width="1.5"/>
  <rect x="{start_x}" y="22" width="{body_w - door_w}" height="70" fill="{CONTAINER_COLOR}" stroke="{CONTAINER_DARK}" stroke-width="1.5" rx="2"/>
  {ribs}
  <rect x="{start_x}" y="22" width="{body_w}" height="5" fill="{CONTAINER_DARK}" opacity="0.55"/>
  <rect x="{start_x}" y="87" width="{body_w}" height="5" fill="{CONTAINER_DARK}" opacity="0.65"/>
  <rect x="{start_x + 10}" y="35" width="84" height="22" rx="4" fill="#ffffff" opacity="0.92"/>
  <text x="{start_x + 52}" y="50" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="11.5" font-weight="700" fill="{CONTAINER_DARK}">40' · 2 TEU</text>
</svg>"""


def get_container_svg_data_uri() -> str:
    b64 = base64.b64encode(get_container_svg().encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def compute_container_fleet(total_teu: float) -> dict:
    teu = max(0.0, float(total_teu or 0.0))
    count = round(teu / TEU_PER_CONTAINER, 1)
    return {
        "total_teu": round(teu, 2),
        "teu_per_container": TEU_PER_CONTAINER,
        "container_count": count,
        "tare_tons": round(count * CONTAINER_SPEC["tare_weight_kg"] / 1000.0, 2),
        "max_payload_tons": round(count * CONTAINER_SPEC["max_payload_kg"] / 1000.0, 2),
        "volume_m3": round(count * CONTAINER_SPEC["internal_volume_m3"], 1),
    }


def get_container_specs_dataframe() -> pd.DataFrame:
    s = CONTAINER_SPEC
    rows = [
        ("Màu hiển thị", f"Đỏ ({s['hex']})"),
        ("Quy đổi", "1 cont = 2 TEU"),
        ("Kích thước phủ bì (D×R×C)", s["external_size"]),
        ("Kích thước lọt lòng (D×R×C)", s["internal_size"]),
        ("Cửa container (R×C)", s["door_size"]),
        ("Thể tích chứa hàng", f"~{s['internal_volume_m3']} m³"),
        ("Trọng lượng vỏ (Tare)", f"~{s['tare_weight_kg']:,} kg"),
        ("Tổng trọng tải tối đa", f"{s['max_gross_weight_kg']:,} kg"),
        ("Tải trọng hàng tối đa", f"~{s['max_payload_kg']:,} kg"),
    ]
    return pd.DataFrame(rows, columns=["Thông số", "Container 40'"])
