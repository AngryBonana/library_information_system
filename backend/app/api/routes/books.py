from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.api.deps import SessionDep, StaffUser
from app.core.errors import ApiError
from app.models.catalog import (
    Author,
    Book,
    BookAuthor,
    BookCopy,
    Category,
    Publisher,
)
from app.schemas.catalog import (
    AuthorBrief,
    BookCreate,
    BookRead,
    BookUpdate,
    CategoryBrief,
    PublisherBrief,
)
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern

router = APIRouter(prefix="/books", tags=["Каталог: книги"])

SORT_COLUMNS = {
    "book_id": Book.book_id,
    "title": Book.title,
    "publication_year": Book.publication_year,
    "added_at": Book.added_at,
}

_EAGER_OPTIONS = (
    joinedload(Book.publisher),
    joinedload(Book.category),
    selectinload(Book.author_links).joinedload(BookAuthor.author),
)


def _copies_total_subquery():
    return (
        select(func.count(BookCopy.copy_id))
        .where(BookCopy.book_id == Book.book_id)
        .correlate(Book)
        .scalar_subquery()
    )


def _copies_available_subquery():
    return (
        select(func.count(BookCopy.copy_id))
        .where(BookCopy.book_id == Book.book_id, BookCopy.status == "available")
        .correlate(Book)
        .scalar_subquery()
    )


def _book_select():
    return select(
        Book,
        _copies_total_subquery().label("copies_total"),
        _copies_available_subquery().label("copies_available"),
    ).options(*_EAGER_OPTIONS)


def _to_read(book: Book, copies_total: int, copies_available: int) -> BookRead:
    return BookRead(
        book_id=book.book_id,
        title=book.title,
        subtitle=book.subtitle,
        isbn=book.isbn,
        publication_year=book.publication_year,
        language_code=book.language_code,
        publisher=PublisherBrief.model_validate(book.publisher),
        category=CategoryBrief.model_validate(book.category),
        authors=[AuthorBrief.model_validate(link.author) for link in book.author_links],
        pages=book.pages,
        description=book.description,
        added_at=book.added_at,
        updated_at=book.updated_at,
        copies_total=int(copies_total or 0),
        copies_available=int(copies_available or 0),
    )


async def _load_book(session: SessionDep, book_id: int) -> BookRead:
    stmt = _book_select().where(Book.book_id == book_id).execution_options(populate_existing=True)
    row = (await session.execute(stmt)).unique().one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Книга не найдена")
    book, copies_total, copies_available = row
    return _to_read(book, copies_total, copies_available)


async def _validate_book_references(
    session: SessionDep, publisher_id: int, category_id: int, author_ids: list[int]
) -> None:
    if await session.get(Publisher, publisher_id) is None:
        raise ApiError(
            422,
            "reference_not_found",
            "Издательство не найдено",
            details={"field": "publisher_id", "value": publisher_id},
        )
    if await session.get(Category, category_id) is None:
        raise ApiError(
            422,
            "reference_not_found",
            "Категория не найдена",
            details={"field": "category_id", "value": category_id},
        )
    existing = set(
        (await session.scalars(select(Author.author_id).where(Author.author_id.in_(author_ids)))).all()
    )
    missing = [author_id for author_id in author_ids if author_id not in existing]
    if missing:
        raise ApiError(
            422,
            "reference_not_found",
            "Один или несколько авторов не найдены",
            details={"field": "author_ids", "missing": missing},
        )


@router.get("", response_model=Page[BookRead], summary="Каталог книг с фильтрами и пагинацией")
async def list_books(
    session: SessionDep,
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Поиск по названию, подзаголовку или ISBN",
    ),
    author_id: int | None = Query(default=None, gt=0),
    category_id: int | None = Query(default=None, gt=0),
    publisher_id: int | None = Query(default=None, gt=0),
    year_from: int | None = Query(default=None, ge=1400, le=2100),
    year_to: int | None = Query(default=None, ge=1400, le=2100),
    available: bool | None = Query(default=None, description="true — есть свободные экземпляры, false — нет"),
    sort: Literal["book_id", "title", "publication_year", "added_at"] = "added_at",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[BookRead]:
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ApiError(
            422,
            "validation_error",
            "year_from не может быть больше year_to",
            details={"field": "year_from"},
        )

    filters = []
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(Book.title, pattern),
                ilike_ci(Book.subtitle, pattern),
                ilike_ci(Book.isbn, pattern),
            )
        )
    if author_id is not None:
        filters.append(Book.book_id.in_(select(BookAuthor.book_id).where(BookAuthor.author_id == author_id)))
    if category_id is not None:
        filters.append(Book.category_id == category_id)
    if publisher_id is not None:
        filters.append(Book.publisher_id == publisher_id)
    if year_from is not None:
        filters.append(Book.publication_year >= year_from)
    if year_to is not None:
        filters.append(Book.publication_year <= year_to)
    if available is not None:
        available_copy = exists(
            select(BookCopy.copy_id).where(
                BookCopy.book_id == Book.book_id,
                BookCopy.status == "available",
            )
        )
        filters.append(available_copy if available else ~available_copy)

    total = await session.scalar(select(func.count(Book.book_id)).where(*filters)) or 0

    column = SORT_COLUMNS[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "book_id" else [ordering, Book.book_id.asc()]

    rows = (
        (
            await session.execute(
                _book_select()
                .where(*filters)
                .order_by(*order_by)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .unique()
        .all()
    )
    items = [_to_read(book, copies_total, copies_available) for book, copies_total, copies_available in rows]
    return build_page(items, page, page_size, total)


@router.post("", response_model=BookRead, status_code=201, summary="Создать книгу с авторами")
async def create_book(payload: BookCreate, _: StaffUser, session: SessionDep) -> BookRead:
    await _validate_book_references(session, payload.publisher_id, payload.category_id, payload.author_ids)

    book = Book(
        title=payload.title,
        subtitle=payload.subtitle,
        isbn=payload.isbn,
        publication_year=payload.publication_year,
        language_code=payload.language_code,
        publisher_id=payload.publisher_id,
        category_id=payload.category_id,
        pages=payload.pages,
        description=payload.description,
    )
    session.add(book)
    await session.flush()

    for order, author_id in enumerate(payload.author_ids, start=1):
        session.add(BookAuthor(book_id=book.book_id, author_id=author_id, author_order=order))

    await session.commit()
    return await _load_book(session, book.book_id)


@router.get("/{book_id}", response_model=BookRead, summary="Книга по ID")
async def get_book(book_id: int, session: SessionDep) -> BookRead:
    return await _load_book(session, book_id)


@router.patch("/{book_id}", response_model=BookRead, summary="Изменить книгу и/или её авторов")
async def update_book(book_id: int, payload: BookUpdate, _: StaffUser, session: SessionDep) -> BookRead:
    book = await get_or_404(session, Book, book_id, "Книга не найдена")
    ensure_not_null_on_update(
        payload,
        ("title", "publication_year", "language_code", "publisher_id", "category_id"),
    )
    if "author_ids" in payload.model_fields_set and payload.author_ids is None:
        raise ApiError(
            422,
            "validation_error",
            "Поле author_ids не может быть null",
            details={"field": "author_ids"},
        )

    data = payload.model_dump(exclude_unset=True)
    author_ids = data.pop("author_ids", None)

    publisher_id = data.get("publisher_id", book.publisher_id)
    category_id = data.get("category_id", book.category_id)
    if "publisher_id" in data or "category_id" in data or author_ids is not None:
        if author_ids is not None:
            await _validate_book_references(session, publisher_id, category_id, author_ids)
        else:
            await _validate_book_references(session, publisher_id, category_id, [])

    for field, value in data.items():
        setattr(book, field, value)

    if author_ids is not None:
        await session.execute(delete(BookAuthor).where(BookAuthor.book_id == book_id))
        for order, author_id in enumerate(author_ids, start=1):
            session.add(BookAuthor(book_id=book_id, author_id=author_id, author_order=order))

    await session.commit()
    return await _load_book(session, book_id)


@router.delete("/{book_id}", status_code=204, summary="Удалить книгу без экземпляров и истории")
async def delete_book(book_id: int, _: StaffUser, session: SessionDep) -> Response:
    await get_or_404(session, Book, book_id, "Книга не найдена")
    await session.execute(delete(Book).where(Book.book_id == book_id))
    await session.commit()
    return Response(status_code=204)
