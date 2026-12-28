"""Sign-in accounts made while importing a roster.

A system administrator can ask the import to give each person in the file who has no account yet a provider
account, plus the in-charge roles their row asks for (limited to their facility). Each temporary password is shown
once, in the import result and its downloadable workbook, and is never stored: the person sets their own at first
sign-in."""
import base64
import io
import re
import secrets
import unicodedata
from datetime import datetime

from sqlalchemy import func

from ..core import audit as system_audit
from ..core.phones import same_number
from ..core.roles import FACILITY_IN_CHARGE, PROVIDER, SUPERVISOR
from ..core.security import hash_passwords
from ..models import Role, User, UserRole, UserScope

ACCOUNT_ROLE_CODES = {"CTC_IN_CHARGE": SUPERVISOR, "FACILITY_IN_CHARGE": FACILITY_IN_CHARGE}
# The template's dropdown: one role, or both for a facility in-charge who also verifies CTC timesheets.
ACCOUNT_ROLE_CHOICES = ["CTC_IN_CHARGE", "FACILITY_IN_CHARGE", "CTC_IN_CHARGE + FACILITY_IN_CHARGE"]
ROLE_LABELS = {PROVIDER: "Provider", SUPERVISOR: "CTC In-Charge", FACILITY_IN_CHARGE: "Facility In-Charge"}
# A cell part with everything but its letters removed: CTC_IN_CHARGE, "CTC In-Charge" and "ctc incharge" all read CTCINCHARGE.
ROLE_NAMES = {"CTCINCHARGE": SUPERVISOR, "FACILITYINCHARGE": FACILITY_IN_CHARGE}
# Each new account costs one password hash. Past this many in one file the answer could outlast the proxy's 120 s,
# while the accounts were still saved: their temporary passwords would then be lost. Such a file is refused whole.
MAX_ACCOUNTS = 500
# Stands in for the hash until finish() hashes every new account's password together; never left on a saved account.
UNHASHED = "!pending"


def temporary_password() -> str:
    """12 characters from an alphabet without look-alikes (no 0/O, 1/l/I), easy to read out and type."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(12))


def roles_from_cell(value, facility_id) -> list[str]:
    """The in-charge roles a row's account_roles cell asks for. Codes or the names people write are both accepted:
    "CTC_IN_CHARGE + FACILITY_IN_CHARGE", "CTC In-Charge", "Facility in charge, CTC In-Charge"."""
    roles = []
    for part in re.split(r"[+,;/&]|\band\b|\bna\b", (value or "").strip(), flags=re.IGNORECASE):
        letters = re.sub(r"[^A-Z]", "", part.upper())
        if not letters:
            continue
        role = ROLE_NAMES.get(letters)
        if role is None:
            raise ValueError(f"Unknown account role '{part.strip()}'. Use CTC In-Charge, Facility In-Charge or both "
                             "(CTC_IN_CHARGE + FACILITY_IN_CHARGE)")
        if role not in roles:
            roles.append(role)
    if roles and not facility_id:
        raise ValueError("An in-charge account needs the facility on this row")
    return roles


YES = {"YES", "Y", "NDIYO", "TRUE", "1"}
NO = {"NO", "N", "HAPANA", "FALSE", "0"}


def wants_account(value, default: bool) -> bool:
    """A row's create_account cell: YES or NO (Ndiyo or Hapana also work); a blank cell follows the import's tick box."""
    text = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    if not text:
        return default
    if text in YES:
        return True
    if text in NO:
        return False
    raise ValueError(f"create_account must be YES or NO, not '{str(value).strip()}'")


def _plain(text) -> str:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.lower())


def username_for(db, staff, taken: set) -> str:
    """first.last in lower case (selemani.mwambe); a number is added when the name is already used."""
    base = ".".join(part for part in (_plain(staff.first_name), _plain(staff.last_name)) if part)[:60] or "provider"
    candidate, number = base, 2
    while candidate in taken or db.query(User.id).filter(func.lower(User.username) == candidate).first():
        candidate, number = f"{base}{number}", number + 1
    taken.add(candidate)
    return candidate


def create(db, current, staff, roles: list[str], facility_id, taken: set, filename: str, line_no: int) -> dict:
    """A provider account for this staff member (who has none), with any in-charge roles scoped to their facility."""
    clash = db.query(User).filter(User.phone.in_(same_number(staff.verified_phone))).first()
    if clash:
        raise ValueError(f"No account made: this phone already belongs to the account '{clash.username}'. "
                         "Link that account to the staff record instead")
    password = temporary_password()
    user = User(username=username_for(db, staff, taken), hashed_password=UNHASHED,
                full_name=staff.legal_name, phone=staff.verified_phone, must_change_password=True)
    db.add(user)
    db.flush()
    names = [PROVIDER, *roles]
    role_ids = {role.name: role.id for role in db.query(Role).filter(Role.name.in_(names))}
    for name in names:
        db.add(UserRole(user_id=user.id, role_id=role_ids[name], assigned_by=current.id))
    if roles:  # an in-charge approves only at their own facility
        db.add(UserScope(user_id=user.id, facility_id=facility_id, created_by=current.id))
    staff.user_id = user.id
    # Never the password itself in the audit trail.
    system_audit.record(db, current, "user", user.id, "create_for_staff",
                        after={"staff_id": staff.id, "username": user.username, "roles": names,
                               "facility_id": facility_id if roles else None},
                        reason=f"Roster import {filename} line {line_no}")
    return {"line": line_no, "staff_id": staff.id, "name": staff.legal_name, "phone": staff.verified_phone,
            "username": user.username, "temporary_password": password, "roles": [ROLE_LABELS[name] for name in names],
            "_user": user}


def finish(accounts: list[dict]) -> None:
    """Hash the temporary passwords of the accounts create() made, all at once, and drop the user objects."""
    if len(accounts) > MAX_ACCOUNTS:
        from fastapi import HTTPException
        raise HTTPException(413, f"This file would create {len(accounts):,} sign-in accounts; at most {MAX_ACCOUNTS} can be "
                                 "made in one import. Nothing was saved: split the file and import the parts")
    for account, hashed in zip(accounts, hash_passwords([a["temporary_password"] for a in accounts])):
        account.pop("_user").hashed_password = hashed


def workbook(accounts: list[dict], filename: str) -> str:
    """The accounts made by one import, as a base64 Excel workbook to hand out (it exists only in this response)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from ..core.serialize import spreadsheet_safe
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Accounts"
    sheet.append([f"Sign-in accounts from {filename}, {datetime.now():%Y-%m-%d %H:%M}"])
    sheet["A1"].font = Font(bold=True, size=13)
    sheet.append(["Give each person their own username and temporary password privately. "
                  "They choose a new password the first time they sign in. Delete this file once everyone has signed in."])
    sheet.append([])
    sheet.append(["Line", "Name", "Phone", "Username", "Temporary password", "Roles"])
    for cell in sheet[4]:
        cell.font = Font(bold=True)
    for account in accounts:
        sheet.append([account["line"], spreadsheet_safe(account["name"]), account["phone"], account["username"],
                      account["temporary_password"], ", ".join(account["roles"])])
    for letter, width in zip("ABCDEF", (6, 32, 16, 24, 20, 36)):
        sheet.column_dimensions[letter].width = width
    out = io.BytesIO()
    wb.save(out)
    return base64.b64encode(out.getvalue()).decode()
