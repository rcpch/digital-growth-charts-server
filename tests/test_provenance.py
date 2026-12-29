"""Every operation identifies its builds, even without a measurement object."""

from importlib.metadata import version as distribution_version

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from rcpchgrowth._build_info import COMMIT as ENGINE_COMMIT

import main
from main import app
from schemas.response_schema_classes import APIServer, MeasurementObject
from server_metadata import API_SERVER_COMMIT, API_SERVER_NAME, API_SERVER_VERSION


client = TestClient(app)

CALCULATION_REQUEST = {
    "birth_date": "2020-04-12",
    "observation_date": "2028-06-12",
    "observation_value": 115,
    "sex": "female",
    "gestation_weeks": 40,
    "gestation_days": 0,
    "measurement_method": "height",
}
REFERENCE_ROUTES = [
    ("uk-who", "uk-who"),
    ("trisomy-21", "trisomy-21"),
    ("trisomy-21-aap", "trisomy-21-aap"),
    ("turner", "turners-syndrome"),
    ("cdc", "cdc"),
    ("who", "who"),
]


def assert_api_server_provenance(provenance):
    assert provenance["api_server"] == {
        "name": API_SERVER_NAME,
        "version": API_SERVER_VERSION,
        "commit": API_SERVER_COMMIT,
    }


def assert_build_headers(response):
    assert response.headers["X-Git-Revision"] == API_SERVER_COMMIT
    assert response.headers["X-API-Server-Version"] == API_SERVER_VERSION
    assert response.headers["X-Calculation-Engine-Version"] == distribution_version("rcpchgrowth")
    assert response.headers["X-Calculation-Engine-Commit"] == ENGINE_COMMIT


def test_provenance_headers_cover_every_operation_and_validation_error():
    root = client.get("/", headers={"Origin": "https://example.com"})
    assert root.status_code == 200
    assert_build_headers(root)
    assert "X-Growth-Reference" not in root.headers
    assert "X-Calculation-Engine-Commit" in root.headers["access-control-expose-headers"]

    for path, operations in root.json()["paths"].items():
        if "post" not in operations:
            continue
        responses = operations["post"]["responses"]
        assert "X-Growth-Reference" in responses["200"]["headers"]
        invalid = client.post(path, json={})
        assert invalid.status_code == 422
        assert_build_headers(invalid)
        assert "X-Growth-Reference" not in invalid.headers
        assert "X-Calculation-Engine-Commit" in responses["422"]["headers"]


def test_provenance_on_forbidden_and_unavailable_responses(monkeypatch):
    monkeypatch.setattr(main, "authorization_keys", ["test-only"])
    forbidden = client.post("/who/calculation", json=CALCULATION_REQUEST)
    assert forbidden.status_code == 403
    assert_build_headers(forbidden)
    monkeypatch.delattr(app.state, "chart_data")
    unavailable = client.get("/")
    assert unavailable.status_code == 503
    assert_build_headers(unavailable)


def test_unhandled_errors_keep_their_body_and_identify_both_builds(monkeypatch):
    def fail(*args):
        raise RuntimeError("simulated server failure")

    monkeypatch.setattr("routers.ukwho.get_named_chart", fail)
    response = TestClient(app, raise_server_exceptions=False).post(
        "/uk-who/chart-coordinates", json={"sex": "female", "measurement_method": "height"}
    )
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert "X-Growth-Reference" not in response.headers
    assert_build_headers(response)


def test_empty_fictional_array_and_inline_errors_keep_their_shapes():
    empty = client.post(
        "/trisomy-21-aap/fictional-child-data",
        json={"measurement_method": "bmi", "sex": "male", "start_sds": 8},
    )
    assert empty.status_code == 200 and empty.json() == []
    assert_build_headers(empty)
    assert empty.headers["X-Growth-Reference"] == "trisomy-21-aap"

    failed = client.post(
        "/turner/bulk-calculation",
        json={
            "sex": "male",
            "birth_date": "2020-04-12",
            "measurement_method": "height",
            "observations": [{"observation_date": "2023-04-12", "observation_value": 95}],
        },
    )
    assert failed.status_code == 200
    assert_build_headers(failed)
    assert failed.headers["X-Growth-Reference"] == "turners-syndrome"
    assert failed.json()["results"][0]["type"] == "value_error"
    assert "provenance" not in failed.json()["results"][0]


@pytest.mark.parametrize(("endpoint", "growth_reference"), REFERENCE_ROUTES)
def test_calculation_passes_through_package_provenance(endpoint, growth_reference):
    response = client.post(f"/{endpoint}/calculation", json=CALCULATION_REQUEST)

    assert response.status_code == 200
    provenance = response.json()["provenance"]
    assert provenance["growth_reference"] == growth_reference
    assert (
        provenance["calculation_engine"]["name"] == "rcpch/rcpchgrowth-python"
    )
    assert provenance["calculation_engine"]["version"] == distribution_version(
        "rcpchgrowth"
    )
    assert provenance["calculation_engine"]["commit"] == ENGINE_COMMIT
    assert response.headers["X-Growth-Reference"] == growth_reference
    assert_build_headers(response)
    assert_api_server_provenance(provenance)


@pytest.mark.parametrize(("endpoint", "growth_reference"), REFERENCE_ROUTES)
def test_bulk_calculation_passes_through_provenance_without_changing_inline_errors(endpoint, growth_reference):
    response = client.post(
        f"/{endpoint}/bulk-calculation",
        json={
            "birth_date": "2020-04-12",
            "sex": "female",
            "gestation_weeks": 40,
            "gestation_days": 0,
            "measurement_method": "height",
            "observations": [
                {"observation_date": "2028-06-12", "observation_value": 115},
                {"observation_date": "2019-06-12", "observation_value": 115},
            ],
        },
    )

    assert response.status_code == 200
    assert_build_headers(response)
    assert response.headers["X-Growth-Reference"] == growth_reference
    assert response.json()["results"][0]["provenance"]["growth_reference"] == growth_reference
    assert_api_server_provenance(response.json()["results"][0]["provenance"])
    assert response.json()["results"][1]["type"] == "value_error"
    assert "provenance" not in response.json()["results"][1]


@pytest.mark.parametrize(("endpoint", "growth_reference"), REFERENCE_ROUTES)
def test_fictional_child_measurements_pass_through_provenance(endpoint, growth_reference):
    response = client.post(
        f"/{endpoint}/fictional-child-data",
        json={
            "measurement_method": "height",
            "sex": "female",
            "start_chronological_age": 1,
            "end_age": 1.1,
            "gestation_weeks": 40,
            "gestation_days": 0,
            "measurement_interval_type": "days",
            "measurement_interval_number": 30,
            "start_sds": 0,
            "drift": False,
            "noise": False,
        },
    )

    assert response.status_code == 200
    assert_build_headers(response)
    assert response.headers["X-Growth-Reference"] == growth_reference
    assert response.json()
    assert all(
        measurement["provenance"]["growth_reference"] == growth_reference
        for measurement in response.json()
    )
    assert all(
        measurement["provenance"]["api_server"]
        == {
            "name": API_SERVER_NAME,
            "version": API_SERVER_VERSION,
            "commit": API_SERVER_COMMIT,
        }
        for measurement in response.json()
    )


@pytest.mark.parametrize(("endpoint", "growth_reference"), REFERENCE_ROUTES)
def test_chart_coordinates_carries_provenance(endpoint, growth_reference):
    sex = "female" if endpoint == "turner" else "male"
    response = client.post(
        f"/{endpoint}/chart-coordinates",
        json={"sex": sex, "measurement_method": "height"},
    )

    assert response.status_code == 200
    provenance = response.json()["provenance"]
    assert provenance["growth_reference"] == growth_reference
    assert (
        provenance["calculation_engine"]["name"] == "rcpch/rcpchgrowth-python"
    )
    assert provenance["calculation_engine"]["version"] == distribution_version(
        "rcpchgrowth"
    )
    assert provenance["calculation_engine"]["commit"] == ENGINE_COMMIT
    assert response.headers["X-Growth-Reference"] == growth_reference
    assert_build_headers(response)
    assert_api_server_provenance(provenance)


@pytest.mark.parametrize("reference", ["uk-who", "cdc", "who"])
def test_mid_parental_height_carries_provenance(reference):
    response = client.post(
        "/utilities/mid-parental-height",
        json={
            "height_paternal": 180,
            "height_maternal": 165,
            "sex": "male",
            "reference": reference,
        },
    )

    assert response.status_code == 200
    provenance = response.json()["provenance"]
    assert provenance["growth_reference"] == reference
    assert (
        provenance["calculation_engine"]["name"] == "rcpch/rcpchgrowth-python"
    )
    assert provenance["calculation_engine"]["version"] == distribution_version(
        "rcpchgrowth"
    )
    assert provenance["calculation_engine"]["commit"] == ENGINE_COMMIT
    assert response.headers["X-Growth-Reference"] == reference
    assert_build_headers(response)
    assert_api_server_provenance(provenance)


def test_measurement_schema_rejects_invalid_reference_and_filters_unknown_fields():
    response = client.post("/uk-who/calculation", json=CALCULATION_REQUEST)
    measurement = response.json()
    measurement["unrelated_field"] = "filtered"

    validated = MeasurementObject.model_validate(measurement)

    assert "unrelated_field" not in validated.model_dump()

    measurement["provenance"]["growth_reference"] = "invalid"
    with pytest.raises(ValidationError):
        MeasurementObject.model_validate(measurement)


def test_api_server_schema_rejects_invalid_build_identity():
    with pytest.raises(ValidationError):
        APIServer(
            name="rcpch/digital-growth-charts-server",
            version="5.0.0",
            commit="not-a-commit",
        )


def test_openapi_documents_required_provenance_contract():
    schema = app.openapi()["components"]["schemas"]

    assert "provenance" in schema["MeasurementObject"]["required"]
    assert "provenance" in schema["Centile_Data"]["required"]
    assert "provenance" in schema["MidParentalHeightResponse"]["required"]
    assert schema["Provenance"]["required"] == [
        "growth_reference",
        "calculation_engine",
        "api_server",
    ]
    assert schema["Provenance"]["properties"]["growth_reference"]["enum"] == [
        "uk-who",
        "trisomy-21",
        "trisomy-21-aap",
        "turners-syndrome",
        "cdc",
        "who",
    ]
    assert schema["APIServer"]["required"] == ["name", "version", "commit"]
    assert (
        schema["APIServer"]["properties"]["name"]["const"]
        == "rcpch/digital-growth-charts-server"
    )
