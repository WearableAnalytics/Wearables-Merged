from typing import Dict, List, Type
from .base import BaseCloudProvider
from .garmin import GarminProvider
from .polar import PolarProvider
from .google_health import GoogleHealthProvider
from .oura import OuraProvider
from .whoop import WhoopProvider
from .withings import WithingsProvider

_PROVIDERS: Dict[str, Type[BaseCloudProvider]] = {
    "garmin": GarminProvider,
    "polar": PolarProvider,
    "google_health": GoogleHealthProvider,
    "fitbit": GoogleHealthProvider,  # for Fitbit & Pixel Watch
    "oura": OuraProvider,
    "whoop": WhoopProvider,
    "withings": WithingsProvider,
}


def get_provider(name: str) -> BaseCloudProvider:
    provider_cls = _PROVIDERS.get(name.lower())
    if not provider_cls:
        raise ValueError(f"Unknown cloud provider '{name}'. Available: {list(_PROVIDERS.keys())}")
    return provider_cls()


def get_provider_aliases(name: str) -> List[str]:
    """Returns all registered provider names sharing the same provider class (with requested name first)."""
    requested = name.lower()
    provider_cls = _PROVIDERS.get(requested)
    if not provider_cls:
        return [requested]
    aliases = [requested]
    for key, cls in _PROVIDERS.items():
        if cls is provider_cls and key != requested:
            aliases.append(key)
    return aliases


def list_available_providers() -> List[str]:
    return list(_PROVIDERS.keys())
