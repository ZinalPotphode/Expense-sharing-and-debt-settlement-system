"""Application failures, independent of HTTP status codes."""


class AppError(Exception):
    """Base class for failures that the API can translate consistently."""


class NotFoundError(AppError):
    pass


class BusinessRuleError(AppError):
    pass


class ConflictError(AppError):
    pass


class VersionConflict(ConflictError):
    """A conditional group version update did not match its expected version."""


class InvariantError(AppError):
    """Persisted accounting data violates an internal invariant."""
