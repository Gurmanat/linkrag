from pgvector.psycopg import register_vector
from redis import Redis
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from .config import settings
from .models import Base

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)
redis_client = Redis.from_url(settings.redis_url, decode_responses=True)


@event.listens_for(engine, "connect")
def _register_vector(conn, _):
    try:
        register_vector(conn)
    except Exception:  # extension not created yet (first init_db connection)
        pass


def get_db():
    with SessionLocal() as s:
        yield s


def init_db() -> None:
    with engine.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    engine.dispose()
    Base.metadata.create_all(engine)
