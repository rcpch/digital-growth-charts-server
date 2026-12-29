from typing import Any

from fastapi import HTTPException, Request
from rcpchgrowth import __version__ as CALCULATION_ENGINE_VERSION
from rcpchgrowth._build_info import COMMIT as CALCULATION_ENGINE_COMMIT
from schemas import ChartCoordinateRequest


# Description: This file contains utility functions for the routers.
# It remaps the generic HTTP errors to match the FastAPI error format.
def format_error(
    loc: list[str | int], msg: str, error_type: str, input: Any = None
) -> dict[str, Any]:
    return {
        "loc": loc,
        "msg": msg,
        "type": error_type,
        "input": input
    }


def calculation_engine_provenance(growth_reference: str) -> dict[str, Any]:
    """Match the engine's Measurement provenance for charts and utilities."""
    return {
        "growth_reference": growth_reference,
        "calculation_engine": {
            "name": "rcpch/rcpchgrowth-python",
            "version": CALCULATION_ENGINE_VERSION,
            "commit": CALCULATION_ENGINE_COMMIT,
        },
    }


def get_named_chart(request: Request, reference: str, params: ChartCoordinateRequest):
    key = (params.centile_format, reference, params.sex, params.measurement_method)
    chart = request.app.state.chart_data.get(key)
    if chart is None:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported chart-coordinate combination: {params.centile_format}-{reference}-{params.sex}-{params.measurement_method}.",
        )
    return chart
