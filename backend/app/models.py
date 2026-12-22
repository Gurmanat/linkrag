from datetime import datetime

from pgvector.sqlalchemy import Vector
from pydantic import AnyHttpUrl, BaseModel, Field
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .config import settings


class Base(DeclarativeBase):
    pass


class Link(Base):
    __tablename__ = "links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    url: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Click(Base):
    __tablename__ = "clicks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("links.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    referrer: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ua_hash: Mapped[str | None] = mapped_column(String(16), nullable=True)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section: Mapped[str | None] = mapped_column(String(200), nullable=True)
    embedding = mapped_column(Vector(settings.embed_dim))
    __table_args__ = (
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class LinkIn(BaseModel):
    url: AnyHttpUrl
    alias: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{3,32}$")


class LinkOut(BaseModel):
    code: str
    url: str
    short_url: str
    created_at: datetime
    clicks: int = 0
    last_click_at: datetime | None = None


class IngestOut(BaseModel):
    doc_id: int
    source: str
    chunks: int


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    doc_id: int | None = None
    top_k: int = Field(5, ge=1, le=10)


class Citation(BaseModel):
    n: int
    doc_id: int
    source: str
    page: int | None
    section: str | None
    snippet: str


class QueryOut(BaseModel):
    answer: str
    citations: list[Citation]
