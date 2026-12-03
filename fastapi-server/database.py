import os
import logging
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    DATABASE_URL = "sqlite:///./deadly_truth.db"

# Railway pode fornecer postgres://, ajustar para SQLAlchemy
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)

connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    
    # Migrações de tabela de usuários
    try:
        inspector = inspect(engine)
        users_exists = 'users' in inspector.get_table_names()
        if users_exists:
            columns = [col['name'] for col in inspector.get_columns('users')]
            
            if 'nickname' not in columns:
                logger.info("Adicionando coluna 'nickname' à tabela 'users'")
                with engine.connect() as conn:
                    if DATABASE_URL.startswith('sqlite'):
                        conn.execute(text("ALTER TABLE users ADD COLUMN nickname VARCHAR(50)"))
                    else:
                        conn.execute(text("ALTER TABLE users ADD COLUMN nickname VARCHAR(50)"))
                    conn.commit()
                logger.info("Coluna 'nickname' adicionada com sucesso")
    except Exception as e:
        logger.warning("Erro ao verificar/adicionar coluna nickname: %s", e)
