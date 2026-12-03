"""Local backup and non-destructive restore verification for PostgreSQL."""

import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import click
from flask import current_app
from sqlalchemy import create_engine

from extensions import db


def pg_program(name):
    path = shutil.which(name)
    if not path:
        path = (
            Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            / "PostgreSQL"
            / "18"
            / "bin"
            / (name + ".exe")
        )
    if not Path(path).is_file():
        raise click.ClickException(f"Install PostgreSQL client tools or add {name} to PATH.")
    return str(path)


def register_backup(app):
    @app.cli.command("backup-local")
    @click.option(
        "--destination",
        type=click.Path(path_type=Path),
        help="Backup directory, e.g. a protected second drive.",
    )
    @click.option(
        "--verify-restore",
        is_flag=True,
        help="Restore this backup into a new disposable database and check its revision.",
    )
    def backup_local(destination, verify_restore):
        url = db.engine.url
        if url.get_backend_name() != "postgresql":
            raise click.ClickException("PostgreSQL is required.")
        dest = (destination or Path(current_app.root_path).parent / "backups").resolve()
        uploads = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
        if dest == uploads or uploads in dest.parents:
            raise click.ClickException("Choose a destination outside the upload folder.")
        dest.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, PGPASSWORD=url.password or "")
        flags = [
            "--no-password",
            "--host",
            url.host or "localhost",
            "--port",
            str(url.port or 5432),
            "--username",
            url.username,
        ]
        with tempfile.TemporaryDirectory(dir=dest) as work:
            folder = Path(work)
            dump = folder / "database.dump"
            subprocess.run(
                [
                    pg_program("pg_dump"),
                    *flags,
                    "--dbname",
                    url.database,
                    "--format=custom",
                    "--file",
                    str(dump),
                ],
                env=env,
                check=True,
            )
            subprocess.run(
                [pg_program("pg_restore"), "--list", str(dump)], stdout=subprocess.DEVNULL, check=True
            )
            out = folder / "backup.zip"
            with ZipFile(out, "w", compression=ZIP_DEFLATED) as archive:
                archive.write(dump, "database.dump")
                if uploads.exists():
                    for entry in uploads.rglob("*"):
                        if entry.is_file() and not entry.is_symlink() and uploads in entry.resolve().parents:
                            archive.write(entry, "uploads/" + entry.relative_to(uploads).as_posix())
            with ZipFile(out) as archive:
                if archive.testzip():
                    raise click.ClickException("Archive verification failed.")
            if verify_restore:
                verify_database(url, flags, env, dump)
            final = dest / (
                "requesthub-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6] + ".zip"
            )
            out.replace(final)
            click.echo(str(final))


def verify_database(url, flags, env, dump):
    name = "requesthub_restore_test_" + uuid4().hex
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.exec_driver_sql("CREATE DATABASE " + name)
        try:
            subprocess.run(
                [
                    pg_program("pg_restore"),
                    *flags,
                    "--exit-on-error",
                    "--no-owner",
                    "--dbname",
                    name,
                    str(dump),
                ],
                env=env,
                check=True,
            )
            restored = create_engine(url.set(database=name))
            try:
                with restored.connect() as test:
                    revision = test.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                    with db.engine.connect() as live:
                        if (
                            revision
                            != live.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                        ):
                            raise click.ClickException("Restored revision differs.")
            finally:
                restored.dispose()
        finally:
            conn.exec_driver_sql("DROP DATABASE " + name)
    admin.dispose()
