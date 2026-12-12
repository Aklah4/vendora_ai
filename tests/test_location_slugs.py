import pytest

from app.core.location_slugs import normalize_location_slug


def test_location_slug_normalization_is_canonical():
    assert normalize_location_slug("  Caf\u00e9 & CO -- East ") == "cafe-co-east"
    assert normalize_location_slug("North--Studio") == "north-studio"


@pytest.mark.parametrize("value", ["", "   ", "---", "!!!", "\u2603"])
def test_location_slug_rejects_values_without_ascii_letters_or_numbers(value):
    with pytest.raises(ValueError, match="at least one letter or number"):
        normalize_location_slug(value)


def test_location_slug_truncation_is_valid_and_distinguishes_long_inputs():
    first = normalize_location_slug("a" * 180 + "x")
    second = normalize_location_slug("a" * 180 + "y")

    assert len(first) == 180
    assert len(second) == 180
    assert first != second
    assert first[-33] == "-"
    assert first[-32:].isalnum()
