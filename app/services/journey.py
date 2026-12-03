"""Replaceable journey information lookup boundary. No official provider is bundled."""
from dataclasses import dataclass
from datetime import date
import re
from typing import Protocol


@dataclass(frozen=True)
class JourneyInfo:
    train_number: str | None = None
    train_name: str | None = None
    journey_date: date | None = None
    coach_number: str | None = None
    seat_number: str | None = None
    journey_from: str | None = None
    journey_to: str | None = None


class JourneyInformationProvider(Protocol):
    provider_id: str
    is_mock: bool

    def lookup(self, pnr: str) -> JourneyInfo | None:
        """Look up journey details for an already format-validated PNR."""


def is_valid_pnr(value: str) -> bool:
    return bool(re.fullmatch(r"\d{10}", value or ""))


def mask_pnr(value: str) -> str:
    return "*" * max(len(value) - 4, 0) + value[-4:]


class MockJourneyProvider:
    """Static demonstration values; these are not railway records."""

    provider_id = "mock_demo"
    is_mock = True

    def lookup(self, pnr: str) -> JourneyInfo | None:
        if not is_valid_pnr(pnr):
            return None
        return JourneyInfo(
            train_number="DEMO-0001",
            train_name="Demonstration Express (MOCK)",
            journey_date=date(2030, 1, 1),
            coach_number="DEMO-COACH",
            seat_number="DEMO-SEAT",
            journey_from="DEMO ORIGIN",
            journey_to="DEMO DESTINATION",
        )


def get_journey_provider(provider_name: str) -> JourneyInformationProvider | None:
    """Only the opt-in mock is available; unknown/real providers remain disabled."""
    if provider_name.strip().lower() == "mock":
        return MockJourneyProvider()
    return None
