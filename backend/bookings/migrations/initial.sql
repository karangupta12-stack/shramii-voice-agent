-- PostgreSQL 16, revision 0002. Fresh installs only. Preserve SERIAL, json,
-- immediate foreign keys, column order and all original constraint names.

CREATE TABLE customers (
    id serial NOT NULL,
    name varchar NOT NULL,
    phone_identifier varchar NOT NULL,
    address varchar NOT NULL,
    preferred_language varchar NOT NULL,
    do_not_call boolean DEFAULT false NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT customers_phone_identifier_key UNIQUE (phone_identifier),
    CONSTRAINT customers_pkey PRIMARY KEY (id)
);

CREATE TABLE technicians (
    id serial NOT NULL,
    code varchar NOT NULL,
    name varchar NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT technicians_code_key UNIQUE (code),
    CONSTRAINT technicians_pkey PRIMARY KEY (id)
);

CREATE TABLE time_slots (
    id serial NOT NULL,
    start_time time NOT NULL,
    end_time time NOT NULL,
    CONSTRAINT fixed_slot_hours CHECK ((start_time, end_time) IN (
        ('09:00'::time, '11:00'::time), ('11:00'::time, '13:00'::time),
        ('14:00'::time, '16:00'::time), ('16:00'::time, '18:00'::time))),
    CONSTRAINT time_slots_pkey PRIMARY KEY (id),
    CONSTRAINT time_slots_start_time_key UNIQUE (start_time)
);

CREATE TABLE visits (
    id serial NOT NULL,
    customer_id integer NOT NULL,
    appliance_type varchar NOT NULL,
    original_visit_date date NOT NULL,
    current_visit_date date NOT NULL,
    booking_status varchar DEFAULT 'pending' NOT NULL,
    problem_description varchar NOT NULL,
    landmark varchar NOT NULL,
    preferred_slot_id integer NOT NULL,
    urgency varchar DEFAULT 'normal' NOT NULL,
    seed_key varchar,
    updated_at timestamptz DEFAULT now() NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT valid_booking_status CHECK (booking_status IN ('pending', 'confirmed', 'cancelled', 'completed', 'reschedule_requested')),
    CONSTRAINT valid_urgency CHECK (urgency IN ('normal', 'high')),
    CONSTRAINT visits_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES customers(id),
    CONSTRAINT visits_pkey PRIMARY KEY (id),
    CONSTRAINT visits_preferred_slot_id_fkey FOREIGN KEY (preferred_slot_id) REFERENCES time_slots(id),
    CONSTRAINT visits_seed_key_key UNIQUE (seed_key)
);

CREATE TABLE waiting_list (
    id serial NOT NULL,
    customer_id integer NOT NULL,
    appliance_type varchar NOT NULL,
    requested_date date NOT NULL,
    preferred_slot_id integer NOT NULL,
    status varchar DEFAULT 'waiting' NOT NULL,
    seed_key varchar,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT valid_wait_status CHECK (status IN ('waiting', 'promoted', 'cancelled')),
    CONSTRAINT waiting_list_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES customers(id),
    CONSTRAINT waiting_list_pkey PRIMARY KEY (id),
    CONSTRAINT waiting_list_preferred_slot_id_fkey FOREIGN KEY (preferred_slot_id) REFERENCES time_slots(id),
    CONSTRAINT waiting_list_seed_key_key UNIQUE (seed_key)
);

CREATE TABLE schedules (
    id serial NOT NULL,
    visit_id integer NOT NULL,
    technician_id integer NOT NULL,
    slot_id integer NOT NULL,
    scheduled_date date NOT NULL,
    assignment_status varchar DEFAULT 'active' NOT NULL,
    decision_reason varchar NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT schedules_pkey PRIMARY KEY (id),
    CONSTRAINT schedules_slot_id_fkey FOREIGN KEY (slot_id) REFERENCES time_slots(id),
    CONSTRAINT schedules_technician_id_fkey FOREIGN KEY (technician_id) REFERENCES technicians(id),
    CONSTRAINT schedules_visit_id_fkey FOREIGN KEY (visit_id) REFERENCES visits(id),
    CONSTRAINT valid_assignment CHECK (assignment_status IN ('active', 'released', 'cancelled', 'completed'))
);

CREATE TABLE call_sessions (
    call_id uuid NOT NULL,
    visit_id integer NOT NULL,
    state varchar NOT NULL,
    started_at timestamptz DEFAULT now() NOT NULL,
    ended_at timestamptz,
    invalid_attempts integer NOT NULL,
    last_response varchar,
    next_action varchar NOT NULL,
    human_handoff boolean NOT NULL,
    reason varchar,
    CONSTRAINT call_lifecycle CHECK ((((state)::text = 'awaiting_response'::text) = (ended_at IS NULL))),
    CONSTRAINT call_sessions_pkey PRIMARY KEY (call_id),
    CONSTRAINT call_sessions_visit_id_fkey FOREIGN KEY (visit_id) REFERENCES visits(id),
    CONSTRAINT nonnegative_attempts CHECK ((invalid_attempts >= 0)),
    CONSTRAINT uq_session_visit UNIQUE (call_id, visit_id)
);

CREATE TABLE call_responses (
    id serial NOT NULL,
    visit_id integer NOT NULL,
    raw_response varchar NOT NULL,
    response_type varchar NOT NULL,
    attempt_number integer NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    call_id uuid,
    event_id varchar,
    result json,
    CONSTRAINT call_responses_pkey PRIMARY KEY (id),
    CONSTRAINT call_responses_visit_id_fkey FOREIGN KEY (visit_id) REFERENCES visits(id),
    CONSTRAINT fk_response_session FOREIGN KEY (call_id, visit_id) REFERENCES call_sessions(call_id, visit_id),
    CONSTRAINT positive_attempt CHECK ((attempt_number > 0)),
    CONSTRAINT unique_visit_attempt UNIQUE (visit_id, attempt_number),
    CONSTRAINT uq_response_event UNIQUE (event_id),
    CONSTRAINT valid_response CHECK (response_type IN ('confirmed', 'cancelled', 'reschedule', 'no_answer', 'unclear', 'invalid', 'opt_out'))
);

CREATE TABLE transcript_outbox (
    id serial NOT NULL,
    call_id uuid NOT NULL,
    visit_id integer NOT NULL,
    event_id varchar NOT NULL,
    sender varchar NOT NULL,
    message varchar NOT NULL,
    event_type varchar NOT NULL,
    timestamp timestamptz DEFAULT clock_timestamp() NOT NULL,
    sent_at timestamptz,
    CONSTRAINT fk_transcript_session FOREIGN KEY (call_id, visit_id) REFERENCES call_sessions(call_id, visit_id),
    CONSTRAINT transcript_outbox_event_id_key UNIQUE (event_id),
    CONSTRAINT transcript_outbox_pkey PRIMARY KEY (id)
);

CREATE INDEX ix_call_sessions_visit_id ON call_sessions (visit_id);

CREATE UNIQUE INDEX uq_open_call ON call_sessions (visit_id) WHERE (ended_at IS NULL);

CREATE INDEX ix_schedules_visit_id ON schedules (visit_id);

CREATE UNIQUE INDEX uq_active_technician_slot ON schedules (scheduled_date, technician_id, slot_id) WHERE ((assignment_status)::text = 'active'::text);

CREATE UNIQUE INDEX uq_active_visit ON schedules (visit_id) WHERE ((assignment_status)::text = 'active'::text);

CREATE INDEX ix_pending_transcripts ON transcript_outbox (id) WHERE (sent_at IS NULL);

CREATE INDEX ix_visits_current_visit_date ON visits (current_visit_date);

CREATE INDEX ix_visits_customer_id ON visits (customer_id);

CREATE INDEX ix_queue ON waiting_list (requested_date, status, created_at, id);

CREATE INDEX ix_waiting_list_customer_id ON waiting_list (customer_id);
