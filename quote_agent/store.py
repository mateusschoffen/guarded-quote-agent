"""In-memory data for the demo: clients, their sites, created requests and the tool-call ledger."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Site:
    id: int
    client_id: int
    domain: str
    platform: str
    active: bool = True


@dataclass(frozen=True)
class Client:
    id: int
    name: str


@dataclass(frozen=True)
class ChangeRequest:
    id: int
    client_id: int
    site_id: int | None
    title: str
    description: str
    hours: Decimal
    price: Decimal
    client_confirmation: str


@dataclass(frozen=True)
class LedgerEntry:
    tool_use_id: str
    client_id: int
    name: str
    result: dict[str, object]
    is_error: bool


@dataclass
class Store:
    clients: dict[int, Client] = field(default_factory=dict)
    sites: list[Site] = field(default_factory=list)
    requests: list[ChangeRequest] = field(default_factory=list)
    ledger: dict[str, LedgerEntry] = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def active_sites(self, client_id: int) -> list[Site]:
        return sorted(
            (s for s in self.sites if s.client_id == client_id and s.active),
            key=lambda s: s.domain,
        )

    def requests_for(self, client_id: int) -> list[ChangeRequest]:
        return [r for r in self.requests if r.client_id == client_id]


def demo_store() -> Store:
    """Two fictional clients. Client 2 exists so tests can prove one client can't reach another's data."""
    store = Store()
    store.clients = {1: Client(1, "Maple Street Bakery"), 2: Client(2, "Rivière Dental Clinic")}
    store.sites = [
        Site(10, 1, "maplestreetbakery.ca", "WordPress"),
        Site(11, 1, "order.maplestreetbakery.ca", "WooCommerce"),
        Site(12, 1, "old.maplestreetbakery.ca", "WordPress", active=False),
        Site(20, 2, "rivieredental.ca", "WordPress"),
    ]
    return store
