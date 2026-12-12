import hashlib
import re
import unicodedata


_MAX_SLUG_LENGTH = 180
_HASH_SUFFIX_LENGTH = 32


def normalize_location_slug(value):
    if not isinstance(value, str):
        raise ValueError("Location slug must be a non-empty string.")

    ascii_value = (
        unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    )
    normalized = re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")
    if not normalized:
        raise ValueError("Location slug must contain at least one letter or number.")

    if len(normalized) <= _MAX_SLUG_LENGTH:
        return normalized

    suffix = hashlib.sha256(normalized.encode("ascii")).hexdigest()[
        :_HASH_SUFFIX_LENGTH
    ]
    prefix_length = _MAX_SLUG_LENGTH - _HASH_SUFFIX_LENGTH - 1
    prefix = normalized[:prefix_length].rstrip("-")
    return f"{prefix}-{suffix}"
