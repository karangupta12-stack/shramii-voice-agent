-- Active reservations for tomorrow in India, regardless of the server time zone.
SELECT t.name AS technician, c.name AS customer, v.appliance_type AS appliance,
       s.scheduled_date, to_char(sl.start_time, 'HH24:MI') || '-' ||
       to_char(sl.end_time, 'HH24:MI') AS slot, v.booking_status, s.assignment_status
FROM schedules AS s
JOIN technicians AS t ON t.id = s.technician_id
JOIN time_slots AS sl ON sl.id = s.slot_id
JOIN visits AS v ON v.id = s.visit_id
JOIN customers AS c ON c.id = v.customer_id
WHERE s.assignment_status = 'active'
  AND s.scheduled_date = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.name, t.id, sl.start_time;
