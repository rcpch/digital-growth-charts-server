"""Startup, coverage and reference joins for the named chart-coordinate matrix."""

from copy import deepcopy
from itertools import product
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rcpchgrowth import constants as c

import chart_data_cache as cache
import main


def test_import_does_not_generate_charts():
    subprocess.run(
        [
            sys.executable, "-c",
            "from unittest.mock import patch\n"
            "with patch('rcpchgrowth.chart_functions.create_chart') as generate:\n"
            "    import main\n"
            "    generate.assert_not_called()\n"
            "    assert not hasattr(main.app.state, 'chart_data')",
        ],
        check=True,
    )


def test_complete_matrix(running_app):
    keys = {
        (fmt, ref, sex, method)
        for fmt, ref, sex, method in product(
            cache.CENTILE_FORMATS, c.REFERENCES, c.SEXES, c.MEASUREMENT_METHODS
        )
        if ref != c.TURNERS or (sex, method) == (c.FEMALE, c.HEIGHT)
    }
    assert len(keys) == 164
    assert set(running_app.state.chart_data) == keys
    assert c.EXTENDED_WHO_CENTILES not in cache.CENTILE_FORMATS


def test_startup_publishes_once_and_shutdown_discards_the_matrix(monkeypatch, tmp_path, running_app):
    monkeypatch.chdir(tmp_path)
    app = FastAPI(lifespan=main.lifespan)
    charts = running_app.state.chart_data
    calls = []

    def record(reference, fmt, measurement_method, sex):
        assert not hasattr(app.state, "chart_data")
        key = fmt, reference, sex, measurement_method
        calls.append(key)
        return charts[key]

    monkeypatch.setattr(cache.chart_functions, "create_chart", record)
    with TestClient(app):
        first = app.state.chart_data
        assert first == charts
        assert calls == list(charts)
    assert not hasattr(app.state, "chart_data")
    calls.clear()
    with TestClient(app):
        assert app.state.chart_data == first
        assert app.state.chart_data is not first
        assert calls == list(charts)
    assert not list(tmp_path.iterdir())


def test_incomplete_registry_cannot_pass_validation(monkeypatch):
    monkeypatch.setattr(cache, "supported_charts", lambda: [])
    with pytest.raises(RuntimeError, match="Expected 164 named charts"):
        cache.generate_chart_data_cache()


def test_partial_generation_fails_startup(monkeypatch, running_app):
    app = FastAPI(lifespan=main.lifespan)
    keys = list(running_app.state.chart_data)[:2]
    monkeypatch.setattr(cache, "supported_charts", lambda: keys)

    def fail_second(reference, fmt, measurement_method, sex):
        key = fmt, reference, sex, measurement_method
        if key == keys[1]:
            raise ValueError("generation failed")
        return running_app.state.chart_data[key]

    monkeypatch.setattr(cache.chart_functions, "create_chart", fail_second)
    with pytest.raises(RuntimeError, match="generation failed") as exc:
        with TestClient(app):
            pytest.fail("startup accepted an incomplete matrix")
    assert str(keys[1]) in str(exc.value)
    assert not hasattr(app.state, "chart_data")


@pytest.mark.parametrize("defect", ["segment", "line", "age", "missing", "null", "nan", "inf", "label", "sds"])
def test_malformed_chart_fails_startup(defect, monkeypatch, running_app):
    key = (c.THREE_PERCENT_CENTILES, c.TURNERS, c.FEMALE, c.HEIGHT)
    chart = deepcopy(running_app.state.chart_data[key])
    lines = chart[0][c.TURNERS][c.FEMALE][c.HEIGHT]
    point = lines[0]["data"][0]
    if defect == "segment":
        chart.clear()
    elif defect == "line":
        lines.pop()
    elif defect == "age":
        point["x"] = 1.5
    elif defect == "missing":
        lines[0]["data"].pop()
    elif defect == "null":
        point["y"] = None
    elif defect == "nan":
        lines[0]["sds"] = float("nan")
    elif defect == "sds":
        lines[0]["sds"] -= 0.01
    elif defect == "inf":
        point["y"] = float("inf")
    else:
        point["l"] = 99
    monkeypatch.setattr(cache, "supported_charts", lambda: [key])
    monkeypatch.setattr(cache.chart_functions, "create_chart", lambda *a, **kw: chart)
    with pytest.raises(RuntimeError, match=c.TURNERS):
        cache.generate_chart_data_cache()


def test_undefined_tail_does_not_permit_missing_values_earlier(running_app):
    key = (c.EIGHTY_FIVE_PERCENT_CENTILES, c.TRISOMY_21, c.MALE, c.BMI)
    chart = deepcopy(running_app.state.chart_data[key])
    tail = chart[0][c.TRISOMY_21][c.MALE][c.BMI][-1]
    assert tail["centile"] == 99.99
    assert tail["data"][-1]["y"] is None
    assert tail["data"][0]["y"] is not None
    tail["data"][0]["y"] = None
    with pytest.raises(ValueError, match="Invalid point"):
        cache.validate_chart(key, chart)


def test_health_and_requests_fail_closed_without_startup(monkeypatch):
    monkeypatch.delattr(main.app.state, "chart_data")
    client = TestClient(main.app)
    assert client.get("/").status_code == 503
    assert client.post("/who/chart-coordinates", json={}).status_code == 503


def test_only_custom_lists_generate_at_request_time(monkeypatch, running_app):
    from routers import ukwho

    create_chart = ukwho.create_chart
    generated = []

    def record(*args, **kwargs):
        generated.append(args[1])
        return create_chart(*args, **kwargs)

    monkeypatch.setattr(ukwho, "create_chart", record)
    client = TestClient(running_app)
    request = {"sex": "male", "measurement_method": "height"}
    for _ in range(2):
        named = client.post("/uk-who/chart-coordinates", json=request)
        custom = client.post("/uk-who/chart-coordinates", json={**request, "centile_format": [50]})
        assert named.status_code == custom.status_code == 200
        assert custom.json()["provenance"] == named.json()["provenance"]
        for a, b in zip(named.json()["centile_data"], custom.json()["centile_data"], strict=True):
            component = next(iter(a))
            assert a[component]["male"]["height"][4] == b[component]["male"]["height"][0]
    assert generated == [[50], [50]]
    assert len(running_app.state.chart_data) == 164


def test_joins_keep_both_reference_values(running_app):
    # The agreed CDC age-two step in spec/chart-coordinate-lifecycle.md
    # separates infant recumbent length and child standing height.
    charts = running_app.state.chart_data
    fmt = c.COLE_TWO_THIRDS_SDS_NINE_CENTILES
    cdc = charts[fmt, c.CDC, c.MALE, c.HEIGHT]
    infant = cdc[1][c.CDC_INFANT][c.MALE][c.HEIGHT][0]["data"][-1]
    child = cdc[2][c.CDC_CHILD][c.MALE][c.HEIGHT][0]["data"][0]
    assert infant == {"l": 0.4, "x": 2, "y": 79.7136}
    assert child == {"l": 0.4, "x": 2, "y": 77.2371}

    # Engine #101: UK90 and WHO each have a point at 42 weeks.
    uk = charts[fmt, c.UK_WHO, c.MALE, c.HEIGHT]
    early = uk[0][c.UK90_PRETERM][c.MALE][c.HEIGHT][4]["data"]
    later = uk[1][c.UK_WHO_INFANT][c.MALE][c.HEIGHT][4]["data"]
    assert early[0]["x"] == round(c.TWENTY_FIVE_WEEKS_GESTATION, 4)
    assert early[-1]["x"] == later[0]["x"] == round(c.FORTY_TWO_WEEKS_GESTATION, 4)
    assert early[-1]["y"] != later[0]["y"]


def test_uk_who_named_cole_spacing_differs_from_a_literal_centile(running_app):
    client = TestClient(running_app)
    request = {"sex": "female", "measurement_method": "height"}
    path = "/uk-who/chart-coordinates"
    named = client.post(path, json=request).json()["centile_data"]
    custom = client.post(path, json={**request, "centile_format": [2]}).json()["centile_data"]
    for a, b in zip(named, custom, strict=True):
        component = next(iter(a))
        cole = a[component]["female"]["height"][1]
        literal = b[component]["female"]["height"][0]
        assert cole["centile"] == literal["centile"] == 2
        assert cole["sds"] == -2
        assert literal["sds"] == -2.05


def test_trisomy_bmi_uses_the_final_two_reference_rows(running_app):
    # Styles BMI table, final two male M values (engine #110).
    key = (c.COLE_TWO_THIRDS_SDS_NINE_CENTILES, c.TRISOMY_21, c.MALE, c.BMI)
    series = running_app.state.chart_data[key][0][c.TRISOMY_21][c.MALE][c.BMI]
    assert series[4]["data"][-2:] == [
        {"l": 50, "x": 18.83, "y": 23.3669},
        {"l": 50, "x": 18.92, "y": 23.4053},
    ]
