# Campus Rooms — CSE 412, Group 44

A working React + Flask + PostgreSQL application built on the six-table Phase 2 Campus Room Reservation schema. The interface performs real SQL queries and writes; no browser-local mock database is used.

Repository: https://github.com/Nairinn/412-Phase-3

To clone:

```bash
git clone https://github.com/Nairinn/412-Phase-3.git
cd 412-Phase-3
```

## Start on this Mac

PostgreSQL must be running. Open Terminal in this project folder and run:

```bash
./start.command
```

The launcher creates a local Python environment, installs the pinned dependencies on first use, creates a local `.env` with a random session secret, and initializes `campus_room_phase3` if it does not yet have tables. It does not drop or overwrite existing tables or records. If it finds an existing empty six-table database, it tells you to run the seed script separately.

Open **http://127.0.0.1:5050**. Press Control+C in Terminal to stop the server. The built frontend is included, so Node.js is not needed just to run this ZIP.

If your PostgreSQL installation requires a username/password, copy `.env.example` to `.env` before running the launcher and set `DATABASE_URL` to your own connection string. Keep `.env` private. The default URL uses the local operating-system database user, suitable for the Homebrew setup used during testing.

## Demo logins

All these accounts use password **`CampusDemo123!`**:

| Role | Email |
|---|---|
| Student (Maya Patel) | `student@campus.example` |
| Second student (Jordan Reyes) | `jordan@campus.example` |
| Third student (Aiden Nguyen) | `aiden@campus.example` |
| Staff | `staff@campus.example` |
| Resource officer | `officer@campus.example` |

These are synthetic demo accounts, not university accounts. The sign-up page creates only STUDENT accounts. There is no university SSO, student-ID verification, or email delivery integration. The app hashes new passwords using Werkzeug scrypt and can verify bcrypt hashes from an existing Phase 2 database when the original passwords are known.

## Setup on another computer

Use Python 3.11+ and PostgreSQL 16+ (tested with Python 3.12 and PostgreSQL 18). To rebuild or develop the frontend, use Node.js 22.12+ and npm.

From the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Paste the generated value into `SECRET_KEY` in `.env`; set `DATABASE_URL` for your PostgreSQL account. Example for a password-authenticated installation:

```text
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/campus_room_phase3
```

URL-encode special characters in the username/password. Then choose **one** database setup method:

### A. New demo database with fresh dates (recommended)

```bash
python database/setup.py
python backend/app.py
```

The setup creates the database when permitted, applies `database/schema.sql` only if the public schema has no tables, and seeds a new empty schema. If your account cannot create databases, create `campus_room_phase3` in pgAdmin first and rerun setup. Seed data contains 14 users, 5 buildings, 20 rooms, 420 non-overlapping availability slots, 13 reservations, and 5 waitlist entries. Slots begin tomorrow in Phoenix time and span seven days.

### B. Restore the included SQL database dump

Create an **empty** database in pgAdmin or with `createdb`, then restore:

```bash
createdb campus_room_phase3_restored
psql -v ON_ERROR_STOP=1 -d campus_room_phase3_restored -f database/demo_dump.sql
```

Set `DATABASE_URL` to the restored database and run `python backend/app.py`. This is a plain-text SQL dump: use psql or pgAdmin's Query Tool, not the custom-format Restore dialog. If your pgAdmin version rejects psql-specific backslash commands in the dump, use the psql command above. The dump was exported on December 6, 2026, and its slots cover December 7–13, 2026. For a later demonstration, use method A in a new database to generate fresh dates, or add future slots through the staff interface.

Do not apply `schema.sql` before restoring the full dump: the dump already includes the schema and data. Do not run the seed script on populated data; it intentionally refuses.

### C. Connect to your existing Phase 2 database

Set `DATABASE_URL` to your existing `campus_room_reservation` database and start `python backend/app.py`. The application uses the same six tables and original column names, so no migration is required. Do not run schema creation over existing tables. If all six tables are empty, `python database/seed.py` can populate them, but only do this if you want the synthetic demo records in that database.

If you have your group's original CSVs or dump, import them using their original column order/identity handling rather than trying to reconstruct all rows from screenshots. The supplied Phase 2 PDF does not contain a complete data export, so the new demo dataset is not presented as an exact copy of it. Dates shown in that PDF are in November; use the date filter to inspect historical rows, and create future slots for booking demonstrations. Existing account passwords are not recoverable from their hashes; use known passwords or register a new student account.

Run `database/verify.sql` in pgAdmin to check record counts, reservation/status consistency, FIFO positions, and overlapping legacy slots. Resolve inconsistent legacy data before demonstrating booking behavior. The app prevents new overlaps through its staff API and checks overlapping confirmed bookings before reserving, but does not silently rewrite imported history.

### Windows

Use `py -m venv .venv`, activate with `.venv\Scripts\Activate.ps1`, and use `python` in the commands above. Copy `.env.example` to `.env` using your editor. Use pgAdmin to create the database if `createdb`/`psql` are not on PATH. The macOS `start.command` shortcut is optional; the Python setup and server commands are portable.

## Features and database operations

| UI action | Database work |
|---|---|
| Register / sign in | INSERT user; SELECT account; verify password hash |
| Find a room | SELECT with building/room/availability JOINs; filter date, building, capacity, type |
| Reserve | INSERT reservation + UPDATE availability in one transaction |
| Edit purpose | UPDATE reservation with ownership check |
| Cancel | UPDATE reservation; update availability; optionally INSERT next FIFO user's reservation and DELETE their waitlist entry in the same transaction |
| Join waitlist | INSERT waitlist, reject duplicates and self-waitlisting |
| My waitlist | SELECT with window function for FIFO queue position |
| Leave waitlist | DELETE waitlist entry, preserving other users' positions |
| Staff room management | INSERT room, UPDATE capacity/type, DELETE unused room |
| Staff slot management | INSERT non-overlapping availability; UPDATE open/blocked status; DELETE unused slot |
| Staff reservations and statistics | Multi-table SELECT and grouped counts |

Students can only edit/cancel their own reservations and remove their own waitlist entries. Staff/resource officers can manage resources and all bookings. Foreign keys prevent deleting rooms or slots with dependent history. The app deliberately retains canceled reservations.

The booking path locks the room row, then the availability row, rechecks availability, and commits the reservation/status updates together. This serializes simultaneous requests, including reservations for overlapping legacy slots of the same room. The Phase 2 partial unique index provides an additional guard against two confirmed reservations for the same availability ID. Waitlist cancellation/promotion uses the same lock order and `joined_at, waitlist_id` ordering.

All slot times use **America/Phoenix** and must begin/end on the same date. Past slots are displayed but cannot be newly booked or waitlisted. Waitlist promotion is visible after Refresh or navigation; there are no email notifications or live push updates.

## Develop the frontend

```bash
cd frontend
npm ci
npm run dev
```

Keep the Flask server running on port 5050. Vite proxies `/api` to Flask. After editing frontend files, rebuild the bundled application:

```bash
npm run build
```

Reload the browser when using the Flask-served production build. All assets are local; the application does not rely on a CDN.

## Tests and verification

Tests deliberately require a database ending in `_test` and reset its public schema. Never point the test command at your project database.

```bash
createdb campus_room_phase3_test
TEST_DATABASE_URL=postgresql:///campus_room_phase3_test python -m pytest -q
```

The 12 integration tests passed against real PostgreSQL. They cover authentication/CSRF, registration role restrictions, filtering and privacy, insert/update/cancel, ownership restrictions, waitlist insert/delete/duplicates, FIFO promotion, concurrent bookings, staff CRUD and overlap rejection, past/unavailable slot rejection, overlapping legacy bookings, direct database constraints, and refusal to seed populated data.

The browser workflow was also checked for login, create/edit/cancel reservation, waitlist DELETE, staff room creation, and filtered searches. Desktop (1440 px) and mobile (390 px) layouts were checked for horizontal overflow. Captured browser evidence is in `screenshots/`; screenshot actions modify the local demonstration database, so its counts can differ from the clean included dump. See `VALIDATION.txt` for the final verification record.

## Suggested Phase 3 demonstration

1. Show the six tables in pgAdmin and explain the primary and foreign keys.
2. Sign in as the student. Filter to Engineering Center and the first demo date.
3. Reserve an available slot with a purpose. Show the confirmation and use the reservation JOIN in `verify.sql` to show the inserted row.
4. Edit its purpose and show the UPDATE result.
5. Open My waitlist and leave the seeded entry. Show that its row was deleted using the FIFO query.
6. Cancel a reservation. Explain why its history stays in `reservation` while the slot reopens.
7. For the FIFO feature, cancel the student's original 09:00 room 101 reservation, which has Jordan and Aiden waiting. Sign in as Jordan and show the automatically created booking.
8. Sign in as staff. Show all reservations and building statistics. Add a temporary room, edit its capacity, and delete it before adding any dependent slots. Show overlap rejection on an existing room/time.

The group must record its own narration, add its real team contributions, and prepare the final application-manual PDF. This code package does not invent a YouTube or GitHub URL and is not itself the completed report submission.

## Files

- `backend/app.py`: Flask API, validation, authentication, transaction logic, frontend serving.
- `frontend/src/`: editable React application and CSS.
- `frontend/dist/`: built browser assets, included for immediate use.
- `database/schema.sql`: six-table Phase 2 DDL and indexes.
- `database/seed.py`: safe synthetic data generator; optional `--start-date YYYY-MM-DD`.
- `database/setup.py`: initialize a new database without overwriting existing tables.
- `database/demo_dump.sql`: schema + clean demo records + identity sequence values.
- `database/verify.sql`: read-only pgAdmin verification queries.
- `tests/test_app.py`: real PostgreSQL integration tests.
- `start.command`: macOS startup helper.
- `screenshots/`: actual application screenshots for report preparation.

## GitHub and submission

Create the public repository requested by your assignment and upload this project folder. Include source, `frontend/dist`, the lockfiles, and the synthetic database dump. Do not upload `.env`, `.venv`, `node_modules`, personal database exports, or private credentials. `.gitignore` already excludes local secrets and dependency directories.

The final assignment ZIP also needs your group's PDF application manual (maximum 20 pages, named `44.pdf` if 44 is your confirmed group ID), including the real repository link, Phase 3 video link, and team contributions. The Phase 2 video is not a substitute for the Phase 3 demonstration.

This is a local coursework application. Before hosting publicly, replace demo credentials, use HTTPS and secure cookies, configure a stable secret, and add deployment-appropriate login throttling and account verification.

## Implementation references

- Flask session-cookie guidance: https://flask.palletsprojects.com/en/stable/web-security/
- Psycopg transaction handling: https://www.psycopg.org/psycopg3/docs/basic/transactions.html
