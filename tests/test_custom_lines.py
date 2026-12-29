"""HTTP regression cases for unplottable custom lines and fictional children (#305)."""

import json
from itertools import product

import pytest
from fastapi.testclient import TestClient

from main import app
from schemas import UnprocessableEntityResponse


client = TestClient(app, raise_server_exceptions=False)
REFERENCES = ["uk-who", "who", "cdc", "trisomy-21", "trisomy-21-aap", "turner"]
SUPPORTED = [
    (reference, sex, method)
    for reference, sex, method in product(
        REFERENCES, ["female", "male"], ["height", "weight", "bmi", "ofc"]
    )
    if reference != "turner" or (sex == "female" and method == "height")
]


def errors(response):
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    json.dumps(body, allow_nan=False)
    details = UnprocessableEntityResponse.model_validate(body).detail
    assert details and all(error.type == "value_error" for error in details)
    return details


@pytest.mark.parametrize("reference,sex,method", SUPPORTED)
@pytest.mark.parametrize("centile", [-1, 0, 100, 150])
def test_centile_bounds(reference, sex, method, centile):
    response = client.post(
        f"/{reference}/chart-coordinates",
        json={"sex": sex, "measurement_method": method, "centile_format": [centile]},
    )
    error, = errors(response)
    assert error.loc == ["body", "centile_format", 0]
    assert "greater than 0 and less than 100" in error.msg
    assert error.input == centile
    if centile == 0:
        assert "is_sds" in error.msg


@pytest.mark.parametrize("reference", REFERENCES)
def test_mixed_centiles_identify_each_invalid_index(reference):
    response = client.post(
        f"/{reference}/chart-coordinates",
        json={"sex": "female", "measurement_method": "height", "centile_format": [10, 0, 90, 100]},
    )
    assert [e.loc for e in errors(response)] == [
        ["body", "centile_format", 1],
        ["body", "centile_format", 3],
    ]


@pytest.mark.parametrize("reference", REFERENCES)
@pytest.mark.parametrize("is_sds,values", [(False, [0.4, 50, 99.99]), (True, [-2, 0, 2])])
def test_custom_lines_accept_fractions_and_zero_sds(reference, is_sds, values):
    response = client.post(
        f"/{reference}/chart-coordinates",
        json={"sex": "female", "measurement_method": "height", "is_sds": is_sds, "centile_format": values},
    )
    assert response.status_code == 200
    segments = response.json()["centile_data"]
    assert segments
    for segment in segments:
        for sexes in segment.values():
            lines = sexes["female"]["height"]
            assert [line["sds" if is_sds else "centile"] for line in lines] == values


def test_undefined_aap_bmi_points_are_retained_even_for_a_whole_line():
    # For boys, the AAP BMI table has L = -1.435 and S >= 0.098.
    # At +8 SDS, 1 + L*S*z is negative at every age. At +4 only some
    # points are undefined. In both cases the age remains on the chart.
    request = {"sex": "male", "measurement_method": "bmi"}
    response = client.post(
        "/trisomy-21-aap/chart-coordinates",
        json={**request, "is_sds": True, "centile_format": [4, 8]},
    )
    assert response.status_code == 200
    points = {4: [], 8: []}
    for segment in response.json()["centile_data"]:
        for sexes in segment.values():
            for line in sexes["male"]["bmi"]:
                points[line["sds"]].extend(line["data"])
    assert [p["x"] for p in points[4]] == [p["x"] for p in points[8]]
    assert sum(p["y"] is None for p in points[4]) == 16
    assert len(points[8]) == 48
    assert all(p["y"] is None for p in points[8])

    fictional = client.post("/trisomy-21-aap/fictional-child-data", json={**request, "start_sds": 8})
    assert fictional.status_code == 200
    assert fictional.json() == []


def test_cdc_bmi_accepts_the_finite_line_next_to_an_overflow():
    request = {"sex": "male", "measurement_method": "bmi", "is_sds": True}
    url = "/cdc/chart-coordinates"
    assert client.post(url, json={**request, "centile_format": [8.29]}).status_code == 200
    response = client.post(url, json={**request, "centile_format": [8.29, 8.3, 9]})
    assert [error.loc for error in errors(response)] == [
        ["body", "centile_format", 1],
        ["body", "centile_format", 2],
    ]


@pytest.mark.parametrize("reference,sex,method", SUPPORTED)
@pytest.mark.parametrize("sds", [20, 1000])
def test_extreme_sds_chart(reference, sex, method, sds):
    response = client.post(
        f"/{reference}/chart-coordinates",
        json={"sex": sex, "measurement_method": method, "centile_format": [0, sds], "is_sds": True},
    )
    if reference == "cdc" and method == "bmi":
        error, = errors(response)
        assert error.loc == ["body", "centile_format", 1]
        assert error.input == sds
        assert "CDC BMI" in error.msg and "closer to 0" in error.msg
    else:
        assert response.status_code == 200
        json.dumps(response.json(), allow_nan=False)


@pytest.mark.parametrize("reference,sex,method", SUPPORTED)
def test_extreme_fictional_start_sds(reference, sex, method):
    response = client.post(
        f"/{reference}/fictional-child-data",
        json={"sex": sex, "measurement_method": method, "start_sds": 9},
    )
    if reference == "cdc" and method == "bmi":
        error, = errors(response)
        assert error.loc == ["body", "start_sds"]
        assert "CDC BMI" in error.msg and "closer to 0" in error.msg
    else:
        assert response.status_code == 200
        json.dumps(response.json(), allow_nan=False)


def test_fictional_drift_can_produce_infinity_from_a_finite_start():
    response = client.post(
        "/cdc/fictional-child-data",
        json={"sex": "female", "measurement_method": "bmi", "start_sds": 7, "drift": True, "drift_range": 2},
    )
    error, = errors(response)
    assert error.loc == ["body", "drift_range"]
    assert "Reduce drift_range" in error.msg


@pytest.mark.parametrize(
    "fragment,index",
    [
        ('"centile_format":[1e400,"invalid"]', 0),
        ('"centile_format":[50,"NaN"]', 1),
        ('"centile_format":[0,"Infinity"],"is_sds":true', 1),
    ],
)
def test_nonfinite_input_is_not_echoed_in_error(fragment, index):
    response = client.post(
        "/trisomy-21/chart-coordinates",
        content='{"sex":"male","measurement_method":"height",' + fragment + '}',
        headers={"Content-Type": "application/json"},
    )
    error, = errors(response)
    assert error.loc == ["body", "centile_format", index]
    assert error.input is None


@pytest.mark.parametrize("field", ["start_sds", "drift_range", "noise_range"])
def test_fictional_nonfinite_input_is_not_echoed_in_error(field):
    response = client.post(
        "/cdc/fictional-child-data",
        json={"sex": "male", "measurement_method": "bmi", field: "NaN"},
    )
    error, = errors(response)
    assert error.loc == ["body", field]
    assert error.input is None


@pytest.mark.parametrize(
    "endpoint,fragment",
    [
        ("chart-coordinates", '"centile_format":1e400'),
        ("chart-coordinates", '"centile_format":[[1e400]]'),
        ("fictional-child-data", '"start_sds":{"value":1e400}'),
    ],
)
def test_malformed_input_with_an_overflow_still_returns_json(endpoint, fragment):
    response = client.post(
        f"/cdc/{endpoint}",
        content='{"sex":"male","measurement_method":"bmi",' + fragment + '}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    json.dumps(response.json(), allow_nan=False)
    assert UnprocessableEntityResponse.model_validate(response.json()).detail


@pytest.mark.parametrize("values", [[1e-322], [1e307]])
def test_turner_does_not_silently_return_an_empty_chart(values):
    response = client.post(
        "/turner/chart-coordinates",
        json={"sex": "female", "measurement_method": "height", "centile_format": values, "is_sds": values[0] > 100},
    )
    error, = errors(response)
    assert error.loc[:2] == ["body", "centile_format"]
