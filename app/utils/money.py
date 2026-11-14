from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MONEY_01 = Decimal("0.01")
MONEY_05 = Decimal("0.05")


class DecimalParseError(ValueError):
    pass


def parse_decimal(value: object, default: Decimal | None = None) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None:
        if default is not None:
            return default
        raise DecimalParseError("Bitte geben Sie eine Zahl ein.")
    text = str(value).strip()
    if not text:
        if default is not None:
            return default
        raise DecimalParseError("Bitte geben Sie eine Zahl ein.")
    text = (
        text.replace("CHF", "")
        .replace("Fr.", "")
        .replace("'", "")
        .replace("’", "")
        .replace(" ", "")
        .strip()
    )
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise DecimalParseError(f"Ungültige Zahl: {value}") from exc


def round_to_increment(value: Decimal, increment: str | Decimal = MONEY_01) -> Decimal:
    step = parse_decimal(increment)
    if step <= 0:
        step = MONEY_01
    units = (value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return (units * step).quantize(MONEY_01, rounding=ROUND_HALF_UP)


def format_chf(value: Decimal | str | int | float) -> str:
    amount = round_to_increment(parse_decimal(value), MONEY_01)
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    integer_part, decimal_part = f"{amount:.2f}".split(".")
    grouped = []
    while integer_part:
        grouped.insert(0, integer_part[-3:])
        integer_part = integer_part[:-3]
    return f"{sign}CHF {'’'.join(grouped)}.{decimal_part}"


def format_decimal(value: Decimal, places: int = 2) -> str:
    quant = Decimal("1").scaleb(-places)
    return f"{value.quantize(quant, rounding=ROUND_HALF_UP):.{places}f}"


def decimal_to_db(value: Decimal | str | int | float) -> str:
    return format(parse_decimal(value), "f")
