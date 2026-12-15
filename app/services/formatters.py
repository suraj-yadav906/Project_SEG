"""Indian currency and date display formatters."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def format_inr(value, show_decimals=True):
    """Format a number in Indian digit grouping: e.g., 123456.5 -> ₹1,23,456.50."""
    if value is None or value == "":
        amount = Decimal("0.00")
    else:
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return str(value)

    negative = amount < 0
    amount = abs(amount)
    formatted = f"{amount:.2f}" if show_decimals else f"{amount:.0f}"

    if "." in formatted:
        int_part, dec_part = formatted.split(".", 1)
    else:
        int_part, dec_part = formatted, ""

    if len(int_part) > 3:
        last_three = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        grouped = ",".join(groups) + "," + last_three
    else:
        grouped = int_part

    result = f"₹{grouped}"
    if dec_part:
        result += f".{dec_part}"
    return f"-{result}" if negative else result


def format_month_label(value):
    """Format a YYYY-MM-01 date as 'Jan 2026'."""
    if value is None:
        return ""
    if isinstance(value, str):
        value = datetime.strptime(value[:10], "%Y-%m-%d").date()
    elif isinstance(value, datetime):
        value = value.date()
    return value.strftime("%b %Y")


def format_date_dmy(value):
    """Format a date as DD-MM-YYYY for Indian readability."""
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return value
    elif isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    return str(value)
