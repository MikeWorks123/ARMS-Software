import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def database_uri(value):
    # SQLAlchemy 2.1 defaults to psycopg 3. This project ships psycopg2.
    for prefix in ("postgresql://", "postgres://"):
        if value.startswith(prefix):
            return "postgresql+psycopg2://" + value[len(prefix):]
    return value


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")
    VENUE_PAYMENT_KEY = os.getenv("VENUE_PAYMENT_KEY")
    SQLALCHEMY_DATABASE_URI = database_uri(os.getenv("DATABASE_URL", ""))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER") or "uploads"
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH", 10485760))
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"

    MS_TENANT_ID = os.getenv("MS_TENANT_ID")
    MS_CLIENT_ID = os.getenv("MS_CLIENT_ID")
    MS_CLIENT_SECRET = os.getenv("MS_CLIENT_SECRET")
    MS_REDIRECT_URI = os.getenv("MS_REDIRECT_URI")
    POWER_AUTOMATE_URL = os.getenv("POWER_AUTOMATE_URL")
    POWER_AUTOMATE_CALLBACK_SECRET = os.getenv("POWER_AUTOMATE_CALLBACK_SECRET")

    MAIL_SERVER = os.getenv("MAIL_SERVER")
    MAIL_PORT = int(os.getenv("MAIL_PORT", 587))
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")
