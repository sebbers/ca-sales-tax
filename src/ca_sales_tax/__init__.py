"""California sales and use tax rates by address, with cent-safe tax and refund math."""

from .cdtfa import AsyncCdtfaClient, CdtfaClient, CdtfaError, InvalidAddressError, ServiceUnavailableError
from .geocode import AsyncCensusGeocoder, AsyncGeocoder, CensusGeocoder, Geocoder
from .lookup import AddressNotFoundError, AsyncTaxRateLookup, NotInCaliforniaError, TaxRateLookup
from .models import AmbiguousRateError, Flag, GeocodeMatch, Jurisdiction, RateResult, Source
from .money import OrderTax, Split, allocate, order_tax, refund_tax, round_cents, split_inclusive, tax
from .table import NotInTableError, RateTable

__version__ = "0.1.0"

__all__ = [
    "AddressNotFoundError",
    "AmbiguousRateError",
    "AsyncCdtfaClient",
    "AsyncCensusGeocoder",
    "AsyncGeocoder",
    "AsyncTaxRateLookup",
    "CdtfaClient",
    "CdtfaError",
    "CensusGeocoder",
    "Flag",
    "GeocodeMatch",
    "Geocoder",
    "InvalidAddressError",
    "Jurisdiction",
    "NotInCaliforniaError",
    "NotInTableError",
    "OrderTax",
    "RateResult",
    "RateTable",
    "ServiceUnavailableError",
    "Source",
    "Split",
    "TaxRateLookup",
    "allocate",
    "order_tax",
    "refund_tax",
    "round_cents",
    "split_inclusive",
    "tax",
]
