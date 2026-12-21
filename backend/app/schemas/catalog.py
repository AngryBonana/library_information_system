from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.schemas.common import InputModel, ReadModel

WEBSITE_PATTERN = r"^https?://[^\s]+$"
ISBN_PATTERN = r"^[0-9Xx -]{10,20}$"
LANGUAGE_PATTERN = r"^[a-z]{2,3}$"

CopyCondition = Literal["new", "good", "worn", "damaged"]

AuthorId = Annotated[int, Field(gt=0)]


def _unique_author_ids(value: list[int] | None) -> list[int] | None:
    if value is not None and len(set(value)) != len(value):
        raise ValueError("author_ids не должен содержать повторяющиеся идентификаторы")
    return value


# ---------------------------------------------------------------------------
# Издательства
# ---------------------------------------------------------------------------


class PublisherCreate(InputModel):
    name: str = Field(min_length=1, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=255, pattern=WEBSITE_PATTERN)

    @field_validator("website", mode="before")
    @classmethod
    def empty_website_to_none(cls, value: object) -> object:
        return None if value == "" else value


class PublisherUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=255, pattern=WEBSITE_PATTERN)

    @field_validator("website", mode="before")
    @classmethod
    def empty_website_to_none(cls, value: object) -> object:
        return None if value == "" else value


class PublisherRead(ReadModel):
    publisher_id: int
    name: str
    city: str | None
    website: str | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Авторы
# ---------------------------------------------------------------------------


class AuthorCreate(InputModel):
    last_name: str = Field(min_length=1, max_length=100)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    biography: str | None = None


class AuthorUpdate(InputModel):
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    biography: str | None = None


class AuthorRead(ReadModel):
    author_id: int
    last_name: str
    first_name: str
    middle_name: str | None
    country: str | None
    biography: str | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Категории
# ---------------------------------------------------------------------------


class CategoryCreate(InputModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None


class CategoryUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None


class CategoryRead(ReadModel):
    category_id: int
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Книги
# ---------------------------------------------------------------------------


class BookCreate(InputModel):
    title: str = Field(min_length=1, max_length=300)
    subtitle: str | None = Field(default=None, max_length=300)
    isbn: str | None = Field(default=None, max_length=20, pattern=ISBN_PATTERN)
    publication_year: int = Field(ge=1400, le=2100)
    language_code: str = Field(default="ru", pattern=LANGUAGE_PATTERN)
    publisher_id: int = Field(gt=0)
    category_id: int = Field(gt=0)
    pages: int | None = Field(default=None, ge=1, le=20000)
    description: str | None = None
    author_ids: list[AuthorId] = Field(min_length=1, max_length=20)

    @field_validator("isbn", "subtitle", mode="before")
    @classmethod
    def empty_optional_to_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("author_ids")
    @classmethod
    def check_unique_authors(cls, value: list[int]) -> list[int]:
        return _unique_author_ids(value) or value


class BookUpdate(InputModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    subtitle: str | None = Field(default=None, max_length=300)
    isbn: str | None = Field(default=None, max_length=20, pattern=ISBN_PATTERN)
    publication_year: int | None = Field(default=None, ge=1400, le=2100)
    language_code: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    publisher_id: int | None = Field(default=None, gt=0)
    category_id: int | None = Field(default=None, gt=0)
    pages: int | None = Field(default=None, ge=1, le=20000)
    description: str | None = None
    author_ids: list[AuthorId] | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("isbn", "subtitle", mode="before")
    @classmethod
    def empty_optional_to_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("author_ids")
    @classmethod
    def check_unique_authors(cls, value: list[int] | None) -> list[int] | None:
        return _unique_author_ids(value)


class AuthorBrief(ReadModel):
    author_id: int
    last_name: str
    first_name: str
    middle_name: str | None


class PublisherBrief(ReadModel):
    publisher_id: int
    name: str


class CategoryBrief(ReadModel):
    category_id: int
    name: str


class BookRead(ReadModel):
    book_id: int
    title: str
    subtitle: str | None
    isbn: str | None
    publication_year: int
    language_code: str
    publisher: PublisherBrief
    category: CategoryBrief
    authors: list[AuthorBrief]
    pages: int | None
    description: str | None
    added_at: datetime
    updated_at: datetime
    copies_total: int
    copies_available: int


# ---------------------------------------------------------------------------
# Экземпляры
# ---------------------------------------------------------------------------


class BookCopyCreate(InputModel):
    inventory_number: str = Field(min_length=1, max_length=30)
    barcode: str = Field(min_length=1, max_length=50)
    shelf_location: str | None = Field(default=None, max_length=100)
    copy_condition: CopyCondition = "good"
    acquired_at: date | None = None
    replacement_price: Decimal = Field(default=Decimal("0"), ge=0, max_digits=10, decimal_places=2)


class BookCopyUpdate(InputModel):
    inventory_number: str | None = Field(default=None, min_length=1, max_length=30)
    barcode: str | None = Field(default=None, min_length=1, max_length=50)
    shelf_location: str | None = Field(default=None, max_length=100)
    copy_condition: CopyCondition | None = None
    acquired_at: date | None = None
    replacement_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)


class BookCopyRead(ReadModel):
    copy_id: int
    book_id: int
    book_title: str
    inventory_number: str
    barcode: str
    shelf_location: str | None
    copy_condition: str
    status: str
    acquired_at: date
    replacement_price: Decimal
    created_at: datetime
    updated_at: datetime
