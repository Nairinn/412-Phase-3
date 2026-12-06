"""Integration tests use real PostgreSQL, never the demo or Phase 2 database."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from zoneinfo import ZoneInfo
import psycopg
from psycopg.rows import dict_row
import pytest
from backend.app import create_app
from database.seed import seed, DEMO_PASSWORD

ROOT = Path(__file__).resolve().parents[1]
URL = os.getenv('TEST_DATABASE_URL', 'postgresql:///campus_room_phase3_test')

@pytest.fixture(scope='session')
def test_db():
    with psycopg.connect(URL, autocommit=True, row_factory=dict_row) as c:
        name = c.execute('SELECT current_database() AS name').fetchone()['name']
        if not name.endswith('_test'):
            raise RuntimeError('Tests require a database whose name ends in _test.')
        c.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public;')
        c.execute((ROOT/'database/schema.sql').read_text())
    return URL

@pytest.fixture()
def app(test_db):
    with psycopg.connect(test_db, autocommit=True, row_factory=dict_row) as c:
        c.execute('TRUNCATE waitlist,reservation,availability,room,building,app_user RESTART IDENTITY CASCADE')
        seed(c)
    return create_app({'TESTING':True,'DATABASE_URL':test_db,'SECRET_KEY':'integration-test-secret'})


def logged(app,email='student@campus.example'):
    client=app.test_client()
    token=client.get('/api/session').json['csrf_token']
    result=client.post('/api/login',json={'email':email,'password':DEMO_PASSWORD},headers={'X-CSRF-Token':token})
    assert result.status_code==200,result.json
    return client,{'X-CSRF-Token':result.json['csrf_token']}


def row(sql,args=()):
    with psycopg.connect(URL,autocommit=True,row_factory=dict_row) as c:
        return c.execute(sql,args).fetchone()


def test_login_registration_and_csrf(app):
    c=app.test_client()
    assert c.get('/api/catalog').status_code==401
    assert c.post('/api/login',json={}).status_code==403
    token=c.get('/api/session').json['csrf_token']
    h={'X-CSRF-Token':token}
    assert c.post('/api/login',json={'email':'student@campus.example','password':'wrongpass'},headers=h).status_code==401
    reg=c.post('/api/register',json={'name':'New Student','email':'new@campus.example','password':'ExamplePass123!','role':'STAFF'},headers=h)
    assert reg.status_code==201
    assert reg.json['user']['role']=='STUDENT'
    stored=row('SELECT password_hash FROM app_user WHERE email=%s',('new@campus.example',))['password_hash']
    assert stored!='ExamplePass123!' and stored.startswith('scrypt:')
    h={'X-CSRF-Token':reg.json['csrf_token']}
    assert c.post('/api/register',json={'name':'Duplicate','email':'NEW@campus.example','password':'ExamplePass123!'},headers=h).status_code==409
    assert c.post('/api/logout',json={},headers=h).status_code==200
    assert c.get('/api/reservations').status_code==401


def test_query_filters_and_privacy(app):
    c,h=logged(app)
    day=(datetime.now(ZoneInfo('America/Phoenix')).date()+timedelta(days=1)).isoformat()
    slots=c.get('/api/slots',query_string={'date':day,'building_id':1,'capacity':12}).json
    assert len(slots)==9 and all(s['capacity']>=12 and s['building_code']=='ENG' for s in slots)
    assert all(r['user_id']==1 for r in c.get('/api/reservations?all=1').json)
    assert c.get('/api/slots?date=bad').status_code==400
    assert c.get('/api/slots?capacity=bad').status_code==400


def test_booking_edit_cancel_atomic(app):
    c,h=logged(app)
    result=c.post('/api/reservations',json={'availability_id':2,'purpose':'Project meeting'},headers=h)
    assert result.status_code==201
    bid=result.json['reservation_id']
    assert row('SELECT status FROM availability WHERE availability_id=2')['status']=='RESERVED'
    assert c.patch(f'/api/reservations/{bid}',json={'purpose':'Updated project meeting'},headers=h).status_code==200
    assert row('SELECT purpose FROM reservation WHERE reservation_id=%s',(bid,))['purpose']=='Updated project meeting'
    assert c.post(f'/api/reservations/{bid}/cancel',json={},headers=h).status_code==200
    assert row('SELECT status FROM availability WHERE availability_id=2')['status']=='AVAILABLE'
    assert row('SELECT status FROM reservation WHERE reservation_id=%s',(bid,))['status']=='CANCELED'
    assert c.patch(f'/api/reservations/{bid}',json={'purpose':'No'},headers=h).status_code==409
    assert c.post(f'/api/reservations/{bid}/cancel',json={},headers=h).status_code==409


def test_ownership_and_staff_permissions(app):
    c,h=logged(app,'jordan@campus.example')
    assert c.post('/api/reservations/1/cancel',json={},headers=h).status_code==403
    assert c.patch('/api/reservations/1',json={'purpose':'Intrusion'},headers=h).status_code==403
    assert c.delete('/api/waitlist/3',headers=h).status_code==403
    assert c.post('/api/rooms',json={'building_id':1,'room_number':'999','capacity':5,'room_type':'Study'},headers=h).status_code==403
    assert c.get('/api/stats').status_code==403


def test_waitlist_join_delete_and_duplicates(app):
    c,h=logged(app)
    assert c.post('/api/waitlist',json={'availability_id':1},headers=h).status_code==409
    assert c.post('/api/waitlist',json={'availability_id':2},headers=h).status_code==409
    r=c.post('/api/waitlist',json={'availability_id':7},headers=h)
    assert r.status_code==201
    entry=r.json['waitlist_id']
    assert c.post('/api/waitlist',json={'availability_id':7},headers=h).status_code==409
    assert any(w['waitlist_id']==entry and w['position']==2 for w in c.get('/api/waitlist').json)
    assert c.delete(f'/api/waitlist/{entry}',headers=h).status_code==200
    assert row('SELECT count(*) AS n FROM waitlist WHERE waitlist_id=%s',(entry,))['n']==0


def test_cancel_promotes_fifo(app):
    c,h=logged(app)
    result=c.post('/api/reservations/1/cancel',json={},headers=h)
    assert result.status_code==200 and result.json['promoted']
    active=row("SELECT * FROM reservation WHERE availability_id=1 AND status='CONFIRMED'")
    assert active['user_id']==2
    assert row('SELECT status FROM availability WHERE availability_id=1')['status']=='RESERVED'
    assert row('SELECT user_id FROM waitlist WHERE availability_id=1 ORDER BY joined_at,waitlist_id')['user_id']==3
    assert row('SELECT count(*) AS n FROM waitlist WHERE availability_id=1')['n']==1


def test_competing_bookings(app):
    first,h1=logged(app)
    second,h2=logged(app,'jordan@campus.example')
    barrier=Barrier(2)
    def book(pair):
        client,headers=pair
        barrier.wait(timeout=5)
        return client.post('/api/reservations',json={'availability_id':2},headers=headers).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(book,[(first,h1),(second,h2)]))
    assert sorted(results)==[201,409]
    assert row("SELECT count(*) AS n FROM reservation WHERE availability_id=2 AND status='CONFIRMED'")['n']==1


def test_staff_room_crud_and_slot_overlap(app):
    c,h=logged(app,'staff@campus.example')
    room=c.post('/api/rooms',json={'building_id':1,'room_number':'TEST','capacity':4,'room_type':'Study Room'},headers=h)
    assert room.status_code==201
    rid=room.json['room_id']
    assert c.patch(f'/api/rooms/{rid}',json={'capacity':8,'room_type':'Meeting Room'},headers=h).status_code==200
    day=(datetime.now(ZoneInfo('America/Phoenix')).date()+timedelta(days=1)).isoformat()
    data={'room_id':rid,'date':day,'start_time':'09:00','end_time':'10:00'}
    slot=c.post('/api/slots',json=data,headers=h)
    assert slot.status_code==201
    sid=slot.json['availability_id']
    assert c.post('/api/slots',json={**data,'start_time':'09:30','end_time':'11:00'},headers=h).status_code==409
    assert c.post('/api/slots',json={**data,'start_time':'11:30','end_time':'11:00'},headers=h).status_code==400
    assert c.delete(f'/api/rooms/{rid}',headers=h).status_code==409
    assert c.patch(f'/api/slots/{sid}',json={'status':'UNAVAILABLE'},headers=h).status_code==200
    assert c.patch(f'/api/slots/{sid}',json={'status':'AVAILABLE'},headers=h).status_code==200
    assert c.delete(f'/api/slots/{sid}',headers=h).status_code==200
    assert c.delete(f'/api/rooms/{rid}',headers=h).status_code==200
    assert c.patch('/api/slots/1',json={'status':'UNAVAILABLE'},headers=h).status_code==409
    assert c.delete('/api/slots/1',headers=h).status_code==409
    assert len(c.get('/api/stats').json)==5
    assert len(c.get('/api/reservations?all=1').json)==13


def test_blocked_and_past_slots_rejected(app):
    c,h=logged(app)
    assert c.post('/api/reservations',json={'availability_id':6},headers=h).status_code==409
    row("UPDATE availability SET date=CURRENT_DATE-1 WHERE availability_id=2 RETURNING availability_id")
    assert c.post('/api/reservations',json={'availability_id':2},headers=h).status_code==409
    assert c.post('/api/reservations',json={'availability_id':999999},headers=h).status_code==404


def test_legacy_overlapping_slots_cannot_double_book(app):
    original=row('SELECT * FROM availability WHERE availability_id=1')
    sid=row('''INSERT INTO availability(room_id,date,start_time,end_time)
        VALUES (%s,%s,'09:30','11:00') RETURNING availability_id''',
        (original['room_id'],original['date']))['availability_id']
    c,h=logged(app)
    assert c.post('/api/reservations',json={'availability_id':sid},headers=h).status_code==409


def test_database_constraints(app):
    with psycopg.connect(URL,autocommit=True) as c:
        with pytest.raises(psycopg.IntegrityError):
            c.execute("INSERT INTO reservation(user_id,availability_id) VALUES (1,1)")
        with pytest.raises(psycopg.IntegrityError):
            c.execute("INSERT INTO room(building_id,room_number,capacity,room_type) VALUES(1,'BAD',0,'Study')")
        with pytest.raises(psycopg.IntegrityError):
            c.execute("INSERT INTO reservation(user_id,availability_id) VALUES (999999,2)")


def test_seed_refuses_existing_data(app):
    with psycopg.connect(URL,autocommit=True,row_factory=dict_row) as c:
        with pytest.raises(RuntimeError):
            seed(c)
    assert row('SELECT count(*) AS n FROM room')['n']==20
