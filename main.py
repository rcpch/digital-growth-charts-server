# standard imports
from contextlib import asynccontextmanager
import os
import secrets

# third party imports
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# local / rcpch imports
from rcpchgrowth import constants
from chart_data_cache import generate_chart_data_cache
from routers import (
    cdc,
    format_error,
    trisomy_21,
    trisomy_21_aap,
    turners,
    uk_who,
    utilities,
    who,
)
from schemas import UnprocessableEntityResponse
from server_metadata import API_SERVER_COMMIT, API_SERVER_VERSION
from routers.utils import CALCULATION_ENGINE_COMMIT, CALCULATION_ENGINE_VERSION


version = API_SERVER_VERSION

# To ensure the API can only be accessed in production via our API gateway.
# Either key is accepted, so that one can be replaced without rejecting calls.
def load_authorization_keys():
    keys = (os.getenv('AUTHORIZATION_KEY'), os.getenv('AUTHORIZATION_KEY_NEXT'))
    return [key for key in keys if key]


authorization_keys = load_authorization_keys()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Uvicorn waits for startup to complete before accepting connections.
    # Publish nothing until every supported chart has passed validation.
    app.state.chart_data = generate_chart_data_cache()
    try:
        yield
    finally:
        del app.state.chart_data


# Declare the FastAPI app
app = FastAPI(
        lifespan=lifespan,
        openapi_url="/",
        redoc_url=None,
        license_info={
            "name": "GNU Affero General Public License",
            "url": "https://www.gnu.org/licenses/agpl-3.0.en.html"
            },
    )

BUILD_HEADERS = {
    "X-Git-Revision": API_SERVER_COMMIT,
    "X-API-Server-Version": API_SERVER_VERSION,
    "X-Calculation-Engine-Commit": CALCULATION_ENGINE_COMMIT,
    "X-Calculation-Engine-Version": CALCULATION_ENGINE_VERSION,
}

# Set up CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=['*', 'http://localhost:8000'],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[*BUILD_HEADERS, "X-Growth-Reference"],
)


@app.middleware("http")
async def authorization_key_middleware(request, call_next):
    # Homepage always open to act as the healthcheck
    if not authorization_keys or request.url.path == '/':
        return await call_next(request)

    supplied = request.headers.get("Authorization", "").encode()
    if any(secrets.compare_digest(supplied, f"Bearer {key}".encode()) for key in authorization_keys):
        return await call_next(request)

    return JSONResponse(status_code=403, content={"detail": "Forbidden"})


@app.middleware("http")
async def include_provenance(request: Request, call_next):
    # Also fail closed if a server is configured to skip ASGI lifespan.
    if not hasattr(request.app.state, "chart_data"):
        response = JSONResponse(status_code=503, content={"detail": "Chart data unavailable"})
    else:
        response = await call_next(request)
    # Errors, the OpenAPI document and empty arrays have no measurement object.
    response.headers.update(BUILD_HEADERS)
    return response


@app.exception_handler(500)
async def internal_server_error(request: Request, exception: Exception):
    # Starlette handles uncaught exceptions outside the HTTP middleware.
    # Preserve its default body and let the server log the original error.
    return PlainTextResponse("Internal Server Error", status_code=500, headers=BUILD_HEADERS)


@app.exception_handler(StarletteHTTPException)
async def consistent_http_exception_handler(
    request: Request, exception: StarletteHTTPException
):
    if exception.status_code == 422 and isinstance(exception.detail, str):
        exception = StarletteHTTPException(
            status_code=exception.status_code,
            detail=[
                format_error(
                    loc=["request"],
                    msg=exception.detail,
                    error_type="value_error",
                    input=None,
                )
            ],
            headers=exception.headers,
        )
    return await http_exception_handler(request, exception)


# Include routers for each type of endpoint.
unprocessable_entity_response = {
    422: {
        "model": UnprocessableEntityResponse,
        "description": "Request validation or application-generated error",
    }
}


def include_reference_router(router: APIRouter, reference: str):
    async def identify_reference(response: Response):
        response.headers["X-Growth-Reference"] = reference

    app.include_router(
        router,
        responses=unprocessable_entity_response,
        dependencies=[Depends(identify_reference)],
    )


include_reference_router(uk_who, constants.UK_WHO)
include_reference_router(turners, constants.TURNERS)
include_reference_router(trisomy_21, constants.TRISOMY_21)
include_reference_router(trisomy_21_aap, constants.TRISOMY_21_AAP)
include_reference_router(cdc, constants.CDC)
include_reference_router(who, constants.WHO)
app.include_router(utilities, responses=unprocessable_entity_response)


# Customise API metadata
def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title="RCPCH Digital Growth API",
        version=version,
        description="Returns SDS and centiles for child growth measurements using growth references. Currently provides calculations based on the UK-WHO, Turner's Syndrome and Trisomy-21 references.",
        routes=app.routes,
    )

    # Clients (including the embedded Swagger UI on the documentation site)
    # resolve relative operation paths against these servers. Without this,
    # "Try it out" requests are sent to the host serving the schema
    # (e.g. raw.githubusercontent.com) instead of the API gateway (#284).
    openapi_schema["servers"] = [
        {"url": "https://api.rcpch.ac.uk/growth/v1", "description": "Production (Azure API Management)"},
        {"url": "http://localhost:8000", "description": "Local development"},
    ]

    # The API gateway authenticates requests with a subscription key in the
    # Subscription-Key header. Declaring the scheme lets Swagger UI prompt
    # for a key and send it with "Try it out" requests.
    openapi_schema["components"]["securitySchemes"] = {
        "apiKey": {
            "type": "apiKey",
            "description": "API gateway subscription key. Requests without a valid key receive Unauthorized or Not Found (4xx) responses.",
            "name": "Subscription-Key",
            "in": "header",
        }
    }
    openapi_schema["security"] = [{"apiKey": []}]

    for path in openapi_schema["paths"].values():
        for method, operation in path.items():
            for status, response in operation["responses"].items():
                headers = response.setdefault("headers", {})
                for name in BUILD_HEADERS:
                    headers[name] = {"schema": {"type": "string"}}
                if method == "post" and status == "200":
                    headers["X-Growth-Reference"] = {"schema": {"type": "string"}}

    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi


# Include the root endpoint (so it is _described_ in the APIspec).
@app.get("/", tags=["openapi3"])
def root():
    """
    # API spec endpoint
    * The root `/` API endpoint returns the openAPI3 specification in JSON format
    """
    return
