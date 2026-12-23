"""Current authenticated user profile endpoint."""

from fastapi import APIRouter, Depends

from app.models.tenancy import User
from app.schemas.tenancy import UserResponse
from app.services.auth import get_current_user

router = APIRouter(prefix="/api/v1", tags=["identity"])


@router.get("/me", response_model=UserResponse)
async def read_me(current_user: User = Depends(get_current_user)) -> User:
    """Return the authenticated user's profile."""
    return current_user

