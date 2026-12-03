
import os

from flask import Flask
from config import Config
from extensions import (
    db, migrate, login_manager, csrf, mail
)

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)

    from app import models

    from app.auth.routes import auth
    from app.requests.routes import requests_bp
    from app.admin.routes import admin
    from app.integrations.callbacks import callbacks

    app.register_blueprint(auth, url_prefix="/auth")
    app.register_blueprint(requests_bp, url_prefix="/requests")
    app.register_blueprint(admin, url_prefix="/admin")
    app.register_blueprint(callbacks, url_prefix="/integrations")

    return app
