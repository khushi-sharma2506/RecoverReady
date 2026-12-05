"""Data loaders and synthetic-only mock REST adapters for RecoverReady."""

from src.adapters.loader import (
    DEFAULT_DATA_DIR,
    EXPECTED_DATASET_FILES,
    DatasetBundle,
    DatasetLoadError,
    load_all_datasets,
    extended_scenarios_for,
    load_extended_scenarios,
)
from src.adapters.rest_adapters import (
    ALLOWED_SYNTHETIC_SCHEMES,
    DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
    BackupPlatformAdapter,
    CmdbAdapter,
    MockBackupPlatformAdapter,
    MockCmdbAdapter,
    MockRestResponse,
    MockTicket,
    MockTicketingAdapter,
    SyntheticAllowlistError,
    TicketingAdapter,
    validate_synthetic_endpoint,
)

__all__ = [
    "ALLOWED_SYNTHETIC_SCHEMES",
    "BackupPlatformAdapter",
    "CmdbAdapter",
    "DEFAULT_DATA_DIR",
    "DEFAULT_SYNTHETIC_HOST_ALLOWLIST",
    "DatasetBundle",
    "DatasetLoadError",
    "EXPECTED_DATASET_FILES",
    "MockBackupPlatformAdapter",
    "MockCmdbAdapter",
    "MockRestResponse",
    "MockTicket",
    "MockTicketingAdapter",
    "SyntheticAllowlistError",
    "TicketingAdapter",
    "load_all_datasets",
    "extended_scenarios_for",
    "load_extended_scenarios",
    "validate_synthetic_endpoint",
]
