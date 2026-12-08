"""legal.py - records which version of the Terms and Privacy Policy a user accepted."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth import _require_db, get_current_user_id, get_db_or_503
from auth_billing_models import TermsAcceptance

router = APIRouter(prefix="/legal", tags=["legal"])


class AcceptRequest(BaseModel):
    version: str = Field(min_length=1, max_length=40)


@router.get("/acceptance")
def accepted_versions(user_id: int = Depends(get_current_user_id), db: Session | None = Depends(get_db_or_503)):
    db = _require_db(db)
    rows = db.query(TermsAcceptance.version).filter(TermsAcceptance.user_id == user_id).all()
    return {"versions": [row.version for row in rows]}


@router.post("/acceptance")
def accept(req: AcceptRequest, user_id: int = Depends(get_current_user_id), db: Session | None = Depends(get_db_or_503)):
    db = _require_db(db)
    exists = db.query(TermsAcceptance).filter(
        TermsAcceptance.user_id == user_id, TermsAcceptance.version == req.version).first()
    if not exists:
        db.add(TermsAcceptance(user_id=user_id, version=req.version))
        db.commit()
    return {"accepted": True}
