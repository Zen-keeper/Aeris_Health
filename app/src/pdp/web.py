"""HTTP layer: FastAPI routes and the single place where errors become JSON.

The service never sees HTTP types. Protocol concerns (request parsing, status
codes, CORS) stay here so the business rules remain directly unit-testable.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .errors import AppError, ValidationError
from .service import PdpService

logger = logging.getLogger("pdp.web")


class AddToCartRequest(BaseModel):
    # Forbid unknown fields so a client cannot smuggle price/stock values that
    # the server would have to ignore; rejection makes the mistake explicit.
    model_config = ConfigDict(extra="forbid", strict=True)

    skuId: str = Field(min_length=1)
    quantity: int


def create_app(service: PdpService | None = None) -> FastAPI:
    """Build an app with an injected service, allowing isolated API tests."""
    app = FastAPI(
        title="Aeris Variant PDP API",
        version="1.0.0",
        description="Product, option and cart API for the variant PDP exercise.",
    )
    # Development-only convenience: the Vite dev server runs on a different
    # origin. Restrict this list before any real deployment.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key"],
    )

    state_service = service or PdpService()

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Normalise framework 404/405 responses to the same error envelope.
        code = "E_NOT_FOUND" if exc.status_code == 404 else "E_HTTP"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail)}},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only report field paths, never the submitted values (which may contain
        # arbitrary client data).
        fields = [
            ".".join(str(part) for part in error.get("loc", ())[1:]) or "body"
            for error in exc.errors()
        ]
        error = ValidationError("Request validation failed", details={"fields": fields})
        return JSONResponse(status_code=error.status, content=error.to_dict())

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled request failure", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "E_INTERNAL",
                    "message": "An unexpected error occurred",
                }
            },
        )

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/products/{product_id}")
    def get_product(product_id: str) -> dict[str, Any]:
        return state_service.get_product(product_id)

    @app.post("/api/cart/items")
    def add_to_cart(
        body: AddToCartRequest,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        result = state_service.add_to_cart(
            sku_id=body.skuId,
            quantity=body.quantity,
            idempotency_key=idempotency_key,
        )
        # 201 for a new reservation, 200 for a replay of the same key. Both
        # return the same payload shape so the client can treat them alike.
        response.status_code = 200 if result.replayed else 201
        return {**result.response, "replayed": result.replayed}

    @app.get("/api/cart")
    def get_cart() -> dict[str, Any]:
        return state_service.get_cart()

    @app.delete("/api/cart")
    def clear_cart() -> dict[str, Any]:
        return state_service.clear_cart()

    return app


app = create_app()


def main(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Programmatic entry point used by app/run.py."""
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="info")
