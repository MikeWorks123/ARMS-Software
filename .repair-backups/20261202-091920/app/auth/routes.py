
from flask import (
    Blueprint, render_template, request,
    redirect, url_for, flash, session, current_app
)
from flask_login import login_user, logout_user, login_required
from app.models import User
from extensions import db

auth = Blueprint("auth", __name__)

@auth.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(
            email=email,
            is_active=True
        ).first()

        if user and user.check_password(password):
            login_user(user)
            return redirect(url_for("requests_bp.dashboard"))

        flash("Invalid login credentials.", "error")

    return render_template("login.html")


@auth.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@auth.route("/microsoft")
def microsoft_login():
    import msal

    tenant = current_app.config["MS_TENANT_ID"]

    client = msal.ConfidentialClientApplication(
        current_app.config["MS_CLIENT_ID"],
        authority=f"https://login.microsoftonline.com/{tenant}",
        client_credential=current_app.config["MS_CLIENT_SECRET"]
    )

    flow = client.initiate_auth_code_flow(
        scopes=["openid", "profile", "email"],
        redirect_uri=current_app.config["MS_REDIRECT_URI"]
    )

    session["msal_flow"] = flow

    return redirect(flow["auth_uri"])


@auth.route("/microsoft/callback")
def microsoft_callback():
    import msal

    flow = session.pop("msal_flow", None)

    if not flow:
        flash("Microsoft login session expired.", "error")
        return redirect(url_for("auth.login"))

    client = msal.ConfidentialClientApplication(
        current_app.config["MS_CLIENT_ID"],
        authority=flow["authority"],
        client_credential=current_app.config["MS_CLIENT_SECRET"]
    )

    result = client.acquire_token_by_auth_code_flow(
        flow,
        request.args
    )

    if "id_token_claims" not in result:
        flash("Microsoft authentication failed.", "error")
        return redirect(url_for("auth.login"))

    claims = result["id_token_claims"]

    # Restrict authentication to the configured company tenant.
    if claims.get("tid") != current_app.config["MS_TENANT_ID"]:
        flash("Unauthorized Microsoft tenant.", "error")
        return redirect(url_for("auth.login"))

    oid = claims.get("oid")
    email = (claims.get("preferred_username") or "").lower()

    user = User.query.filter_by(
        microsoft_oid=oid,
        is_active=True
    ).first()

    # Only match existing, pre-provisioned company users.
    if not user:
        user = User.query.filter_by(
            email=email,
            is_active=True
        ).first()

        if user and not user.microsoft_oid:
            user.microsoft_oid = oid
            db.session.commit()

    if not user:
        flash("Your account is not registered in RequestHub.", "error")
        return redirect(url_for("auth.login"))

    login_user(user)
    return redirect(url_for("requests_bp.dashboard"))
