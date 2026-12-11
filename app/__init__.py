from pathlib import Path
from datetime import datetime, timezone

import click
from authlib.integrations.flask_client import OAuth
from flask import Flask, redirect, url_for
from flask_login import current_user
from sqlalchemy.exc import OperationalError, IntegrityError

from config import Config
from extensions import csrf, db, login_manager, mail, migrate


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    if not app.secret_key or not app.config["SQLALCHEMY_DATABASE_URI"]:
        raise RuntimeError("Set SECRET_KEY and DATABASE_URL in the project .env file.")

    project = Path(app.root_path).parent
    folder = project / app.config["UPLOAD_FOLDER"]
    folder.mkdir(parents=True, exist_ok=True)
    app.config["UPLOAD_FOLDER"] = str(folder)
    db.init_app(app)
    migrate.init_app(app, db, directory=str(project / "migrations"))
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)

    from app.models import User
    from app.auth.routes import auth
    from app.requests.routes import requests_bp
    from app.admin.routes import admin
    from app.integrations.callbacks import callbacks

    if all(app.config[k] for k in ("MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_REDIRECT_URI")):
        tenant = app.config["MS_TENANT_ID"]
        oauth = OAuth(app)
        app.extensions["requesthub_microsoft"] = oauth.register(
            "microsoft",
            client_id=app.config["MS_CLIENT_ID"],
            client_secret=app.config["MS_CLIENT_SECRET"],
            server_metadata_url=f"https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration",
            client_kwargs={"scope": "openid profile email"},
        )

    from app.portal import portal
    from app.operations import operations
    from app.services.access import allowed
    from app.recovery import register_backup
    @app.template_filter("utcstamp")
    def utcstamp(value):
        if value.tzinfo:
            value = value.astimezone(timezone.utc)
        return value.strftime("%d %b %Y %H:%M")
    app.jinja_env.filters["zip_labels"] = zip
    app.jinja_env.globals["allowed"] = allowed
    app.register_blueprint(portal)
    app.register_blueprint(operations)
    from app.finance_ops import finance
    app.register_blueprint(finance)
    from app.data_ops import data_tools
    app.register_blueprint(data_tools)
    from app.stock_ops import stock
    from app.fleet_ops import fleet
    from app.review_support import review_support
    app.register_blueprint(stock)
    app.register_blueprint(fleet)
    app.register_blueprint(review_support)
    from app.desk import desk, desk_enabled
    app.register_blueprint(desk)
    app.jinja_env.globals["desk_enabled"] = desk_enabled

    @app.template_filter("is_past")
    def is_past(value):
        instant = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return instant < datetime.now(timezone.utc)
    register_backup(app)

    app.register_blueprint(auth, url_prefix="/auth")
    app.register_blueprint(requests_bp, url_prefix="/requests")
    app.register_blueprint(admin, url_prefix="/admin")
    from app.admin_analytics import admin_analytics
    app.register_blueprint(admin_analytics)
    from app.custom_columns import custom_columns
    from app.services.custom_fields import can_edit_record, definitions, record_key, stored_values, table_data
    app.register_blueprint(custom_columns)
    from app.inventory_units import inventory_units
    app.register_blueprint(inventory_units)
    from app.event_reporting import events
    from app.event_inventory import event_inventory
    from app.event_attendance import event_attendance
    from app.event_expense_views import event_expense
    from app.venues import venues
    app.register_blueprint(events)
    app.register_blueprint(event_inventory)
    app.register_blueprint(event_attendance)
    app.register_blueprint(event_expense)
    app.register_blueprint(venues)
    app.jinja_env.globals.update(custom_table=table_data, custom_key=record_key,
                                 can_edit_custom=can_edit_record, custom_definitions=definitions,
                                 custom_values=stored_values)
    app.register_blueprint(callbacks, url_prefix="/integrations")

    @app.get("/")
    def index():
        return redirect(url_for("requests_bp.dashboard" if current_user.is_authenticated else "auth.login"))

    @app.errorhandler(OperationalError)
    def database_unavailable(error):
        db.session.rollback()
        app.logger.error("Database operation failed (%s).", type(error.orig).__name__)
        return "RequestHub could not reach its database. Contact the administrator.", 503

    @app.cli.command("create-admin")
    @click.option("--name", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_admin(name, email, password):
        """Provision a local administrator."""
        name, email = name.strip(), email.strip().lower()
        if not name or len(name) > 150 or "@" not in email or len(email) > 180:
            raise click.ClickException("Enter a name and a valid email address.")
        if len(password) < 12:
            raise click.ClickException("Use a password of at least 12 characters.")
        user = User(name=name, email=email, role="admin")
        user.set_password(password)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError as exc:
            db.session.rollback()
            raise click.ClickException("This account already exists.") from exc
        click.echo("Administrator created.")

    return app
