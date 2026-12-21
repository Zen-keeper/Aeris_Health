"""Executable reference components for the Task C Xero integration review.

The package is deliberately SDK-neutral and uses only the Python standard library.
Tests inject a fake transport; no real Xero tenant or credential is required.
"""

from .errors import (
    APIError,
    AuthenticationRequired,
    IntegrationError,
    ReconciliationConflict,
    ScopeUpdateRequired,
    ValidationError,
)
from .http import APIRequest, APIResponse, XeroAPI

__all__ = [
    "APIError",
    "APIRequest",
    "APIResponse",
    "AuthenticationRequired",
    "IntegrationError",
    "ReconciliationConflict",
    "ScopeUpdateRequired",
    "ValidationError",
    "XeroAPI",
]
