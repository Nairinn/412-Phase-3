"""Generate reproducible synthetic demonstration records, never overwrite data."""
import argparse
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import psycopg
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')
DEMO_PASSWORD = 'CampusDemo123!'


def seed(connection, start=None):
    start = start or (datetime.now(ZoneInfo('America/Phoenix')).date() + timedelta(days=1))
    with connection.transaction():
        occupied = connection.execute('''SELECT
            (SELECT count(*) FROM app_user)+(SELECT count(*) FROM building)+
            (SELECT count(*) FROM room)+(SELECT count(*) FROM availability)+
            (SELECT count(*) FROM reservation)+(SELECT count(*) FROM waitlist) AS n''').fetchone()['n']
        if occupied:
            raise RuntimeError('Seed refused: database is not empty. Use a new database to preserve existing work.')
        hashed = generate_password_hash(DEMO_PASSWORD)
        people = [('Maya Patel','student@campus.example','STUDENT'),
                  ('Jordan Reyes','jordan@campus.example','STUDENT'),
                  ('Aiden Nguyen','aiden@campus.example','STUDENT'),
                  ('Sofia Ramirez','sofia@campus.example','STUDENT'),
                  ('Ethan Brooks','ethan@campus.example','STUDENT'),
                  ('Priya Shah','priya@campus.example','STUDENT'),
                  ('Lucas Kim','lucas@campus.example','STUDENT'),
                  ('Olivia Chen','olivia@campus.example','STUDENT'),
                  ('Linda Hayes','staff@campus.example','STAFF'),
                  ('Marcus Webb','marcus@campus.example','STAFF'),
                  ('Lena Torres','lena@campus.example','STAFF'),
                  ('David Okafor','david@campus.example','STAFF'),
                  ('Alex Morgan','officer@campus.example','RESOURCE_OFFICER'),
                  ('Sam Rivera','sam@campus.example','RESOURCE_OFFICER')]
        users = []
        for name,email,role in people:
            users.append(connection.execute('''INSERT INTO app_user(name,email,password_hash,role)
                VALUES (%s,%s,%s,%s) RETURNING user_id''',(name,email,hashed,role)).fetchone()['user_id'])
        buildings = [('Engineering Center','ENG','100 Campus Way'),
                     ('Hayden Library','LIB','200 Campus Way'),
                     ('Student Union','UNION','300 Campus Way'),
                     ('Science Hall','SCI','400 Campus Way'),
                     ('Innovation Hub','HUB','500 Campus Way')]
        rooms = []
        for name,code,address in buildings:
            bid = connection.execute('''INSERT INTO building(building_name,building_code,address)
                VALUES (%s,%s,%s) RETURNING building_id''',(name,code,address)).fetchone()['building_id']
            for number,capacity,kind in [('101',6,'Study Room'),('210',30,'Classroom'),
                                         ('215',12,'Collaboration Room'),('318',24,'Computer Lab')]:
                rid = connection.execute('''INSERT INTO room(building_id,room_number,capacity,room_type)
                    VALUES (%s,%s,%s,%s) RETURNING room_id''',(bid,number,capacity,kind)).fetchone()['room_id']
                rooms.append(rid)
        slots = []
        for day in range(7):
            for rid in rooms:
                for begin,end in [('09:00','10:30'),('10:30','12:00'),('13:00','14:30')]:
                    slots.append(connection.execute('''INSERT INTO availability(room_id,date,start_time,end_time)
                        VALUES (%s,%s,%s,%s) RETURNING availability_id''',
                        (rid,start+timedelta(days=day),begin,end)).fetchone()['availability_id'])
        # Tomorrow offers a reserved slot with a queue, available slots, and one closed slot.
        purposes = ['CSE 412 project meeting','Calculus study session','Physics homework group',
                    'Thesis writing','Club planning meeting','Guest lecture','Research seminar',
                    'Department meeting','Quiet study','Design review','Team presentation','Exam preparation']
        for i,purpose in enumerate(purposes):
            uid = users[0] if i == 0 else users[(i % 7)+1]
            connection.execute('''INSERT INTO reservation(user_id,availability_id,purpose)
                VALUES (%s,%s,%s)''',(uid,slots[i*3],purpose))
            connection.execute("UPDATE availability SET status='RESERVED' WHERE availability_id=%s",(slots[i*3],))
        connection.execute("INSERT INTO reservation(user_id,availability_id,status,purpose) VALUES (%s,%s,'CANCELED','Previous meeting')",(users[0],slots[2]))
        for uid,sid in [(users[1],slots[0]),(users[2],slots[0]),(users[0],slots[3]),(users[4],slots[6]),(users[5],slots[9])]:
            connection.execute('INSERT INTO waitlist(user_id,availability_id) VALUES (%s,%s)',(uid,sid))
        connection.execute("UPDATE availability SET status='UNAVAILABLE' WHERE availability_id=%s",(slots[5],))
    return start


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start-date',type=date.fromisoformat,help='First slot date; default tomorrow in Phoenix')
    args=parser.parse_args()
    with psycopg.connect(os.getenv('DATABASE_URL','postgresql:///campus_room_phase3'),row_factory=dict_row,autocommit=True) as conn:
        day=seed(conn,args.start_date)
    print(f'Demo seeded: 14 users, 5 buildings, 20 rooms, 420 slots starting {day}, 13 reservations, 5 waitlist entries.')
    print('Demo password: '+DEMO_PASSWORD)
