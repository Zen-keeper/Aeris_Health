"""Deterministic in-memory Xero fake used by executable integration tests."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections import defaultdict
from typing import Any

from xero_sync.connection import AccessToken
from xero_sync.http import APIRequest, APIResponse, CONNECTIONS_PATH, INVOICES_PATH


class FakeXero:
    def __init__(self) -> None:
        self.valid_tokens = {"token"}
        self.connections_body = [
            {
                "id": "connection-1",
                "tenantId": "tenant-1",
                "tenantType": "ORGANISATION",
                "tenantName": "Demo",
            }
        ]
        self.pages: dict[int, dict[str, Any]] = {}
        self.search_results: list[dict[str, Any]] = []
        self.created_invoices: list[dict[str, Any]] = []
        self.idempotency_cache: dict[str, tuple[str, APIResponse]] = {}
        self.faults: dict[str, list[Exception | APIResponse]] = defaultdict(list)
        self.create_faults: list[Exception | APIResponse] = []
        self.lose_create_response = False
        self.requests: list[APIRequest] = []
        self.create_count = 0
        self.before_send = None
        self._lock = threading.RLock()

    def queue_fault(self, label: str, fault: Exception | APIResponse) -> None:
        self.faults[label].append(fault)

    @staticmethod
    def _fingerprint(request: APIRequest) -> str:
        canonical = json.dumps(
            {"method": request.method, "url": request.url, "body": request.body},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _pop_fault(self, *labels: str) -> None:
        for label in labels:
            if self.faults[label]:
                fault = self.faults[label].pop(0)
                if isinstance(fault, Exception):
                    raise fault
                # A response fault is returned through a private marker exception so
                # send() can keep a simple control flow.
                raise _ResponseFault(fault)

    def send(self, request: APIRequest) -> APIResponse:
        with self._lock:
            self.requests.append(copy.deepcopy(request))
            if self.before_send:
                self.before_send(request)
            try:
                if request.url == CONNECTIONS_PATH:
                    self._pop_fault("connections")
                elif request.url == INVOICES_PATH and request.method == "GET":
                    if "SearchTerm" in request.params:
                        self._pop_fault("search")
                    else:
                        self._pop_fault(f"invoices:{request.params.get('page')}", "invoices")
                elif request.url == INVOICES_PATH and request.method == "POST":
                    self._pop_fault("create")
                return self._send(request)
            except _ResponseFault as fault:
                return fault.response

    def _send(self, request: APIRequest) -> APIResponse:
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ")
        if not auth.startswith("Bearer ") or token not in self.valid_tokens:
            return APIResponse(401, {"error": "invalid_token"})

        if request.url == CONNECTIONS_PATH:
            return APIResponse(200, copy.deepcopy(self.connections_body))

        if request.url != INVOICES_PATH:
            return APIResponse(404, {"error": "not_found"})

        if request.method == "GET" and "SearchTerm" in request.params:
            term = str(request.params["SearchTerm"])
            source = self.search_results if self.search_results else self.created_invoices
            results = [
                item
                for item in source
                if term.lower() in str(item.get("Reference", "")).lower()
                or term.lower() in str(item.get("InvoiceNumber", "")).lower()
            ]
            return APIResponse(200, {"Invoices": copy.deepcopy(results)})

        if request.method == "GET":
            page = int(request.params.get("page", 1))
            body = copy.deepcopy(self.pages.get(page, {"Invoices": []}))
            return APIResponse(200, body)

        if request.method == "POST":
            key = request.headers.get("Idempotency-Key", "")
            if not key:
                return APIResponse(400, {"error": "missing idempotency key"})
            if len(key) > 128:
                return APIResponse(400, {"error": "Idempotency Key is too long"})
            fingerprint = self._fingerprint(request)
            if key in self.idempotency_cache:
                old_fingerprint, cached = self.idempotency_cache[key]
                if old_fingerprint != fingerprint:
                    return APIResponse(
                        400,
                        {"error": f"Idempotency Key: {key} is used with a different request."},
                    )
                if self.lose_create_response:
                    self.lose_create_response = False
                    raise TimeoutError("cached response lost")
                return copy.deepcopy(cached)

            if self.create_faults:
                fault = self.create_faults.pop(0)
                if isinstance(fault, Exception):
                    raise fault
                if fault.status >= 500:
                    self.idempotency_cache[key] = (fingerprint, copy.deepcopy(fault))
                return fault

            self.create_count += 1
            invoice = {
                **copy.deepcopy(request.body),
                "InvoiceID": f"invoice-{self.create_count}",
                "InvoiceNumber": f"INV-{self.create_count:04d}",
            }
            self.created_invoices.append(copy.deepcopy(invoice))
            response = APIResponse(200, {"Invoices": [copy.deepcopy(invoice)]})
            self.idempotency_cache[key] = (fingerprint, copy.deepcopy(response))
            if self.lose_create_response:
                self.lose_create_response = False
                raise TimeoutError("response lost after create")
            return response

        return APIResponse(501, {"error": "not implemented"})


class _ResponseFault(Exception):
    def __init__(self, response: APIResponse) -> None:
        self.response = response


class FakeTokenProvider:
    def __init__(self, tokens: list[AccessToken]) -> None:
        if not tokens:
            raise ValueError("at least one token is required")
        self.tokens = tokens
        self.index = 0
        self.refresh_count = 0

    def current(self) -> AccessToken:
        return self.tokens[self.index]

    def refresh(self) -> AccessToken:
        self.refresh_count += 1
        if self.index + 1 >= len(self.tokens):
            raise TimeoutError("refresh failed")
        self.index += 1
        return self.current()
