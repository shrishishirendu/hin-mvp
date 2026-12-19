from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import config, main
from app.models import Role, User


def test_platform_database_url_uses_psycopg(monkeypatch):
    monkeypatch.delenv("HIN_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host:5432/db")
    assert config._database_url() == "postgresql+psycopg://u:p@host:5432/db"
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db")
    assert config._database_url() == "postgresql+psycopg://u:p@host/db"
    monkeypatch.setenv("HIN_DATABASE_URL", "sqlite:///x.db")
    assert config._database_url() == "sqlite:///x.db"


def test_bootstrap_admin_created_once(engine, monkeypatch):
    s = config.Settings(bootstrap_admin_email="Ops@hin.test", bootstrap_admin_password="a-long-enough-password")
    monkeypatch.setattr(main, "settings", s)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    main.init_db(bind=engine, seed=False)
    main.init_db(bind=engine, seed=False)
    with sessionmaker(bind=engine)() as db:
        admins = db.scalars(select(User).where(User.email == "ops@hin.test")).all()
    assert len(admins) == 1 and admins[0].role == Role.admin
