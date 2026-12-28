"""Frozen PostgreSQL 16 baseline for the two initial migrations."""
import hashlib
import json
from pathlib import Path

TABLES = [
    "customers", "technicians", "time_slots", "visits", "waiting_list",
    "schedules", "call_sessions", "call_responses", "transcript_outbox",
]
QUERIES = {
    "columns": """
        SELECT t.relname, a.attnum, a.attname, format_type(a.atttypid, a.atttypmod),
               a.attnotnull, a.attidentity, a.attgenerated, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_class t JOIN pg_attribute a ON a.attrelid=t.oid
        LEFT JOIN pg_attrdef d ON d.adrelid=t.oid AND d.adnum=a.attnum
        WHERE t.relnamespace='public'::regnamespace AND t.relname=ANY(%s)
          AND t.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY t.relname COLLATE "C", a.attnum""",
    "constraints": """
        SELECT t.relname, c.conname, pg_get_constraintdef(c.oid), c.convalidated
        FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
        WHERE t.relnamespace='public'::regnamespace AND t.relname=ANY(%s)
        ORDER BY t.relname COLLATE "C", c.conname COLLATE "C" """,
    "indexes": """
        SELECT t.relname, pg_get_indexdef(i.indexrelid), i.indisvalid, i.indisready
        FROM pg_index i JOIN pg_class t ON t.oid=i.indrelid
        WHERE t.relnamespace='public'::regnamespace AND t.relname=ANY(%s)
        ORDER BY t.relname COLLATE "C", pg_get_indexdef(i.indexrelid) COLLATE "C" """,
    "sequences": """
        SELECT t.relname, s.sequencename, s.data_type::text, s.start_value, s.min_value,
               s.max_value, s.increment_by, s.cycle, s.cache_size
        FROM pg_class t JOIN pg_sequences s
          ON pg_get_serial_sequence(t.oid::regclass::text, 'id') = 'public.' || s.sequencename
        WHERE t.relnamespace='public'::regnamespace AND t.relname=ANY(%s)
          AND t.relname <> 'call_sessions' AND s.schemaname='public'
        ORDER BY t.relname COLLATE "C" """,
}


def fingerprints(cursor):
    result = {}
    for part, query in QUERIES.items():
        names = [t for t in TABLES if t != "call_sessions"] if part == "sequences" else TABLES
        cursor.execute(query, [names])
        encoded = json.dumps(cursor.fetchall(), separators=(",", ":")).encode()
        result[part] = hashlib.sha256(encoded).hexdigest()
    return result


# Captured on revision 0002 and a verified pg_restore. PostgreSQL reprints
# array casts and parentheses in six CHECKs differently after a restore.
EXPECTED = {'columns': ['c5134a40940843af8e85cc9e6f22d5bbdb49286e8b08baed17f5bf67e722d144'],
 'constraints': ['9c361ef6eab2d4000fb3353bc06db845a48a2f1a9382a58e1ac8c200c9910af0',
                 'dc1ad279f62eb94264ddffa0d22452ade313787300fd322dfeb3981ab1b56461'],
 'indexes': ['a30160d4d5ef130a7abacd6683ed575296dce3cb54e4d9841a9af813b1d45349'],
 'sequences': ['9ea10ad0fce39d86de6fb6108cadb5038d08f2c737dfdaef82151c9fd9231a1a']}


def verify(cursor):
    for part, digest in fingerprints(cursor).items():
        if digest not in EXPECTED[part]:
            raise RuntimeError(f"Unexpected business {part}. Stop and compare with revision 0002.")


def install_or_verify(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT current_schema()")
        if cursor.fetchone()[0] != "public":
            raise RuntimeError("Expected PostgreSQL public schema.")
        cursor.execute("SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace "
                       "AND relname=ANY(%s)", [TABLES + ["alembic_version"]])
        present = {row[0] for row in cursor}
        if not present:
            cursor.execute(Path(__file__).with_name("initial.sql").read_text(encoding="utf8"))
        else:
            if present != set(TABLES + ["alembic_version"]):
                raise RuntimeError("Incomplete legacy schema. No business tables were changed.")
            cursor.execute("SELECT version_num FROM alembic_version")
            if cursor.fetchall() != [("0002",)]:
                raise RuntimeError("Only verified Alembic revision 0002 can be adopted.")
        verify(cursor)
