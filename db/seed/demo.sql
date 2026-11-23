-- Demo data: four phones, 25 captures with one job each, links, sessions, erasure requests.
-- Covers every job status, every rejection reason and the edge cases of docs/database.md
-- (budget limits, retention boundary, stale and requeued jobs, used and expired links).
-- Loaded by `nvc-service seed-demo` as the application role, so it also shows that the
-- application rights are enough. Fixed keys make it repeatable: the old demo rows go first.
-- For local and demo databases only; the API cannot serve the demo files (there are none).

DELETE FROM owners WHERE id IN (
    'd0000000-0000-4000-8000-000000000001', 'd0000000-0000-4000-8000-000000000002',
    'd0000000-0000-4000-8000-000000000003', 'd0000000-0000-4000-8000-000000000004'
);

INSERT INTO owners (id, kind, key_hash, created_at)
SELECT
    ('d0000000-0000-4000-8000-00000000000' || n)::uuid,
    'device',
    encode(sha256(convert_to('demo-device-key-' || n, 'UTF8')), 'hex'),
    now() - interval '200 days'
FROM generate_series(1, 4) AS n;

-- The reference owner exists once; the test link below belongs to it.
INSERT INTO owners (kind, created_at)
SELECT 'reference', now() - interval '200 days'
WHERE NOT EXISTS (SELECT 1 FROM owners WHERE kind = 'reference');

DO $$
DECLARE
    plan record;
    job text;
    capture bigint;
    created timestamptz;
    visual integer;
    collision integer;
BEGIN
    FOR plan IN
        SELECT * FROM (VALUES
            --  n  phone  outcome          reason           age            last opened      video s  depth
            ( 1, 1, 'success',       NULL,            '2 days',      '0 days',        18.40,  88),
            ( 2, 1, 'success',       NULL,            '5 days',      '1 day',         29.90, 140),  -- exactly at every budget
            ( 3, 1, 'success',       NULL,            '9 days',      '3 days',        10.00,  47),  -- minimum collision mesh
            ( 4, 1, 'success',       NULL,            '40 days',     '20 days',       21.70, 103),
            ( 5, 2, 'success',       NULL,            '60 days',     '30 days',       15.20,  71),
            ( 6, 2, 'success',       NULL,            '95 days',     '89 days',       24.00, 115),  -- kept: 89 < 90 days
            ( 7, 2, 'success',       NULL,            '130 days',    '120 days',      19.50,  92),  -- purge removes it
            ( 8, 3, 'success',       NULL,            '140 days',    '121 days',      12.30,  60),  -- purge removes it
            ( 9, 3, 'success',       NULL,            '1 day',       '0 days',        26.10, 125),
            (10, 3, 'success',       NULL,            '3 hours',     '0 days',        16.80,  80),
            (11, 1, 'fail',          'no_poses',      '4 days',      '4 days',        14.00,  66),
            (12, 1, 'fail',          'bad_poses',     '6 days',      '6 days',        17.30,  82),
            (13, 2, 'fail',          'bad_depth',     '7 days',      '7 days',        20.10,   0),  -- no depth frames
            (14, 2, 'fail',          'no_zone',       '8 days',      '8 days',        11.80,  55),
            (15, 3, 'fail',          'no_surface',    '10 days',     '10 days',       13.40,  63),
            (16, 3, 'fail',          'timeout',       '12 days',     '12 days',       31.20, 150),  -- longer than the phone allows
            (17, 4, 'fail',          'not_walkable',  '14 days',     '14 days',       22.60, 108),
            (18, 4, 'fail',          'over_budget',   '15 days',     '15 days',       28.00, 134),
            (19, 4, 'fail',          'service_error', '16 days',     '16 days',       19.90,  95),
            (20, 4, 'requeued',      'service_error', '1 day',       '0 days',        17.70,  85),  -- sent again after a service error
            (21, 1, 'running',       NULL,            '3 minutes',   '0 days',        16.00,  77),
            (22, 2, 'stale',         NULL,            '2 hours',     '0 days',        18.00,  86),  -- worker stopped mid-build
            (23, 3, 'queued',        NULL,            '1 minute',    '0 days',        20.00,  96),
            (24, 4, 'queued',        NULL,            '30 seconds',  '0 days',        12.00,  58),
            (25, 1, 'fail',          'bad_metadata',  '5 days',      '5 days',        16.40,  79)
        ) AS p (n, phone, outcome, reason, age, opened, duration, depth)
    LOOP
        job := 'job_dddd' || lpad(to_hex(plan.n), 8, '0');
        created := now() - plan.age::interval;

        INSERT INTO captures (owner_id, sha256, size_bytes, duration_sec, video_width, video_height,
                              depth_frames, storage_key, uploaded_at)
        VALUES (('d0000000-0000-4000-8000-00000000000' || plan.phone)::uuid,
                encode(sha256(convert_to('demo-capture-' || plan.n, 'UTF8')), 'hex'),
                35000000 + plan.n * 1700003,
                plan.duration, 1920, 1440, plan.depth,
                'captures/' || job || '.zip',
                created)
        RETURNING id INTO capture;

        INSERT INTO jobs (id, capture_id, created_at, last_opened_at)
        VALUES (job, capture, created, now() - plan.opened::interval);

        CONTINUE WHEN plan.outcome = 'queued';

        UPDATE jobs
        SET status = 'running', attempts = 1,
            started_at = CASE WHEN plan.outcome = 'running' THEN now() - interval '1 minute'
                              ELSE created + interval '20 seconds' END
        WHERE id = job;

        IF plan.outcome = 'success' THEN
            visual := CASE plan.n WHEN 2 THEN 50000 WHEN 3 THEN 400 ELSE 28000 + plan.n * 731 END;
            collision := CASE plan.n WHEN 2 THEN 12500 WHEN 3 THEN 100 ELSE 5000 + plan.n * 97 END;
            INSERT INTO job_metrics (job_id, visual_triangles, collision_triangles, map_bytes,
                                     collision_bytes, zone_x_m, zone_z_m, height_m, coverage, frame_count)
            VALUES (job, visual, collision,
                    CASE plan.n WHEN 2 THEN 26214400 ELSE visual * 61 END,
                    CASE plan.n WHEN 2 THEN 8388608 ELSE collision * 58 END,
                    CASE plan.n WHEN 2 THEN 0.800 ELSE 0.760 + plan.n * 0.003 END,
                    CASE plan.n WHEN 2 THEN 0.800 ELSE 0.740 + plan.n * 0.004 END,
                    0.050 + plan.n * 0.011,
                    0.820 + plan.n * 0.012,
                    (plan.duration * 30)::integer);
            IF plan.n IN (1, 4, 9) THEN
                INSERT INTO job_warnings (job_id, position, message) VALUES
                    (job, 0, 'Part of the zone edge was seen in fewer than 5 frames'),
                    (job, 1, 'Depth holes were filled in 3% of the surface');
            END IF;
            INSERT INTO job_checks (job_id, check_code, passed, detail)
            SELECT job, code, true, 'within the rule' FROM quality_checks;
            INSERT INTO artifacts (job_id, kind, storage_key, size_bytes, sha256, created_at)
            SELECT job, k.name, 'packages/' || job || '/' || k.name,
                   CASE k.name
                       WHEN 'map.glb' THEN (SELECT map_bytes FROM job_metrics WHERE job_id = job)
                       WHEN 'collision.glb' THEN (SELECT collision_bytes FROM job_metrics WHERE job_id = job)
                       WHEN 'frame.jpg' THEN 184320
                       WHEN 'package.zip' THEN 9000000 + plan.n * 1000
                       ELSE 1200 + plan.n
                   END,
                   encode(sha256(convert_to(job || '/' || k.name, 'UTF8')), 'hex'),
                   created + interval '4 minutes'
            FROM artifact_kinds k;
            UPDATE jobs
            SET status = 'success', method = 'metric_depth_fusion',
                finished_at = created + interval '4 minutes'
            WHERE id = job;

        ELSIF plan.outcome IN ('fail', 'requeued') THEN
            IF plan.reason = 'over_budget' THEN
                INSERT INTO job_checks (job_id, check_code, passed, detail)
                SELECT job, code, code <> 'Q2',
                       CASE code WHEN 'Q2' THEN '61 204 triangles > 50 000' ELSE 'within the rule' END
                FROM quality_checks;
            END IF;
            UPDATE jobs
            SET status = 'fail', failure_code = plan.reason,
                method = CASE WHEN plan.reason IN ('not_walkable', 'over_budget')
                              THEN 'metric_depth_fusion' END,
                detail = 'demo: ' || plan.reason,
                finished_at = created + interval '3 minutes'
            WHERE id = job;
            IF plan.outcome = 'requeued' THEN
                UPDATE jobs
                SET status = 'queued', attempts = 0, failure_code = NULL, detail = NULL,
                    method = NULL, started_at = NULL, finished_at = NULL
                WHERE id = job;
            END IF;

        ELSIF plan.outcome = 'stale' THEN
            UPDATE jobs SET started_at = now() - interval '110 minutes' WHERE id = job;
        END IF;
    END LOOP;
END
$$;

-- Browser links: active, used (with a live session), expired, and an old used one whose
-- session has ended; a replaced test link of the reference owner.
INSERT INTO links (token_hash, owner_id, kind, created_at, expires_at, used_at) VALUES
    (encode(sha256(convert_to('demo-link-active', 'UTF8')), 'hex'),
     'd0000000-0000-4000-8000-000000000001', 'once',
     now() - interval '2 minutes', now() + interval '8 minutes', NULL),
    (encode(sha256(convert_to('demo-link-used', 'UTF8')), 'hex'),
     'd0000000-0000-4000-8000-000000000001', 'once',
     now() - interval '1 day', now() - interval '1 day' + interval '10 minutes',
     now() - interval '1 day' + interval '1 minute'),
    (encode(sha256(convert_to('demo-link-expired', 'UTF8')), 'hex'),
     'd0000000-0000-4000-8000-000000000002', 'once',
     now() - interval '3 days', now() - interval '3 days' + interval '10 minutes', NULL),
    (encode(sha256(convert_to('demo-link-old', 'UTF8')), 'hex'),
     'd0000000-0000-4000-8000-000000000003', 'once',
     now() - interval '10 days', now() - interval '10 days' + interval '10 minutes',
     now() - interval '10 days' + interval '2 minutes');

INSERT INTO links (token_hash, owner_id, kind, created_at, revoked_at)
SELECT encode(sha256(convert_to('demo-test-link-replaced', 'UTF8')), 'hex'), id, 'test',
       now() - interval '30 days', now() - interval '20 days'
FROM owners WHERE kind = 'reference'
ON CONFLICT (token_hash) DO NOTHING;

INSERT INTO sessions (token_hash, link_hash, created_at, expires_at) VALUES
    (encode(sha256(convert_to('demo-session-live', 'UTF8')), 'hex'),
     encode(sha256(convert_to('demo-link-used', 'UTF8')), 'hex'),
     now() - interval '1 day' + interval '1 minute', now() + interval '6 days'),
    (encode(sha256(convert_to('demo-session-ended', 'UTF8')), 'hex'),
     encode(sha256(convert_to('demo-link-old', 'UTF8')), 'hex'),
     now() - interval '10 days' + interval '2 minutes', now() - interval '3 days');

-- Erasure requests: open, overdue (older than 30 days, not done) and done. They are a log:
-- the application cannot delete them, so a repeated run adds only the missing ones.
INSERT INTO erasure_requests (email, job_id, received_at, done_at, captures_deleted)
SELECT r.email, r.job_id, now() - r.received::interval,
       now() - r.done::interval, r.deleted
FROM (VALUES
    ('anya.dev@example.com',   'job_dddd00000001', '3 days',  NULL,      NULL),
    ('max.builds@example.org', 'job_dddd00000005', '35 days', NULL,      NULL),
    ('jam.team@example.net',   'job_0123456789ab', '40 days', '20 days', 1)
) AS r (email, job_id, received, done, deleted)
WHERE NOT EXISTS (SELECT 1 FROM erasure_requests e WHERE e.email = r.email AND e.job_id = r.job_id);
