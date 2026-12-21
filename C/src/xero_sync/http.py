"""Small HTTP abstraction used by all components.

Production code can adapt urllib, requests, or an SDK to Transport. Tests use a
 deterministic fake so response status, headers, timeouts and duplicates are exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol
from urllib.parse import urlencode

from .errors import APIError, ValidationError

CONNECTIONS_PATH = "https://api.xero.com/connections"
INVOICES_PATH = "https://api.xero.com/api.xro/2.0/Invoices"


@dataclass(frozen=True)
class APIRequest:
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    params: Mapping[str, Any] = field(default_factory=dict)
    body: Any = None

    @property
    def path_with_query(self) -> str:
        if not self.params:
            return self.url
        return f"{self.url}?{urlencode(self.params, doseq=True)}"


@dataclass(frozen=True)
class APIResponse:
    status: int
    body: Any = None
    headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.status, int) or isinstance(self.status, bool):
            raise ValidationError("HTTP status must be an integer")
        if not 100 <= self.status <= 599:
            raise ValidationError("HTTP status must be between 100 and 599")

    @property
    def normalized_headers(self) -> dict[str, str]:
        return {str(key).lower(): str(value) for key, value in self.headers.items()}

    def header(self, name: str, default: str = "") -> str:
        return self.normalized_headers.get(name.lower(), default)


class Transport(Protocol):
    def send(self, request: APIRequest) -> APIResponse:
        """Send one request or raise TimeoutError/OSError for transport failures."""


class XeroAPI:
    """Thin API wrapper that exposes headers and never hides failures."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport

    def request(
        self,
        method: str,
        url: str,
        *,
        access_token: str,
        tenant_id: str | None = None,
        params: Mapping[str, Any] | None = None,
        body: Any = None,
        idempotency_key: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        if not access_token or not isinstance(access_token, str):
            raise ValidationError("access_token must be a non-empty string")
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }
        if tenant_id is not None:
            if not isinstance(tenant_id, str) or not tenant_id.strip():
                raise ValidationError("tenant_id must be a non-blank string")
            headers["Xero-tenant-id"] = tenant_id
        if idempotency_key is not None:
            if not 1 <= len(idempotency_key) <= 128:
                raise ValidationError("Idempotency-Key length must be 1..128")
            headers["Idempotency-Key"] = idempotency_key
        if extra_headers:
            protected = {"authorization", "xero-tenant-id", "idempotency-key"}
            if protected.intersection(key.lower() for key in extra_headers):
                raise ValidationError("extra_headers cannot override security headers")
            headers.update(extra_headers)
        request = APIRequest(
            method=method.upper(),
            url=url,
            headers=headers,
            params=params or {},
            body=body,
        )
        response = self.transport.send(request)
        if not isinstance(response, APIResponse):
            raise ValidationError("transport must return APIResponse")
        if not 200 <= response.status < 300:
            raise APIError(response)
        return response

    def connections(self, access_token: str) -> list[dict[str, Any]]:
        response = self.request("GET", CONNECTIONS_PATH, access_token=access_token)
        if not isinstance(response.body, list):
            raise ValidationError("Connections response must be a JSON array")
        for item in response.body:
            if not isinstance(item, dict):
                raise ValidationError("Each connection must be an object")
        return response.body

    def invoice_page(
        self,
        access_token: str,
        tenant_id: str,
        *,
        page: int,
        page_size: int,
        modified_since: str | None = None,
        order: str = "UpdatedDateUTC",
    ) -> dict[str, Any]:
        if page < 1 or not 1 <= page_size <= 1000:
            raise ValidationError("page must be >= 1 and page_size must be 1..1000")
        params: dict[str, Any] = {"page": page, "pageSize": page_size, "order": order}
        response = self.request(
            "GET",
            INVOICES_PATH,
            access_token=access_token,
            tenant_id=tenant_id,
            params=params,
            extra_headers={"If-Modified-Since": modified_since} if modified_since else None,
        )
        if not isinstance(response.body, dict) or not isinstance(response.body.get("Invoices"), list):
            raise ValidationError("Invoice page must contain an Invoices array")
        return response.body

    def create_invoice(
        self,
        access_token: str,
        tenant_id: str,
        payload: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        response = self.request(
            "POST",
            INVOICES_PATH,
            access_token=access_token,
            tenant_id=tenant_id,
            body=dict(payload),
            idempotency_key=idempotency_key,
        )
        if not isinstance(response.body, dict) or not isinstance(response.body.get("Invoices"), list):
            raise ValidationError("Create invoice response must contain an Invoices array")
        if len(response.body["Invoices"]) != 1:
            raise ValidationError("Exactly one created invoice must be returned")
        invoice = response.body["Invoices"][0]
        if not isinstance(invoice, dict) or not invoice.get("InvoiceID"):
            raise ValidationError("Created invoice must contain InvoiceID")
        return invoice

    def search_invoices(
        self,
        access_token: str,
        tenant_id: str,
        reference: str,
    ) -> list[dict[str, Any]]:
        if not reference:
            raise ValidationError("reference must not be empty")
        response = self.request(
            "GET",
            INVOICES_PATH,
            access_token=access_token,
            tenant_id=tenant_id,
            params={"SearchTerm": reference, "page": 1, "pageSize": 1000},
        )
        if not isinstance(response.body, dict) or not isinstance(response.body.get("Invoices"), list):
            raise ValidationError("Invoice search response must contain an Invoices array")
        if not all(isinstance(item, dict) for item in response.body["Invoices"]):
            raise ValidationError("Invoice search results must be objects")
        # Callers (reconciliation) iterate the invoice rows directly; returning the
        # whole body would iterate its keys (strings) and break candidate matching.
        return response.body["Invoices"]
