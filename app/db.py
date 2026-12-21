from contextlib import contextmanager

from sqlalchemy import Engine, MetaData, create_engine, text

metadata = MetaData()


def database(url: str) -> Engine:
    options = {"timeout": 12, "check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=options, pool_pre_ping=True, hide_parameters=True)
    metadata.create_all(engine)
    return engine


@contextmanager
def transaction(engine: Engine, scope: str):
    with engine.begin() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        elif conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": scope})
        yield conn
