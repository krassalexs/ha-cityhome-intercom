class CityHomeError(Exception):
    """CityHome request failed."""


class CityHomeAuthError(CityHomeError):
    """Authentication required."""


class CityHomeConnectionError(CityHomeError):
    """Service unavailable."""


class CityHomeResponseError(CityHomeError):
    """Unexpected response."""
