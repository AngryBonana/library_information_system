from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, select

from app.api.deps import SessionDep, StaffUser
from app.models.catalog import Category
from app.schemas.catalog import CategoryCreate, CategoryRead, CategoryUpdate
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern

router = APIRouter(prefix="/categories", tags=["Каталог: категории"])

SORT_COLUMNS = {"name": Category.name, "category_id": Category.category_id}


@router.get("", response_model=Page[CategoryRead], summary="Список категорий")
async def list_categories(
    session: SessionDep,
    q: str | None = Query(default=None, max_length=100, description="Поиск по названию"),
    sort: Literal["name", "category_id"] = "name",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[CategoryRead]:
    filters = []
    if q and q.strip():
        filters.append(ilike_ci(Category.name, like_pattern(q)))

    total = await session.scalar(select(func.count()).select_from(Category).where(*filters)) or 0
    column = SORT_COLUMNS[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "category_id" else [ordering, Category.category_id.asc()]

    items = (
        await session.scalars(
            select(Category)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return build_page(list(items), page, page_size, total)


@router.post("", response_model=CategoryRead, status_code=201, summary="Создать категорию")
async def create_category(payload: CategoryCreate, _: StaffUser, session: SessionDep) -> Category:
    category = Category(name=payload.name, description=payload.description)
    session.add(category)
    await session.flush()
    await session.refresh(category)
    await session.commit()
    return category


@router.get("/{category_id}", response_model=CategoryRead, summary="Категория по ID")
async def get_category(category_id: int, session: SessionDep) -> Category:
    return await get_or_404(session, Category, category_id, "Категория не найдена")


@router.patch("/{category_id}", response_model=CategoryRead, summary="Изменить категорию")
async def update_category(
    category_id: int, payload: CategoryUpdate, _: StaffUser, session: SessionDep
) -> Category:
    category = await get_or_404(session, Category, category_id, "Категория не найдена")
    ensure_not_null_on_update(payload, ("name",))
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(category, field, value)
    await session.commit()
    await session.refresh(category)
    return category


@router.delete("/{category_id}", status_code=204, summary="Удалить категорию")
async def delete_category(category_id: int, _: StaffUser, session: SessionDep) -> Response:
    await get_or_404(session, Category, category_id, "Категория не найдена")
    await session.execute(delete(Category).where(Category.category_id == category_id))
    await session.commit()
    return Response(status_code=204)
