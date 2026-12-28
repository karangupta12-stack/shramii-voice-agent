"""Start a persistent, isolated local dashboard demo. Never reset an existing run."""
import argparse
import os
import re

import django
from django.core.management import call_command
from django.db import connection


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name", nargs="?", default="dashboard")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9_]{1,24}", args.name):
        parser.error("Use a short lowercase demo name.")
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    django.setup()
    from psycopg import sql
    from django.conf import settings

    name = "shramii_demo_" + args.name
    if name in (settings.MONGO_DATABASE, connection.settings_dict["NAME"]):
        parser.error("Demo database must differ from development.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_database WHERE datname=%s", [name])
        if not cursor.fetchone():
            cursor.execute("SET statement_timeout = 30000")
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    connection.close()
    connection.settings_dict["NAME"] = name
    settings.MONGO_DATABASE = name
    call_command("migrate", interactive=False, verbosity=0)
    call_command("seed_data")
    call_command("runserver", f"127.0.0.1:{args.port}", use_reloader=False)


if __name__ == "__main__":
    main()
