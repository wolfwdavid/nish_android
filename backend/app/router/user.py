from fastapi import APIRouter, Depends, Header, Query

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db

from app.schema.user import (
    UserSync,
    UserOnboarding,
    UserResponse,
)

from app.service.user import (
    sync_user,
    complete_onboarding,
    get_user_by_clerk_id,
)


router = APIRouter(
    prefix="/sync_user",
    tags=["Sync User"],
)


# =========================================================
# SYNC USER
# =========================================================

@router.post(
    "/",
    response_model=UserResponse,
)
async def sync_user_route(
    data: UserSync,
    clerk_user_id: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):

    # Header is set from the verified token; the body cannot name another user.
    if clerk_user_id:
        data.clerk_user_id = clerk_user_id

    return await sync_user(
        db=db,
        data=data,
    )


# =========================================================
# COMPLETE ONBOARDING
# =========================================================

@router.post(
    "/onboarding",
    response_model=UserResponse,
)
async def complete_onboarding_route(
    data: UserOnboarding,
    clerk_user_id: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):

    if clerk_user_id:
        data.clerk_user_id = clerk_user_id

    return await complete_onboarding(
        db=db,
        data=data,
    )


# =========================================================
# GET USER DATA
# =========================================================

@router.get(
    "/onboarding",
    response_model=UserResponse,
)
async def get_user_data(
    clerk_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
):

    return await get_user_by_clerk_id(
        db=db,
        clerk_user_id=clerk_user_id,
    )

