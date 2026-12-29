"""Run the API lifespan once for all in-process clients in this test worker."""

import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture(scope="session", autouse=True)
def running_app():
    with TestClient(app):
        yield app
