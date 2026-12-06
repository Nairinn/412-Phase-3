-- CSE 412 | Group 44 | Phase 02, Requirement 1
-- Campus Room Reservation System | PostgreSQL
-- Run once in an empty project database. No existing tables are dropped.
BEGIN;

-- USER is a PostgreSQL keyword; app_user represents the ER diagram's USER.
CREATE TABLE app_user (
    user_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(254) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role VARCHAR(20) NOT NULL,
    CONSTRAINT valid_user_role
        CHECK (role IN ('STUDENT', 'STAFF', 'RESOURCE_OFFICER'))
);

CREATE TABLE building (
    building_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    building_name VARCHAR(150) NOT NULL,
    building_code VARCHAR(20) NOT NULL UNIQUE,
    address VARCHAR(255) NOT NULL
);

CREATE TABLE room (
    room_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    building_id INTEGER NOT NULL REFERENCES building(building_id),
    room_number VARCHAR(20) NOT NULL,
    capacity INTEGER NOT NULL,
    room_type VARCHAR(50) NOT NULL,
    CONSTRAINT unique_room_in_building UNIQUE (building_id, room_number),
    CONSTRAINT positive_room_capacity CHECK (capacity > 0)
);

CREATE TABLE availability (
    availability_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES room(room_id),
    date DATE NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'AVAILABLE',
    CONSTRAINT valid_time_interval CHECK (start_time < end_time),
    CONSTRAINT valid_availability_status
        CHECK (status IN ('AVAILABLE', 'RESERVED', 'UNAVAILABLE')),
    CONSTRAINT unique_room_time_slot
        UNIQUE (room_id, date, start_time, end_time)
);

CREATE TABLE reservation (
    reservation_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES app_user(user_id),
    availability_id INTEGER NOT NULL REFERENCES availability(availability_id),
    reserved_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(20) NOT NULL DEFAULT 'CONFIRMED',
    purpose TEXT,
    CONSTRAINT valid_reservation_status
        CHECK (status IN ('CONFIRMED', 'CANCELED'))
);

-- One active reservation per slot; canceled bookings remain as history.
CREATE UNIQUE INDEX one_confirmed_reservation_per_slot
    ON reservation (availability_id)
    WHERE status = 'CONFIRMED';

CREATE TABLE waitlist (
    waitlist_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES app_user(user_id),
    availability_id INTEGER NOT NULL REFERENCES availability(availability_id),
    joined_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_user_per_waitlist UNIQUE (user_id, availability_id)
);

-- Supports FIFO retrieval with a deterministic tie-breaker.
CREATE INDEX waitlist_fifo
    ON waitlist (availability_id, joined_at, waitlist_id);

COMMIT;
