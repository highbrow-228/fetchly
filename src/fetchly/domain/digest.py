# Standard library imports
import hashlib


def url_digest(url: str) -> str:
    """Hex SHA-256 of a link.

    Redis keys and media ids are built from it, so stored data depends on
    the exact value.
    """
    return hashlib.sha256(url.encode()).hexdigest()
