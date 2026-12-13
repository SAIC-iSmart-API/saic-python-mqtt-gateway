from __future__ import annotations

import pytest

from integrations.home_assistant.utils import snake_case


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Heated Seat Left", "heated_seat_left"),
        ("Charging-Status", "charging_status"),
        ("already_snake", "already_snake"),
        ("Mixed Case-and Dash", "mixed_case_and_dash"),
        ("", ""),
    ],
)
def test_snake_case(value: str, expected: str) -> None:
    assert snake_case(value) == expected


@pytest.mark.parametrize("value", [None, 1, b"bytes"])
def test_snake_case_rejects_non_str(value: object) -> None:
    with pytest.raises(TypeError):
        snake_case(value)  # type: ignore[arg-type]
