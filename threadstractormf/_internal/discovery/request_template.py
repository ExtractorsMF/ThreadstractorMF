"""Captured GraphQL request model and per-page form assembly."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

_GRAPHQL_PATH = "https://www.threads.com/graphql/query"


@dataclass
class RequestTemplate:
    """Captured query parameters, session tokens and all relay variables."""

    params: dict[str, str] = field(default_factory=dict)
    nonces: dict[str, str] = field(default_factory=dict)
    variables: dict[str, Any] = field(default_factory=dict)
    username: str = ""
    user_id: str = ""
    endpoint: str = _GRAPHQL_PATH
    captured_at: float = 0.0

    @property
    def doc_id(self) -> str:
        return self.params.get("doc_id", "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "params": self.params,
            "nonces": self.nonces,
            "variables": self.variables,
            "username": self.username,
            "user_id": self.user_id,
            "endpoint": self.endpoint,
            "captured_at": self.captured_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RequestTemplate:
        variables = data.get("variables")
        return cls(
            params={str(k): str(v) for k, v in (data.get("params") or {}).items()},
            nonces={str(k): str(v) for k, v in (data.get("nonces") or {}).items()},
            variables=variables if isinstance(variables, dict) else {},
            username=str(data.get("username") or ""),
            user_id=str(data.get("user_id") or ""),
            endpoint=str(data.get("endpoint") or _GRAPHQL_PATH),
            captured_at=float(data.get("captured_at") or 0.0),
        )

    def is_usable(self) -> bool:
        """Missing replay variables (including relay flags) invalidate the template."""
        return bool(self.params.get("doc_id") and self.params.get("lsd") and self.variables)


def build_body(template: RequestTemplate, variables: dict[str, Any]) -> dict[str, str]:
    """Override only page variables; keep all captured relay feature flags."""
    body = dict(template.params)
    merged = dict(template.variables)
    merged.update(variables)
    body["variables"] = json.dumps(merged)
    return body
