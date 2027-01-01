from fastapi import HTTPException

from validation import validate_symbol


def test_valid_tadawul_symbol():
    validate_symbol("2222")


def test_reject_non_numeric_symbol():
    try:
        validate_symbol("ARAMCO")
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("Non-numeric symbols must be rejected")


def test_reject_oversized_symbol():
    try:
        validate_symbol("1234567")
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("Oversized symbols must be rejected")
