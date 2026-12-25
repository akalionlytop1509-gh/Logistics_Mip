import importlib
import inspect
import os
import sys
from pathlib import Path
import requests
import streamlit as st

_CURRENT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _CURRENT_DIR.parent
_BACKEND_DIR = _PROJECT_ROOT / "backend"

if str(_BACKEND_DIR) in sys.path:
    sys.path.remove(str(_BACKEND_DIR))
sys.path.insert(0, str(_BACKEND_DIR))

if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(1, str(_PROJECT_ROOT))


def _get_config(key, default=None):
    val = os.getenv(key)
    if val is not None:
        return val
    try:
        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return default


API_TIMEOUT_SECONDS = int(_get_config("API_TIMEOUT_SECONDS", "300"))


def _run_optimization_direct(
    file_bytes,
    k_road,
    solve_mode,
    use_hub_capacity,
    use_co2=False,
    use_empty_reposition=False,
    empty_cost_ratio=0.7,
    annualize_fixed_cost=False,
    discount_rate=None,
    project_life_years=None,
    carbon_price_per_ton=None,
):
    if "app" in sys.modules and not hasattr(sys.modules["app"], "__path__"):
        del sys.modules["app"]

    if str(_BACKEND_DIR) in sys.path:
        sys.path.remove(str(_BACKEND_DIR))
    sys.path.insert(0, str(_BACKEND_DIR))

    from app.services import solver_service
    if "annualize_fixed_cost" not in inspect.signature(solver_service.run_optimization).parameters:
        for _mod_name in ("app.core.optimizer", "app.core.postprocess", "app.services.solver_service"):
            _mod = sys.modules.get(_mod_name)
            if _mod is not None:
                try:
                    importlib.reload(_mod)
                except Exception:
                    pass
        from app.services import solver_service
    return solver_service.run_optimization(
        file_bytes=file_bytes,
        k_road=k_road,
        solve_mode=solve_mode,
        use_hub_capacity=use_hub_capacity,
        use_co2=use_co2,
        use_empty_reposition=use_empty_reposition,
        empty_cost_ratio=empty_cost_ratio,
        annualize_fixed_cost=annualize_fixed_cost,
        discount_rate=discount_rate,
        project_life_years=project_life_years,
        carbon_price_per_ton=carbon_price_per_ton,
    )


def optimize_network(
    file_bytes,
    k_road,
    solve_mode,
    use_hub_capacity,
    use_co2=False,
    use_empty_reposition=False,
    empty_cost_ratio=0.7,
    annualize_fixed_cost=False,
    discount_rate=None,
    project_life_years=None,
    carbon_price_per_ton=None,
):
    api_base_url = _get_config("API_BASE_URL", "")

    if not api_base_url or api_base_url.strip().lower() in ("direct", "local", "in-process"):
        return _run_optimization_direct(
            file_bytes=file_bytes,
            k_road=k_road,
            solve_mode=solve_mode,
            use_hub_capacity=use_hub_capacity,
            use_co2=use_co2,
            use_empty_reposition=use_empty_reposition,
            empty_cost_ratio=empty_cost_ratio,
            annualize_fixed_cost=annualize_fixed_cost,
            discount_rate=discount_rate,
            project_life_years=project_life_years,
            carbon_price_per_ton=carbon_price_per_ton,
        )

    url = f"{api_base_url.rstrip('/')}/optimize"
    files = {
        "file": ("data.xlsx", file_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    }
    data = {
        "k_road": k_road,
        "solve_mode": solve_mode,
        "use_hub_capacity": use_hub_capacity,
        "use_co2": use_co2,
        "use_empty_reposition": use_empty_reposition,
        "empty_cost_ratio": empty_cost_ratio,
        "annualize_fixed_cost": annualize_fixed_cost,
    }
    if discount_rate is not None:
        data["discount_rate"] = discount_rate
    if project_life_years is not None:
        data["project_life_years"] = project_life_years
    if carbon_price_per_ton is not None:
        data["carbon_price_per_ton"] = carbon_price_per_ton

    try:
        session = requests.Session()
        session.trust_env = False
        response = session.post(url, files=files, data=data, timeout=API_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.Timeout:
        raise Exception(
            f"Backend request timed out after {API_TIMEOUT_SECONDS} seconds. "
            "Please try a smaller workbook or increase API_TIMEOUT_SECONDS."
        )
    except requests.exceptions.HTTPError as e:
        try:
            error_details = response.text if 'response' in locals() else e.response.text
        except Exception:
            error_details = str(e)
        raise Exception(f"Backend API Error: {e} - Details: {error_details}")
    except requests.exceptions.RequestException as e:
        try:
            return _run_optimization_direct(
                file_bytes=file_bytes,
                k_road=k_road,
                solve_mode=solve_mode,
                use_hub_capacity=use_hub_capacity,
                use_co2=use_co2,
                use_empty_reposition=use_empty_reposition,
                empty_cost_ratio=empty_cost_ratio,
                annualize_fixed_cost=annualize_fixed_cost,
                discount_rate=discount_rate,
                project_life_years=project_life_years,
                carbon_price_per_ton=carbon_price_per_ton,
            )
        except Exception as direct_err:
            raise Exception(f"Could not connect to backend API ({e}) and direct execution failed: {direct_err}")
