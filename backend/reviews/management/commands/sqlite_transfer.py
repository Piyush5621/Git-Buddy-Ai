"""Encrypted SQLite backup and guarded, all-or-nothing PostgreSQL import."""
import base64
from contextlib import closing
import getpass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet, InvalidToken
from django.apps import apps
from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.core.management.color import no_style
from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import override_settings

from reviews.services.credentials import unseal


def cipher(password, salt):
    key = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=128 << 20, dklen=32)
    return Fernet(base64.urlsafe_b64encode(key))


def snapshot(source):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db, closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or copy.execute("PRAGMA foreign_key_check").fetchone():
            raise CommandError("SQLite integrity check failed.")
        return copy.serialize()


def transfer_rows(source):
    target = connections["default"]
    models = list(apps.get_models(include_auto_created=True))
    allowed = {m._meta.db_table for m in models} | {"django_migrations"}
    if set(connections[source].introspection.table_names()) - allowed:
        raise CommandError("Unexpected source tables. Review before transfer.")
    with transaction.atomic():
        with target.cursor() as cur:
            tables = ", ".join(target.ops.quote_name(m._meta.db_table) for m in models)
            cur.execute("LOCK TABLE " + tables + " IN ACCESS EXCLUSIVE MODE")
        generated = {"auth.permission", "contenttypes.contenttype"}
        for model in models:
            if model._meta.label_lower not in generated and model._base_manager.exists():
                raise CommandError("Target contains existing records. Use a fresh migrated database.")
        # Only Django's post_migrate bootstrap rows can exist in a fresh target.
        for label in ("auth.Permission", "contenttypes.ContentType"):
            apps.get_model(label).objects.all().delete()
        for model in models:
            for row in model._base_manager.using(source).order_by("pk").iterator():
                row.save_base(using="default", raw=True, force_insert=True)
        with target.cursor() as cur:
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            for statement in target.ops.sequence_reset_sql(no_style(), models):
                cur.execute(statement)
        counts = {}
        for model in models:
            fields = [f.attname for f in model._meta.concrete_fields]
            rows = model._base_manager.order_by("pk").values_list(*fields)
            from itertools import zip_longest
            count = 0
            for left, right in zip_longest(rows.using(source).iterator(), rows.iterator()):
                if left != right:
                    raise CommandError(f"Row verification failed for {model._meta.label}.")
                count += 1
            counts[model._meta.label] = count
        for value in apps.get_model("reviews.UserProfile").objects.exclude(github_token="").values_list("github_token", flat=True):
            unseal(value)
        return counts


class Command(BaseCommand):
    help = "Back up configured SQLite or import that archive into an empty, migrated PostgreSQL database."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["backup", "import"])
        parser.add_argument("archive", type=Path)
        parser.add_argument("--confirm-target")
        parser.add_argument("--rehearsal", action="store_true")
        parser.add_argument("--password-stdin", action="store_true")

    def handle(self, action, archive, confirm_target, rehearsal, password_stdin, **options):
        password = sys.stdin.readline().rstrip("\r\n") if password_stdin else getpass.getpass("Backup passphrase: ")
        if len(password) < 16:
            raise CommandError("Use a backup passphrase of at least 16 characters.")
        db = connections["default"]
        if action == "backup":
            if db.vendor != "sqlite":
                raise CommandError("Backup requires the source SQLite configuration.")
            data = snapshot(Path(db.settings_dict["NAME"]).resolve())
            payload = json.dumps({"key": settings.SECRET_KEY, "sqlite": base64.b64encode(data).decode()}).encode()
            salt = os.urandom(16)
            box = cipher(password, salt)
            with archive.open("xb") as handle:
                handle.write(salt + box.encrypt(payload))
            saved = archive.read_bytes()
            if cipher(password, saved[:16]).decrypt(saved[16:]) != payload:
                raise CommandError("Archive verification failed.")
            self.stdout.write("Verified encrypted SQLite snapshot and matching runtime key.")
            return
        if db.vendor != "postgresql" or confirm_target != db.settings_dict["NAME"]:
            raise CommandError("Pass the exact PostgreSQL database name with --confirm-target.")
        if rehearsal and not confirm_target.startswith("rehearsal_"):
            raise CommandError("Rehearsal requires a dedicated rehearsal_ database.")
        executor = MigrationExecutor(db)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Apply target migrations first.")
        saved = archive.read_bytes()
        try:
            payload = json.loads(cipher(password, saved[:16]).decrypt(saved[16:]))
        except InvalidToken:
            raise CommandError("Archive authentication failed.") from None
        if not rehearsal and payload["key"] != settings.SECRET_KEY:
            raise CommandError("Target SECRET_KEY differs from backup.")
        with TemporaryDirectory() as scratch, override_settings(SECRET_KEY=payload["key"]):
            path = Path(scratch) / "copy.sqlite3"
            path.write_bytes(base64.b64decode(payload["sqlite"]))
            alias = "transfer_snapshot"
            connections.databases[alias] = {**db.settings_dict, "ENGINE":"django.db.backends.sqlite3",
                                            "NAME":str(path), "OPTIONS":{}, "CONN_MAX_AGE":0}
            try:
                call_command("migrate", database=alias, interactive=False, verbosity=0)
                counts = transfer_rows(alias)
            finally:
                connections[alias].close()
                del connections[alias]
                del connections.databases[alias]
        self.stdout.write(f"Verified {sum(counts.values())} rows across {len(counts)} tables, constraints and credentials.")
