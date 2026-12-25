from pydantic import BaseModel
from typing import List, Dict, Any, Optional


class OptimizeResponse(BaseModel):
    status: str
    solver_status: Optional[str] = None
    mip_gap: Optional[float] = None
    message: Optional[str] = None
    objective_value: float
    co2_total: Optional[float] = None
    cost_breakdown: Optional[Dict[str, Any]] = None
    annualization_info: Optional[Dict[str, Any]] = None
    empty_metrics: Optional[Dict[str, Any]] = None
    container_summary: Optional[Dict[str, Any]] = None
    warnings: Optional[List[str]] = None
    metrics: Dict[str, Any]
    results_flow: List[Dict[str, Any]]
    node_balance: Optional[List[Dict[str, Any]]] = None
    network_data: Dict[str, Any]


class JobResponse(BaseModel):
    task_id: str
    status: str
    message: str


class JobStatusResponse(BaseModel):
    task_id: str
    status: str
    result: Optional[OptimizeResponse] = None
    error: Optional[str] = None
