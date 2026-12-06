-- Run these READ-ONLY queries in pgAdmin to verify the app's database interactions.
SELECT 'app_user' AS table_name,count(*) FROM app_user
UNION ALL SELECT 'building',count(*) FROM building
UNION ALL SELECT 'room',count(*) FROM room
UNION ALL SELECT 'availability',count(*) FROM availability
UNION ALL SELECT 'reservation',count(*) FROM reservation
UNION ALL SELECT 'waitlist',count(*) FROM waitlist;

-- JOIN query: reservations with users, buildings, rooms and time slots.
SELECT res.reservation_id,u.name,b.building_name,r.room_number,
       a.date,a.start_time,a.end_time,res.status,res.purpose
FROM reservation res JOIN app_user u USING(user_id)
JOIN availability a USING(availability_id) JOIN room r USING(room_id)
JOIN building b USING(building_id)
ORDER BY res.reservation_id DESC;

-- Availability and active reservation consistency. Expected result: zero rows.
SELECT a.availability_id,a.status,count(res.reservation_id) AS active_bookings
FROM availability a LEFT JOIN reservation res
ON res.availability_id=a.availability_id AND res.status='CONFIRMED'
GROUP BY a.availability_id
HAVING (a.status='RESERVED' AND count(res.reservation_id)<>1)
    OR (a.status<>'RESERVED' AND count(res.reservation_id)<>0);

-- FIFO waitlists (also shows that leaving the waitlist performs a DELETE).
SELECT w.waitlist_id,u.name,w.availability_id,w.joined_at,
       row_number() OVER(PARTITION BY w.availability_id ORDER BY w.joined_at,w.waitlist_id) AS position
FROM waitlist w JOIN app_user u USING(user_id)
ORDER BY w.availability_id,w.joined_at,w.waitlist_id;

-- Existing overlapping slots, useful when connecting an older Phase 2 database.
SELECT a.availability_id AS first_slot,b.availability_id AS second_slot,a.room_id,a.date
FROM availability a JOIN availability b ON a.room_id=b.room_id AND a.date=b.date
AND a.availability_id<b.availability_id AND a.start_time<b.end_time AND a.end_time>b.start_time;
