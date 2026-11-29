"""UUIDv7 generation for persisted entity identifiers."""

from uuid import UUID

import uuid6


def new_uuid() -> UUID:
    return uuid6.uuid7()
