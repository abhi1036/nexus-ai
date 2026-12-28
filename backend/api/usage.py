from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.database.connection import get_db
from backend.users.dependencies import get_current_user
from backend.users.models import User
from backend.usage.service import get_admin_usage, get_user_usage, is_admin_email

router = APIRouter(prefix="/usage", tags=["Usage"])


@router.get("/me")
def my_usage(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_user_usage(db, current_user.id)


@router.get("/admin")
def admin_usage(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not is_admin_email(current_user.email):
        raise HTTPException(status_code=403, detail="Admin access is not enabled for this account.")
    return get_admin_usage(db)
