--liquibase formatted sql

--changeset axion:001-run-storage
CREATE TABLE axion_junctions (
    id text PRIMARY KEY
);

CREATE TABLE axion_lanes (
    junction_id text NOT NULL REFERENCES axion_junctions (id),
    approach text NOT NULL CHECK (approach IN ('north', 'east', 'south', 'west')),
    lane_id text NOT NULL,
    PRIMARY KEY (junction_id, approach)
);

CREATE TABLE axion_runs (
    id uuid PRIMARY KEY,
    experiment jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('running', 'cancelling', 'completed', 'cancelled', 'failed')),
    created_at timestamptz NOT NULL,
    request_id text NOT NULL,
    finished_at timestamptz,
    failure_reason text,
    snapshot jsonb
);
CREATE INDEX axion_runs_created_at_idx ON axion_runs (created_at DESC);

CREATE TABLE axion_observations (
    run_id uuid NOT NULL REFERENCES axion_runs (id),
    time_seconds integer NOT NULL CHECK (time_seconds >= 0),
    junction_id text NOT NULL,
    approach text NOT NULL,
    vehicles integer NOT NULL CHECK (vehicles >= 0),
    queued integer NOT NULL CHECK (queued BETWEEN 0 AND vehicles),
    wait_seconds double precision NOT NULL CHECK (wait_seconds >= 0),
    signal_state text NOT NULL,
    arrivals integer NOT NULL CHECK (arrivals >= 0),
    source text NOT NULL,
    age_seconds double precision NOT NULL CHECK (age_seconds >= 0),
    quality double precision NOT NULL CHECK (quality BETWEEN 0 AND 1),
    PRIMARY KEY (run_id, time_seconds, junction_id, approach),
    FOREIGN KEY (junction_id, approach) REFERENCES axion_lanes (junction_id, approach)
);

CREATE TABLE axion_decisions (
    run_id uuid NOT NULL REFERENCES axion_runs (id),
    sequence integer NOT NULL,
    time_seconds integer NOT NULL,
    junction_id text NOT NULL REFERENCES axion_junctions (id),
    controller text NOT NULL,
    phase text NOT NULL,
    signal_state text NOT NULL,
    expected_duration_seconds double precision NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (run_id, sequence)
);

CREATE TABLE axion_incidents (
    run_id uuid NOT NULL REFERENCES axion_runs (id),
    sequence integer NOT NULL,
    kind text NOT NULL,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (run_id, sequence)
);

CREATE TABLE axion_results (
    run_id uuid PRIMARY KEY REFERENCES axion_runs (id),
    summary jsonb NOT NULL
);

INSERT INTO axion_junctions (id) VALUES ('junction');
INSERT INTO axion_lanes (junction_id, approach, lane_id) VALUES
    ('junction', 'north', 'north_in_0'),
    ('junction', 'east', 'east_in_0'),
    ('junction', 'south', 'south_in_0'),
    ('junction', 'west', 'west_in_0');

GRANT SELECT ON axion_junctions, axion_lanes TO axion_runtime;
GRANT SELECT, INSERT, UPDATE ON axion_runs, axion_results TO axion_runtime;
GRANT SELECT, INSERT ON axion_observations, axion_decisions, axion_incidents TO axion_runtime;

--changeset axion:002-grid-junctions
INSERT INTO axion_junctions (id) VALUES ('nw'), ('ne'), ('sw'), ('se');
INSERT INTO axion_lanes (junction_id, approach, lane_id) VALUES
    ('nw', 'north', 'north_west_in_0'),
    ('nw', 'east', 'ne_to_nw_0'),
    ('nw', 'south', 'sw_to_nw_0'),
    ('nw', 'west', 'west_north_in_0'),
    ('ne', 'north', 'north_east_in_0'),
    ('ne', 'east', 'east_north_in_0'),
    ('ne', 'south', 'se_to_ne_0'),
    ('ne', 'west', 'nw_to_ne_0'),
    ('sw', 'north', 'nw_to_sw_0'),
    ('sw', 'east', 'se_to_sw_0'),
    ('sw', 'south', 'south_west_in_0'),
    ('sw', 'west', 'west_south_in_0'),
    ('se', 'north', 'ne_to_se_0'),
    ('se', 'east', 'east_south_in_0'),
    ('se', 'south', 'south_east_in_0'),
    ('se', 'west', 'sw_to_se_0');
