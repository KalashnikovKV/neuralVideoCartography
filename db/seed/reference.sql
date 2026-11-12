-- Reference data (fixed lists). `nvc-service migrate` runs this file after the migrations;
-- it can run any number of times: existing rows are updated, nothing is duplicated.
-- Rejection messages are the texts the phone and the browser show; keep them in one phrase.

INSERT INTO job_statuses (code, title, is_final) VALUES
    ('queued',  'В очереди',  false),
    ('running', 'Собирается', false),
    ('success', 'Готово',     true),
    ('fail',    'Отказ',      true)
ON CONFLICT (code) DO UPDATE SET title = EXCLUDED.title, is_final = EXCLUDED.is_final;

INSERT INTO failure_reasons (code, message, fault) VALUES
    ('no_poses',      'В съёмке нет поз камеры: пересними участок.',                            'capture'),
    ('bad_poses',     'Позы камеры повреждены или не совпадают с видео: пересними участок.',     'capture'),
    ('bad_depth',     'Кадры глубины LiDAR повреждены или не совпадают с видео.',                'capture'),
    ('no_zone',       'Зона 80×80 см не найдена в съёмке: обойди участок ещё раз.',              'capture'),
    ('no_surface',    'Не удалось восстановить поверхность: пересними участок медленнее.',       'capture'),
    ('timeout',       'Сборка не уложилась в отведённое время: пересними участок короче.',       'capture'),
    ('not_walkable',  'Съёмка не дала проходимой поверхности: пересними участок.',               'capture'),
    ('over_budget',   'Карта не уложилась в игровой бюджет, пакет не выдан.',                    'capture'),
    ('service_error', 'Сборка прервалась из-за ошибки сервиса. Отправь съёмку ещё раз позже.',   'service')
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
