# app/api/routes/admin/content.py
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_db
from app.core.rbac import require_role
from app.db.admin.audit import record_audit
from app.db.admin.enums import Role
from app.db.admin.models import AdminContent
from app.db.admin.schemas import ContentIn, ContentOut, ContentUpdate
from app.db.auth.models import User

router = APIRouter(prefix="/admin/content", tags=["admin:content"])
# Read side for the app itself: published pages are fetched by slug, no login needed.
public_router = APIRouter(prefix="/content", tags=["content"])


@public_router.get("/{slug}", response_model=ContentOut)
async def get_content(slug: str, db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(AdminContent).where(AdminContent.slug == slug))).scalars().first()
    if not row:
        raise HTTPException(404, "Content not found")
    return row


@router.get("", response_model=list[ContentOut])
async def list_content(db: AsyncSession = Depends(get_db), _=Depends(require_role(Role.admin, Role.super_admin))):
    return (await db.execute(select(AdminContent).order_by(AdminContent.slug))).scalars().all()

@router.post("", response_model=ContentOut, status_code=201)
async def create_content(
    payload: ContentIn,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    row = AdminContent(title=payload.title, slug=payload.slug, body=payload.body)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Content with that slug already exists.")
    record_audit(db, actor_user_id=admin.id, action="content.create", target_type="content", target_id=row.id, meta={"slug": row.slug})
    await db.commit()
    await db.refresh(row)
    return row

@router.patch("/{content_id}", response_model=ContentOut)
async def update_content(
    content_id: int,
    payload: ContentUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    row = await db.get(AdminContent, content_id)
    if not row:
        raise HTTPException(404, "Content not found")
    for k, v in payload.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(row, k, v)
    record_audit(db, actor_user_id=admin.id, action="content.update", target_type="content", target_id=row.id, meta={"slug": row.slug})
    await db.commit()
    await db.refresh(row)
    return row

@router.delete("/{content_id}")
async def delete_content(
    content_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    row = await db.get(AdminContent, content_id)
    if not row:
        raise HTTPException(404, "Content not found")
    record_audit(db, actor_user_id=admin.id, action="content.delete", target_type="content", target_id=row.id, meta={"slug": row.slug})
    await db.delete(row)
    await db.commit()
    return {"ok": True}
