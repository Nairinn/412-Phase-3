"""Initialize an EMPTY Phase 3 database; existing populated tables are left alone."""
import os
from pathlib import Path
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from dotenv import load_dotenv
from seed import seed

ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT/'.env')
url=os.getenv('DATABASE_URL','postgresql:///campus_room_phase3')
settings=conninfo_to_dict(url)
name=settings.get('dbname','campus_room_phase3')
if name in ('postgres','template0','template1'):
    raise SystemExit('Choose a dedicated project database in DATABASE_URL.')
try:
    conn=psycopg.connect(url,autocommit=True,row_factory=dict_row)
except psycopg.OperationalError as original_error:
    admin_settings={**settings,'dbname':'postgres'}
    with psycopg.connect(make_conninfo(**admin_settings),autocommit=True) as admin:
        exists=admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone()
        if exists:
            raise original_error
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    conn=psycopg.connect(url,autocommit=True,row_factory=dict_row)
with conn:
    count=conn.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'").fetchone()['n']
    if count==0:
        conn.execute((ROOT/'database/schema.sql').read_text())
        seed(conn)
        print('Created schema and synthetic demo data in '+name)
    else:
        print('Database already has tables; no schema or data changes were made.')
        print('If these are the empty six Phase 2 tables, run: python database/seed.py')
