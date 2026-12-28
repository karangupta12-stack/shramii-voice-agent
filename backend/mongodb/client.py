import atexit
import os
from functools import lru_cache

from django.conf import settings
from pymongo import MongoClient


@lru_cache(maxsize=1)
def client():
    mongo = MongoClient(
        "127.0.0.1", port=27017, authSource="admin", tz_aware=True,
        username=os.environ["MONGO_INITDB_ROOT_USERNAME"],
        password=os.environ["MONGO_INITDB_ROOT_PASSWORD"],
        timeoutMS=3000, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000,
    )
    atexit.register(mongo.close)
    return mongo


def database():
    return client()[settings.MONGO_DATABASE]
