from datetime import date

from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from bookings.services import seed_postgres
from core.dates import tomorrow
from mongodb.client import database
from mongodb.documents import prepare_collections, seed_examples


class Command(BaseCommand):
    help = "Seed fictional bookings for a date, defaulting to tomorrow in India."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat, metavar="YYYY-MM-DD")

    def handle(self, *args, **options):
        day = options["date"] or tomorrow()
        visit_id = seed_postgres(day)
        try:
            db = database()
            demo = db.client[db.name + "_demo"]
            prepare_collections(db)
            prepare_collections(demo)
            seed_examples(demo, visit_id)
        except PyMongoError:
            raise CommandError(f"SQL committed. Retry seed_data --date {day} after MongoDB recovery.") from None
        self.stdout.write(f"Demo ready for {day}. MongoDB example visit_id={visit_id}.")
