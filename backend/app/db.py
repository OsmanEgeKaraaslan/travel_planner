from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_database(
    url: str, *, pool_size: int = 5, max_overflow: int = 20
) -> tuple[Engine, sessionmaker[Session]]:
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=3,
        connect_args={"connect_timeout": 3},
        hide_parameters=True,
    )
    return engine, sessionmaker(engine, expire_on_commit=False)
