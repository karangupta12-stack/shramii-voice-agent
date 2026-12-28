from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from mongodb.client import database
from mongodb.transcripts import deliver


class Command(BaseCommand):
    help = "Deliver pending transcripts, detail snapshots and decisions without repeating booking changes."

    def handle(self, *args, **options):
        try:
            count = deliver(database().transcripts)
        except PyMongoError:
            raise CommandError("MongoDB unavailable. Pending events retained.") from None
        self.stdout.write(f"Delivered {count} pending transcript events.")
