from fastapi import HTTPException


def validate_symbol(symbol: str) -> None:
    if not symbol.isdigit() or len(symbol) > 6:
        raise HTTPException(
            status_code=400,
            detail="Use a numeric Saudi Exchange symbol, e.g. 2222.",
        )
