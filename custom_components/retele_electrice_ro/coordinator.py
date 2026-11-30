"""Coordinator: aduce și procesează datele contului Rețele Electrice."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    HistorySnapshot,
    InstantReading,
    OfficialReading,
    PodSnapshot,
    ReteleApi,
    ReteleAuthError,
    ReteleError,
    ReteleRateLimitError,
)
from .const import (
    CONF_PODS,
    CONF_PRICE_PER_KWH,
    CONF_REFERENCE_READING,
    DEFAULT_REFERENCE_READING,
    DOMAIN,
    HISTORY_REFRESH,
    HISTORY_RETRY,
)

_LOGGER = logging.getLogger(__name__)

# După atâtea cicluri consecutive fără index instant se avertizează o dată.
STALE_CYCLES_WARNING = 3


@dataclass(frozen=True)
class PodData:
    """Starea derivată a unui POD. Nu conține date personale."""

    pod: str
    details: dict[str, Any]
    identity: dict[str, str] = field(repr=False)
    smart_meter: bool
    instant: InstantReading | None
    history: HistorySnapshot | None
    reference: OfficialReading | None
    consumption_kwh: float | None
    cost: float | None


def compute_consumption(
    instant: InstantReading | None, reference: OfficialReading | None
) -> float | None:
    """Index instant − index citit. Negativ (date în întârziere) → necunoscut."""
    if instant is None or reference is None:
        return None
    value = round(instant.index_kwh - reference.index_kwh, 3)
    return value if value >= 0 else None


def compute_cost(consumption: float | None, price: float | None) -> float | None:
    if consumption is None or price is None or price <= 0:
        return None
    return round(consumption * price, 2)


class ReteleCoordinator(DataUpdateCoordinator[dict[str, PodData]]):
    """Coordinator Rețele Electrice."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: ReteleApi, minutes: int
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self.api = api
        self._pods: list[str] = list(entry.data.get(CONF_PODS, []))
        self._last: dict[str, PodData] = {}
        self._history_at: datetime | None = None
        self._auth_failures = 0
        self._stale_cycles = 0
        self._stale_warned = False

    @property
    def price(self) -> float | None:
        value = self.config_entry.options.get(CONF_PRICE_PER_KWH)
        return float(value) if isinstance(value, (int, float)) else None

    @property
    def reference_mode(self) -> str:
        return self.config_entry.options.get(
            CONF_REFERENCE_READING, DEFAULT_REFERENCE_READING
        )

    def _history_due(self, now: datetime) -> bool:
        return self._history_at is None or now - self._history_at >= HISTORY_REFRESH

    def _track_staleness(self, snapshots: dict[str, PodSnapshot]) -> None:
        """Avertizează o dată dacă portalul nu mai întoarce niciun index valid."""
        smart = [snap for snap in snapshots.values() if snap.smart_meter]
        if not smart or any(snap.instant is not None for snap in smart):
            if self._stale_warned:
                _LOGGER.info("Indexul instant este din nou disponibil")
            self._stale_cycles = 0
            self._stale_warned = False
            return
        self._stale_cycles += 1
        if self._stale_cycles >= STALE_CYCLES_WARNING and not self._stale_warned:
            self._stale_warned = True
            _LOGGER.warning(
                "Portalul nu a întors niciun index valid în ultimele %s actualizări; "
                "se păstrează ultimele valori. Posibil ca portalul să se fi schimbat: "
                "activează logurile de debug și deschide un issue.",
                self._stale_cycles,
            )

    async def _async_update_data(self) -> dict[str, PodData]:
        now = dt_util.utcnow()
        include_history = self._history_due(now)
        try:
            snapshots = await self.api.async_fetch(self._pods, include_history)
        except ReteleAuthError as err:
            # Un singur eșec poate fi trecător: abia al doilea consecutiv cere reauth.
            self._auth_failures += 1
            if self._auth_failures >= 2:
                raise ConfigEntryAuthFailed("Autentificare respinsă") from None
            raise UpdateFailed("Autentificare respinsă de portal") from err
        except ReteleRateLimitError as err:
            _LOGGER.warning(
                "Portalul a limitat cererile (HTTP 429), Retry-After: %s",
                err.retry_after,
            )
            raise UpdateFailed(str(err)) from err
        except ReteleError as err:
            raise UpdateFailed(str(err)) from err
        self._auth_failures = 0

        if not snapshots:
            raise UpdateFailed("Niciun loc de consum selectat nu a fost găsit în cont")

        history_ok = False
        data: dict[str, PodData] = {}
        for pod, snap in snapshots.items():
            previous = self._last.get(pod)
            # Valorile lipsă sau invalide păstrează ultima valoare bună.
            instant = snap.instant or (previous.instant if previous else None)
            history = snap.history if snap.history_fetched else None
            if history is None and previous is not None:
                history = previous.history
            history_ok = history_ok or snap.history_fetched
            reference = (
                history.pick(self.reference_mode) if history is not None else None
            )
            consumption = compute_consumption(instant, reference)
            data[pod] = PodData(
                pod=pod,
                details=snap.details,
                identity=snap.identity,
                smart_meter=snap.smart_meter,
                instant=instant,
                history=history,
                reference=reference,
                consumption_kwh=consumption,
                cost=compute_cost(consumption, self.price),
            )

        self._track_staleness(snapshots)

        if include_history:
            # Dacă istoricul a eșuat, se reîncearcă peste o oră, nu la fiecare ciclu.
            self._history_at = (
                now if history_ok else now - HISTORY_REFRESH + HISTORY_RETRY
            )
        self._last = data
        return data


def reading_date_attr(value: date | None) -> str | None:
    return value.isoformat() if value else None
