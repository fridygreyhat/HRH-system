"""Bank details typed by people: plain names only, so they can never act as a spreadsheet formula or markup."""
import re
from typing import Optional

BANK_TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,'&/()\-]{0,99}$")
MESSAGE = "Bank and branch names: letters, digits, spaces and . , ' & / ( ) - only, starting with a letter or digit."


ACCOUNT_NUMBER = re.compile(r"^[0-9]{6,34}$")  # as on the provider's own payment-details form
ACCOUNT_MESSAGE = "Bank account number: 6 to 34 digits, as on the bank statement."


def account_number(value) -> Optional[str]:
    """Digits only (spaces and dashes dropped), 6 to 34 of them; blank gives None."""
    digits = re.sub(r"[\s\-]", "", str(value or ""))
    if digits and not ACCOUNT_NUMBER.fullmatch(digits):
        raise ValueError(ACCOUNT_MESSAGE)
    return digits or None


def bank_text(value: Optional[str]) -> Optional[str]:
    value = re.sub(r"\s+", " ", value or "").strip()
    if not value:
        return None
    if not BANK_TEXT.fullmatch(value):
        raise ValueError(MESSAGE)
    return value
