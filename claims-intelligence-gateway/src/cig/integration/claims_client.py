"""Client for the downstream claims system. All calls pass through the egress guard."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

import httpx


class TransientError(RuntimeError):
    """Retry later: timeout, connection failure, 5xx, 429."""


class PermanentError(RuntimeError):
    """Do not retry: 4xx such as validation failure, unknown claim, idempotency conflict."""


@dataclass
class Receipt:
    transaction_id: str
    received_at: str
    replay: bool
    http_status: int


class ClaimsClient:
    def __init__(self, http: httpx.Client, base_url: str, token: str, client_id: str = "claims-intelligence-gateway"):
        self.http = http
        self.base = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}", "X-Client-Id": client_id}

    def get_claim(self, claim_number: str) -> dict | None:
        r = self.http.get(f"{self.base}/api/v1/claims/{quote(claim_number, safe='')}", headers=self.headers)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def find_by_claimant(self, name: str) -> list[dict]:
        r = self.http.get(f"{self.base}/api/v1/claims", params={"claimant": name}, headers=self.headers)
        r.raise_for_status()
        return r.json()

    def post(self, claim_number: str, idempotency_key: str, payload_json: str) -> Receipt:
        try:
            r = self.http.post(f"{self.base}/api/v1/claims/{quote(claim_number, safe='')}/postings", content=payload_json,
                               headers=self.headers | {"Idempotency-Key": idempotency_key,
                                                       "Content-Type": "application/json"})
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise TransientError(f"{type(e).__name__}") from e
        if r.status_code in (200, 201):
            try:
                d = r.json()
                return Receipt(str(d["transaction_id"]), str(d["received_at"]), bool(d.get("idempotent_replay")), r.status_code)
            except (ValueError, KeyError, TypeError) as e:
                raise TransientError(f"HTTP {r.status_code} with an unreadable receipt") from e
        if r.status_code >= 500 or r.status_code == 429:
            raise TransientError(f"HTTP {r.status_code}")
        raise PermanentError(f"HTTP {r.status_code}: {r.text[:200]}")

    # demo helpers
    def postings(self) -> list[dict]:
        r = self.http.get(f"{self.base}/api/v1/postings", headers=self.headers)
        r.raise_for_status()
        return r.json()

    def set_fault(self, mode: str | None, count: int = 1) -> dict:
        r = self.http.post(f"{self.base}/admin/faults", json={"mode": mode, "count": count}, headers=self.headers)
        r.raise_for_status()
        return r.json()

    def get_fault(self) -> dict:
        r = self.http.get(f"{self.base}/admin/faults", headers=self.headers)
        r.raise_for_status()
        return r.json()
