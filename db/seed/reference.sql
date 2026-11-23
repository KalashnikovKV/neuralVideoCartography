-- Reference data (fixed lists). `nvc-service migrate` runs this file after the migrations;
-- it can run any number of times: existing rows are updated, nothing is duplicated.
-- Rejection messages are the texts the phone and the browser show: what went wrong, then what
-- to do; at most 120 characters.

INSERT INTO job_statuses (code, title, is_final) VALUES
    ('queued',  'Queued',   false),
    ('running', 'Building', false),
    ('success', 'Ready',    true),
    ('fail',    'Failed',   true)
ON CONFLICT (code) DO UPDATE SET title = EXCLUDED.title, is_final = EXCLUDED.is_final;

INSERT INTO failure_reasons (code, message, fault) VALUES
    ('no_poses',       'The capture has no camera poses. Scan the place again.',                                'capture'),
    ('bad_poses',      'The camera poses are damaged or do not match the video. Scan the place again.',         'capture'),
    ('bad_metadata',   'The capture details from the phone are damaged. Scan the place again.',                  'capture'),
    ('bad_depth',      'The LiDAR depth frames are damaged or do not match the video. Scan the place again.',   'capture'),
    ('no_zone',        'The 80 × 80 cm zone was not found. Walk a full circle around the zone and scan again.', 'capture'),
    ('no_surface',     'The surface could not be rebuilt. Scan the place again, moving more slowly.',           'capture'),
    ('timeout',        'The build took too long. Scan the place again with a shorter recording.',               'capture'),
    ('not_walkable',   'The capture did not give a surface a character can walk on. Scan the place again.',     'capture'),
    ('over_budget',    'The map is too detailed for a game, so no package was made. Scan the place again.',     'capture'),
    ('service_error',  'The build stopped because of a service error. Send the same capture again later.',      'service')
ON CONFLICT (code) DO UPDATE SET message = EXCLUDED.message, fault = EXCLUDED.fault;

INSERT INTO artifact_kinds (name, media_type, in_package, description) VALUES
    ('map.glb',       'model/gltf-binary', true,  'Visual mesh: the part of the map the player sees'),
    ('collision.glb', 'model/gltf-binary', true,  'Collision mesh: invisible simplified surface the character walks on'),
    ('manifest.json', 'application/json',  true,  'Units, axes, centring, scale and reconstruction method'),
    ('bounds.json',   'application/json',  true,  'Bounding box of the map in sensor meters'),
    ('report.json',   'application/json',  true,  'Build report: status, metrics, warnings'),
    ('frame.jpg',     'image/jpeg',        false, 'Photo from the capture shown next to the map in the browser'),
    ('frame.json',    'application/json',  false, 'Camera of the photo in map coordinates'),
    ('package.zip',   'application/zip',   false, 'The five package files in one archive for download')
ON CONFLICT (name) DO UPDATE SET
    media_type = EXCLUDED.media_type,
    in_package = EXCLUDED.in_package,
    description = EXCLUDED.description;

INSERT INTO quality_checks (code, title, rule) VALUES
    ('Q1',     'Honest status',     'Status is success or fail; the method is never placeholder'),
    ('Q2',     'Visual budget',     'map.glb has at most 50 000 triangles'),
    ('Q3',     'Collision budget',  'collision.glb has at least 100 faces and at most 25% of the visual faces'),
    ('Q4',     'File size',         'map.glb at most 25 MB, collision.glb at most 8 MB'),
    ('Q5',     'Loads as a mesh',   'Both GLB files load as a triangle mesh'),
    ('METERS', 'Real size',         'Sensor meters, Y up, centroid at the origin, geometry scale 1'),
    ('ZONE',   'Zone size',         'Both horizontal sides are at most 80 cm')
ON CONFLICT (code) DO UPDATE SET title = EXCLUDED.title, rule = EXCLUDED.rule;
