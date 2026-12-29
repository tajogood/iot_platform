"""Stream the application tables as newline-delimited JSON from one consistent snapshot."""
import sys
from psycopg import sql
from server.ingest import connect

with connect() as db:
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    tables=db.execute("""SELECT tablename FROM pg_tables WHERE schemaname='public'
                         AND tablename!='spatial_ref_sys' ORDER BY tablename""").fetchall()
    for row in tables:
        table=row["tablename"]
        with db.cursor(name="handover") as cur:
            cur.execute(sql.SQL("""SELECT json_build_object('table',%s::text,'row',
                to_jsonb(r)-'digest')::text AS line FROM public.{} r""").format(sql.Identifier(table)),(table,))
            for entry in cur:
                sys.stdout.write(entry["line"]+"\n")
