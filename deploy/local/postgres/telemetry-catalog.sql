INSERT INTO telemetry.scope (id, code) VALUES (:'scope', 'local') ON CONFLICT DO NOTHING;
INSERT INTO telemetry.dataset (scope_id, id, code)
SELECT :'scope', gen_random_uuid(), 'local'
WHERE NOT EXISTS (SELECT FROM telemetry.dataset WHERE scope_id = :'scope');
INSERT INTO telemetry.bucket_alias (scope_id, alias, dataset_id)
SELECT scope_id, :'alias', id FROM telemetry.dataset WHERE scope_id = :'scope' LIMIT 1
ON CONFLICT DO NOTHING;
