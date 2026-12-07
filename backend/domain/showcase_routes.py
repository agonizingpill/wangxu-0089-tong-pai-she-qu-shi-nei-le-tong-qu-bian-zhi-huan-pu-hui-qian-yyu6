"""Expose the two-sample post-rehearsal listening showcase and its consent ledger."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import showcases

router = APIRouter(tags=["Post-rehearsal listening showcase"])


@router.post("/rehearsals/{code}/showcase/consents", status_code=201)
def grant_consent(code: str, form: showcases.ConsentForm, actor=Depends(allow("operator", "admin"))):
    """Grant public consent for one original ballot and republish the sample pair."""
    with transaction() as conn:
        return showcases.decide(conn, code, form, actor["username"])


@router.post("/rehearsals/{code}/showcase/withdrawals", status_code=201)
def withdraw_consent(code: str, form: showcases.WithdrawalForm, actor=Depends(allow("operator", "admin"))):
    """Withdraw consent; the whole pair containing that ballot is taken down and reselected."""
    with transaction() as conn:
        return showcases.withdraw(conn, code, form, actor["username"])


@router.get("/rehearsals/{code}/showcase")
def showcase(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return showcases.current(conn, code)
