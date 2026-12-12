"""Application settings, read from environment variables (or backend/.env)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://ticket:ticket@localhost:5433/ticketdb"
    # No default on purpose: the app refuses to start without a signing secret.
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    # bcrypt work factor. 12 is a sound production default; tests lower it for speed.
    bcrypt_rounds: int = 12
    # How long a seat hold protects tickets before they are released to everyone.
    hold_seconds: int = 120
    cors_origins: str = "http://localhost:5173"
    # Optional: if both are set, an admin account is created at startup.
    admin_email: str | None = None
    admin_password: str | None = None
    admin_name: str = "Admin"


settings = Settings()