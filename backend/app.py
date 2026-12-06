"""Campus Room Reservation REST API. All SQL uses the Phase 2 schema."""
import os
import secrets
from datetime import date, datetime, time, timedelta
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

import bcrypt
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, session, send_from_directory
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')


class JSONProvider(DefaultJSONProvider):
    def default(self, value):
        if isinstance(value, (date, time, datetime)):
            return value.isoformat()
        return super().default(value)


class Problem(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status


def create_app(config=None):
    app = Flask(__name__, static_folder=str(ROOT / 'frontend/dist'), static_url_path='')
    app.json = JSONProvider(app)
    app.config.update(
        SECRET_KEY=os.getenv('SECRET_KEY') or secrets.token_hex(32),
        DATABASE_URL=os.getenv('DATABASE_URL', 'postgresql:///campus_room_phase3'),
        CAMPUS_TIMEZONE=os.getenv('CAMPUS_TIMEZONE', 'America/Phoenix'),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE', 'false').lower() == 'true',
        MAX_CONTENT_LENGTH=16 * 1024,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    )
    if config:
        app.config.update(config)

    def db():
        if 'db' not in g:
            g.db = psycopg.connect(app.config['DATABASE_URL'], row_factory=dict_row,
                                  autocommit=True, connect_timeout=5)
        return g.db

    def now():
        return datetime.now(ZoneInfo(app.config['CAMPUS_TIMEZONE'])).replace(tzinfo=None)

    def one(sql, args=()):
        return db().execute(sql, args).fetchone()

    def all_rows(sql, args=()):
        return db().execute(sql, args).fetchall()

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise Problem('Provide a JSON object.')
        return data

    def text(data, key, maximum, optional=False):
        value = data.get(key, '')
        if not isinstance(value, str):
            raise Problem(f'{key} must be text.')
        value = value.strip()
        if (not value and not optional) or len(value) > maximum:
            raise Problem(f'{key} must contain {1 if not optional else 0}–{maximum} characters.')
        return value

    def integer(value, name):
        try:
            if isinstance(value, bool) or str(int(value)) != str(value):
                raise ValueError()
            result = int(value)
            if result <= 0:
                raise ValueError()
            return result
        except (ValueError, TypeError):
            raise Problem(f'{name} must be a positive whole number.')

    def user():
        if 'user' not in g:
            g.user = one('SELECT user_id, name, email, role FROM app_user WHERE user_id=%s',
                         (session.get('user_id', -1),))
        return g.user

    def authenticated(staff=False):
        def decorator(fn):
            @wraps(fn)
            def wrapped(*args, **kwargs):
                if not user():
                    raise Problem('Please sign in.', 401)
                if staff and user()['role'] not in ('STAFF', 'RESOURCE_OFFICER'):
                    raise Problem('Staff access is required.', 403)
                return fn(*args, **kwargs)
            return wrapped
        return decorator

    def own(record):
        if not record:
            raise Problem('Record not found.', 404)
        if record['user_id'] != user()['user_id'] and user()['role'] == 'STUDENT':
            raise Problem('You can only change your own records.', 403)

    def lock_slot(slot_id):
        # All writers lock the room first, then its slot. This also serializes
        # bookings of different but overlapping legacy slots in the same room.
        slot = one('SELECT room_id FROM availability WHERE availability_id=%s', (slot_id,))
        if not slot:
            raise Problem('Time slot not found.', 404)
        one('SELECT room_id FROM room WHERE room_id=%s FOR UPDATE', (slot['room_id'],))
        slot = one('SELECT * FROM availability WHERE availability_id=%s FOR UPDATE', (slot_id,))
        if not slot:
            raise Problem('Time slot not found.', 404)
        return slot

    def future(slot):
        if datetime.combine(slot['date'], slot['start_time']) <= now():
            raise Problem('Choose a time slot that has not started.', 409)

    @app.teardown_appcontext
    def close_db(error=None):
        connection = g.pop('db', None)
        if connection:
            connection.close()

    @app.before_request
    def protect_writes():
        if request.path.startswith('/api/') and request.method in ('POST', 'PATCH', 'PUT', 'DELETE'):
            expected = session.get('csrf')
            actual = request.headers.get('X-CSRF-Token', '')
            if not expected or not secrets.compare_digest(actual, expected):
                raise Problem('Session expired. Refresh the page and try again.', 403)

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.errorhandler(Problem)
    def problem(error):
        return jsonify(error=error.message), error.status

    @app.errorhandler(psycopg.IntegrityError)
    def integrity(error):
        return jsonify(error='This change conflicts with an existing record or database constraint.'), 409

    @app.errorhandler(psycopg.OperationalError)
    def database_unavailable(error):
        app.logger.error('Database connection unavailable')
        return jsonify(error='Database unavailable. Check DATABASE_URL and PostgreSQL.'), 503

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.get('/api/session')
    def get_session():
        session.setdefault('csrf', secrets.token_hex(24))
        return jsonify(user=user(), csrf_token=session['csrf'],
                       today=now().date(), timezone=app.config['CAMPUS_TIMEZONE'])

    @app.post('/api/register')
    def register():
        data = body()
        name = text(data, 'name', 100)
        email = text(data, 'email', 254).lower()
        password = text(data, 'password', 128)
        if '@' not in email or '.' not in email.split('@')[-1]:
            raise Problem('Enter a valid email address.')
        if len(password) < 8:
            raise Problem('Use a password with at least 8 characters.')
        with db().transaction():
            # Transaction advisory lock prevents case-variant email races without
            # changing the original Phase 2 case-sensitive unique constraint.
            one('SELECT pg_advisory_xact_lock(hashtext(%s))', (email,))
            if one('SELECT user_id FROM app_user WHERE lower(email)=%s', (email,)):
                raise Problem('An account with this email already exists.', 409)
            account = one('''INSERT INTO app_user(name,email,password_hash,role)
                VALUES (%s,%s,%s,'STUDENT') RETURNING user_id''',
                (name, email, generate_password_hash(password)))
        session.clear()
        session.update(user_id=account['user_id'], csrf=secrets.token_hex(24))
        session.permanent = True
        return jsonify(user=user(), csrf_token=session['csrf']), 201

    @app.post('/api/login')
    def login():
        data = body()
        email = text(data, 'email', 254).lower()
        password = text(data, 'password', 128)
        account = one('SELECT * FROM app_user WHERE lower(email)=%s ORDER BY user_id LIMIT 1', (email,))
        valid = False
        if account:
            try:
                stored = account['password_hash']
                if stored.startswith(('$2a$', '$2b$', '$2y$')):
                    valid = bcrypt.checkpw(password.encode(), stored.encode())
                else:
                    valid = check_password_hash(stored, password)
            except (ValueError, TypeError):
                valid = False
        if not valid:
            raise Problem('Incorrect email or password.', 401)
        session.clear()
        session.update(user_id=account['user_id'], csrf=secrets.token_hex(24))
        session.permanent = True
        return jsonify(user=user(), csrf_token=session['csrf'])

    @app.post('/api/logout')
    def logout():
        session.clear()
        session['csrf'] = secrets.token_hex(24)
        return jsonify(csrf_token=session['csrf'])

    @app.get('/api/catalog')
    @authenticated()
    def catalog():
        return jsonify(buildings=all_rows('SELECT * FROM building ORDER BY building_name'),
                       rooms=all_rows('''SELECT r.*, b.building_name, b.building_code
                           FROM room r JOIN building b USING(building_id)
                           ORDER BY b.building_name,r.room_number'''))

    @app.get('/api/slots')
    @authenticated()
    def slots():
        try:
            selected = date.fromisoformat(request.args.get('date', now().date().isoformat()))
        except ValueError:
            raise Problem('Use a valid date.')
        conditions = ['a.date=%s']
        params = [user()['user_id'], user()['user_id'], selected]
        if request.args.get('building_id'):
            conditions.append('r.building_id=%s')
            params.append(integer(request.args['building_id'], 'Building'))
        if request.args.get('capacity'):
            conditions.append('r.capacity >= %s')
            params.append(integer(request.args['capacity'], 'Capacity'))
        if request.args.get('room_type'):
            conditions.append('r.room_type=%s')
            params.append(request.args['room_type'])
        rows = all_rows('''SELECT a.*, r.room_number,r.capacity,r.room_type,
                b.building_name,b.building_code,
                EXISTS(SELECT 1 FROM reservation x WHERE x.availability_id=a.availability_id
                       AND x.user_id=%s AND x.status='CONFIRMED') AS mine,
                EXISTS(SELECT 1 FROM waitlist w WHERE w.availability_id=a.availability_id
                       AND w.user_id=%s) AS waiting,
                (SELECT count(*) FROM waitlist w WHERE w.availability_id=a.availability_id) AS queue_count
            FROM availability a JOIN room r USING(room_id) JOIN building b USING(building_id)
            WHERE ''' + ' AND '.join(conditions) + ' ORDER BY b.building_name,r.room_number,a.start_time', params)
        for row in rows:
            row['past'] = datetime.combine(row['date'], row['start_time']) <= now()
        return jsonify(rows)

    @app.get('/api/reservations')
    @authenticated()
    def reservations():
        everyone = request.args.get('all') == '1' and user()['role'] != 'STUDENT'
        return jsonify(all_rows('''SELECT res.*,u.name,u.email,a.date,a.start_time,a.end_time,
                r.room_number,b.building_name,b.building_code
            FROM reservation res JOIN app_user u USING(user_id)
            JOIN availability a USING(availability_id) JOIN room r USING(room_id)
            JOIN building b USING(building_id) ''' + ('' if everyone else 'WHERE res.user_id=%s ') +
            'ORDER BY a.date DESC,a.start_time DESC,res.reservation_id DESC',
            () if everyone else (user()['user_id'],)))

    @app.post('/api/reservations')
    @authenticated()
    def reserve():
        data = body()
        slot_id = integer(data.get('availability_id'), 'Time slot')
        purpose = text(data, 'purpose', 1000, optional=True)
        with db().transaction():
            slot = lock_slot(slot_id)
            future(slot)
            if slot['status'] != 'AVAILABLE':
                raise Problem('This slot is no longer available. Join its waitlist or choose another.', 409)
            overlap = one('''SELECT res.reservation_id FROM reservation res
                JOIN availability a USING(availability_id)
                WHERE a.room_id=%s AND a.date=%s AND a.start_time<%s AND a.end_time>%s
                AND res.status='CONFIRMED' LIMIT 1''',
                (slot['room_id'], slot['date'], slot['end_time'], slot['start_time']))
            if overlap:
                raise Problem('An overlapping time slot is already reserved.', 409)
            first = one('SELECT user_id FROM waitlist WHERE availability_id=%s ORDER BY joined_at,waitlist_id LIMIT 1', (slot_id,))
            if first and first['user_id'] != user()['user_id']:
                raise Problem('The next person on the waitlist has priority.', 409)
            booking = one('''INSERT INTO reservation(user_id,availability_id,purpose)
                VALUES (%s,%s,%s) RETURNING *''', (user()['user_id'], slot_id, purpose or None))
            db().execute("UPDATE availability SET status='RESERVED' WHERE availability_id=%s", (slot_id,))
            db().execute('DELETE FROM waitlist WHERE availability_id=%s AND user_id=%s', (slot_id, user()['user_id']))
        return jsonify(booking), 201

    @app.patch('/api/reservations/<int:booking_id>')
    @authenticated()
    def edit_reservation(booking_id):
        purpose = text(body(), 'purpose', 1000, optional=True)
        with db().transaction():
            booking = one('SELECT * FROM reservation WHERE reservation_id=%s FOR UPDATE', (booking_id,))
            own(booking)
            if booking['status'] != 'CONFIRMED':
                raise Problem('Canceled reservations cannot be edited.', 409)
            booking = one('UPDATE reservation SET purpose=%s WHERE reservation_id=%s RETURNING *',
                          (purpose or None, booking_id))
        return jsonify(booking)

    @app.post('/api/reservations/<int:booking_id>/cancel')
    @authenticated()
    def cancel(booking_id):
        with db().transaction():
            initial = one('SELECT * FROM reservation WHERE reservation_id=%s', (booking_id,))
            own(initial)
            slot = lock_slot(initial['availability_id'])
            booking = one('SELECT * FROM reservation WHERE reservation_id=%s FOR UPDATE', (booking_id,))
            own(booking)
            if booking['status'] != 'CONFIRMED':
                raise Problem('This reservation is already canceled.', 409)
            db().execute("UPDATE reservation SET status='CANCELED' WHERE reservation_id=%s", (booking_id,))
            next_user = None
            if datetime.combine(slot['date'], slot['start_time']) > now():
                next_user = one('''SELECT * FROM waitlist WHERE availability_id=%s
                    ORDER BY joined_at,waitlist_id LIMIT 1 FOR UPDATE''', (slot['availability_id'],))
            if next_user:
                db().execute('''INSERT INTO reservation(user_id,availability_id,purpose)
                    VALUES (%s,%s,'Automatically booked from waitlist')''',
                    (next_user['user_id'], slot['availability_id']))
                db().execute('DELETE FROM waitlist WHERE waitlist_id=%s', (next_user['waitlist_id'],))
            db().execute('UPDATE availability SET status=%s WHERE availability_id=%s',
                         ('RESERVED' if next_user else 'AVAILABLE', slot['availability_id']))
        return jsonify(message='Reservation canceled.', promoted=bool(next_user))

    @app.get('/api/waitlist')
    @authenticated()
    def my_waitlist():
        return jsonify(all_rows('''WITH ranked AS (
                SELECT w.*,row_number() OVER(PARTITION BY availability_id ORDER BY joined_at,waitlist_id) AS position
                FROM waitlist w)
            SELECT w.*,a.date,a.start_time,a.end_time,r.room_number,b.building_name,b.building_code
            FROM ranked w JOIN availability a USING(availability_id) JOIN room r USING(room_id)
            JOIN building b USING(building_id) WHERE w.user_id=%s ORDER BY a.date,a.start_time''', (user()['user_id'],)))

    @app.post('/api/waitlist')
    @authenticated()
    def join_waitlist():
        slot_id = integer(body().get('availability_id'), 'Time slot')
        with db().transaction():
            slot = lock_slot(slot_id)
            future(slot)
            if slot['status'] != 'RESERVED':
                raise Problem('Only reserved slots have a waitlist.', 409)
            if one("SELECT 1 FROM reservation WHERE availability_id=%s AND user_id=%s AND status='CONFIRMED'",
                   (slot_id, user()['user_id'])):
                raise Problem('You already reserved this slot.', 409)
            row = one('INSERT INTO waitlist(user_id,availability_id) VALUES (%s,%s) RETURNING *',
                      (user()['user_id'], slot_id))
        return jsonify(row), 201

    @app.delete('/api/waitlist/<int:entry_id>')
    @authenticated()
    def leave_waitlist(entry_id):
        with db().transaction():
            entry = one('SELECT * FROM waitlist WHERE waitlist_id=%s', (entry_id,))
            own(entry)
            lock_slot(entry['availability_id'])
            deleted = one('DELETE FROM waitlist WHERE waitlist_id=%s RETURNING waitlist_id', (entry_id,))
            if not deleted:
                raise Problem('This entry was already removed or promoted. Refresh your reservations.', 409)
        return jsonify(message='You left the waitlist.')

    @app.post('/api/rooms')
    @authenticated(staff=True)
    def add_room():
        data = body()
        row = one('''INSERT INTO room(building_id,room_number,capacity,room_type)
            VALUES (%s,%s,%s,%s) RETURNING *''',
            (integer(data.get('building_id'), 'Building'), text(data, 'room_number', 20),
             integer(data.get('capacity'), 'Capacity'), text(data, 'room_type', 50)))
        return jsonify(row), 201

    @app.patch('/api/rooms/<int:room_id>')
    @authenticated(staff=True)
    def edit_room(room_id):
        data = body()
        row = one('''UPDATE room SET capacity=%s,room_type=%s WHERE room_id=%s RETURNING *''',
            (integer(data.get('capacity'), 'Capacity'), text(data, 'room_type', 50), room_id))
        if not row:
            raise Problem('Room not found.', 404)
        return jsonify(row)

    @app.delete('/api/rooms/<int:room_id>')
    @authenticated(staff=True)
    def delete_room(room_id):
        row = one('DELETE FROM room WHERE room_id=%s RETURNING room_id', (room_id,))
        if not row:
            raise Problem('Room not found.', 404)
        return jsonify(message='Unused room deleted.')

    @app.post('/api/slots')
    @authenticated(staff=True)
    def add_slot():
        data = body()
        room_id = integer(data.get('room_id'), 'Room')
        try:
            day = date.fromisoformat(str(data.get('date', '')))
            start = time.fromisoformat(str(data.get('start_time', '')))
            end = time.fromisoformat(str(data.get('end_time', '')))
            if start.tzinfo or end.tzinfo or start >= end:
                raise ValueError()
        except ValueError:
            raise Problem('Enter a valid date and local start/end times, with start before end.')
        future({'date': day, 'start_time': start})
        with db().transaction():
            if not one('SELECT room_id FROM room WHERE room_id=%s FOR UPDATE', (room_id,)):
                raise Problem('Room not found.', 404)
            if one('''SELECT 1 FROM availability WHERE room_id=%s AND date=%s
                   AND start_time<%s AND end_time>%s''', (room_id, day, end, start)):
                raise Problem('This room already has an overlapping time slot.', 409)
            row = one('''INSERT INTO availability(room_id,date,start_time,end_time)
                VALUES (%s,%s,%s,%s) RETURNING *''', (room_id, day, start, end))
        return jsonify(row), 201

    @app.patch('/api/slots/<int:slot_id>')
    @authenticated(staff=True)
    def block_slot(slot_id):
        status = body().get('status')
        if status not in ('AVAILABLE', 'UNAVAILABLE'):
            raise Problem('Choose AVAILABLE or UNAVAILABLE.')
        with db().transaction():
            lock_slot(slot_id)
            if one("SELECT 1 FROM reservation WHERE availability_id=%s AND status='CONFIRMED'", (slot_id,)):
                raise Problem('Cancel the confirmed reservation before changing this slot.', 409)
            if one('SELECT 1 FROM waitlist WHERE availability_id=%s', (slot_id,)):
                raise Problem('Resolve the waitlist before changing this slot.', 409)
            row = one('UPDATE availability SET status=%s WHERE availability_id=%s RETURNING *', (status, slot_id))
        return jsonify(row)

    @app.delete('/api/slots/<int:slot_id>')
    @authenticated(staff=True)
    def delete_slot(slot_id):
        with db().transaction():
            lock_slot(slot_id)
            db().execute('DELETE FROM availability WHERE availability_id=%s', (slot_id,))
        return jsonify(message='Unused time slot deleted.')

    @app.get('/api/stats')
    @authenticated(staff=True)
    def stats():
        return jsonify(all_rows('''SELECT b.building_name,count(DISTINCT r.room_id) AS rooms,
            count(res.reservation_id) FILTER(WHERE res.status='CONFIRMED') AS confirmed,
            count(res.reservation_id) FILTER(WHERE res.status='CANCELED') AS canceled
            FROM building b LEFT JOIN room r USING(building_id)
            LEFT JOIN availability a USING(room_id) LEFT JOIN reservation res USING(availability_id)
            GROUP BY b.building_id ORDER BY confirmed DESC,b.building_name'''))

    @app.get('/')
    def index():
        if not (ROOT / 'frontend/dist/index.html').exists():
            return 'Build the frontend first: cd frontend && npm ci && npm run build', 503
        return send_from_directory(app.static_folder, 'index.html')

    return app


if __name__ == '__main__':
    from waitress import serve
    serve(create_app(), host='127.0.0.1', port=int(os.getenv('PORT', '5050')))
