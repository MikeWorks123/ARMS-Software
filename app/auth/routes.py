from authlib.common.errors import AuthlibBaseError
from joserfc.errors import JoseError
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from requests.exceptions import RequestException
from sqlalchemy import func, update

from app.models import User
from extensions import db

auth = Blueprint("auth", __name__)


def signed_in(user):
    session.clear()
    login_user(user)
    return redirect(url_for("requests_bp.dashboard"))


@auth.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("requests_bp.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter(func.lower(User.email) == email, User.is_active.is_(True)).one_or_none()
        if user and user.check_password(request.form.get("password", "")):
            return signed_in(user)
        flash("Invalid login credentials.", "error")
    return render_template("login.html", microsoft_enabled="requesthub_microsoft" in current_app.extensions)


@auth.post("/logout")
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for("auth.login"))


@auth.get("/microsoft")
def microsoft_login():
    client = current_app.extensions.get("requesthub_microsoft")
    if client:
        try:
            return client.authorize_redirect(current_app.config["MS_REDIRECT_URI"])
        except (AuthlibBaseError, JoseError, RequestException, ValueError):
            pass
    flash("Microsoft sign-in is unavailable. Use your company email and password.", "error")
    return redirect(url_for("auth.login"))


@auth.get("/microsoft/callback")
def microsoft_callback():
    client = current_app.extensions.get("requesthub_microsoft")
    if client:
        try:
            claims = client.authorize_access_token().get("userinfo") or {}
        except (AuthlibBaseError, JoseError, RequestException, ValueError):
            claims = {}
        oid = claims.get("oid")
        if oid and claims.get("tid") == current_app.config["MS_TENANT_ID"]:
            user = User.query.filter_by(microsoft_oid=oid, is_active=True).one_or_none()
            if user is None:
                email = (claims.get("preferred_username") or claims.get("email") or "").strip().lower()
                if email:
                    # Bind a provisioned account once, including concurrent first logins.
                    result = db.session.execute(update(User).where(
                        func.lower(User.email) == email, User.is_active.is_(True),
                        User.microsoft_oid.is_(None),
                    ).values(microsoft_oid=oid))
                    if result.rowcount == 1:
                        db.session.commit()
                        user = User.query.filter_by(microsoft_oid=oid, is_active=True).one_or_none()
                    else:
                        db.session.rollback()
            if user:
                return signed_in(user)
    flash("Microsoft sign-in failed. Use an active, registered company account.", "error")
    return redirect(url_for("auth.login"))
