"""Check generated values before FastAPI renders the JSON response."""

from math import isfinite

from fastapi import HTTPException

from .utils import format_error


def contains_nonfinite(value):
    # Preserve legitimate None values at ages without a real solution (#285).
    if isinstance(value, dict):
        return any(contains_nonfinite(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_nonfinite(item) for item in value)
    return isinstance(value, float) and not isfinite(value)


def chart_label(reference, request):
    method = request.measurement_method
    return f"{reference} {method.upper() if method in ('bmi', 'ofc') else method}"


def chart_error(reference, request):
    target = "SDS values closer to 0" if request.is_sds else "centiles closer to 50"
    msg = f"Error creating the {chart_label(reference, request)} chart. Try {target}."
    return HTTPException(422, detail=[
        format_error(["body", "centile_format"], msg, "value_error", request.centile_format)
    ])


def chart_response(reference, request, chart):
    response = {"centile_data": chart}
    if not isinstance(request.centile_format, list):
        return response

    invalid = set()
    for segment in chart:
        for sexes in segment.values():
            series = sexes[request.sex][request.measurement_method]
            # Some generators skip an entire line on error. Its index can no
            # longer be inferred, so identify the list rather than the wrong item.
            if len(series) != len(request.centile_format):
                raise chart_error(reference, request)
            invalid.update(i for i, line in enumerate(series) if contains_nonfinite(line))

    label = chart_label(reference, request)
    errors = []
    for i in sorted(invalid):
        number = request.centile_format[i]
        if request.is_sds:
            msg = f"{label} cannot be plotted at SDS {number:g}. Try an SDS closer to 0."
        else:
            msg = f"{label} cannot be plotted at this centile. Try a centile closer to 50."
        errors.append(format_error(["body", "centile_format", i], msg, "value_error", number))
    if errors:
        raise HTTPException(422, detail=errors)
    return response


def fictional_response(reference, request, measurements):
    if not contains_nonfinite(measurements):
        return measurements

    label = chart_label(reference, request)
    if request.drift or request.noise:
        fields = [f"{option}_range" for option in ("drift", "noise") if getattr(request, option)]
        msg = f"Some {label} measurements cannot be plotted. Reduce {' or '.join(fields)} or move start_sds closer to 0."
    else:
        fields = ["start_sds"]
        msg = f"{label} measurements cannot be generated with start_sds set to {request.start_sds:g}. Try a value closer to 0."
    raise HTTPException(422, detail=[
        format_error(["body", field], msg, "value_error", getattr(request, field))
        for field in fields
    ])
