from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Publisher(Base):
    __tablename__ = "publishers"

    publisher_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    city: Mapped[str | None] = mapped_column(String(100))
    website: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Author(Base):
    __tablename__ = "authors"

    author_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(100))
    biography: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Category(Base):
    __tablename__ = "categories"

    category_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Book(Base):
    __tablename__ = "books"

    book_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(300))
    isbn: Mapped[str | None] = mapped_column(String(20), unique=True)
    publication_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, server_default="ru")
    publisher_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("publishers.publisher_id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    category_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("categories.category_id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    pages: Mapped[int | None] = mapped_column(SmallInteger)
    description: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    publisher: Mapped[Publisher] = relationship(lazy="raise")
    category: Mapped[Category] = relationship(lazy="raise")
    author_links: Mapped[list["BookAuthor"]] = relationship(
        back_populates="book",
        order_by="BookAuthor.author_order",
        lazy="raise",
        passive_deletes=True,
    )
    copies: Mapped[list["BookCopy"]] = relationship(
        back_populates="book",
        lazy="raise",
        passive_deletes=True,
    )


class BookAuthor(Base):
    __tablename__ = "book_authors"
    __table_args__ = (UniqueConstraint("book_id", "author_order", name="book_authors_order_uq"),)

    book_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("books.book_id", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    )
    author_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("authors.author_id", ondelete="RESTRICT", onupdate="CASCADE"),
        primary_key=True,
    )
    author_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")

    book: Mapped[Book] = relationship(back_populates="author_links", lazy="raise")
    author: Mapped[Author] = relationship(lazy="raise")


class BookCopy(Base):
    __tablename__ = "book_copies"

    copy_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    book_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("books.book_id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    inventory_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    barcode: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    shelf_location: Mapped[str | None] = mapped_column(String(100))
    copy_condition: Mapped[str] = mapped_column(String(20), nullable=False, server_default="good")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="available")
    acquired_at: Mapped[date] = mapped_column(Date, nullable=False, server_default=func.current_date())
    replacement_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    book: Mapped[Book] = relationship(back_populates="copies", lazy="raise")
