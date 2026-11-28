import os

from pydantic import BaseModel, SecretStr
from sqlalchemy import URL


class Settings(BaseModel):
    app_env: str
    database_url: SecretStr


def load_settings() -> Settings:
    url = os.getenv("DATABASE_URL") or URL.create(
        "postgresql+psycopg",
        username=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.getenv("DB_HOST", "localhost"),
        port=5432,
        database=os.environ["POSTGRES_DB"],
    ).render_as_string(hide_password=False)
    return Settings(app_env=os.getenv("APP_ENV", "development"), database_url=SecretStr(url))
