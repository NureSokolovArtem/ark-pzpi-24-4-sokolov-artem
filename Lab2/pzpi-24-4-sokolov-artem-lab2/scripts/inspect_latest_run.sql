SET TIME ZONE 'UTC';

SELECT r.id AS run_id, n.code AS node, e.kind,
       e.occurred_at, e.ingested_at,
       round(extract(epoch FROM (e.ingested_at - e.occurred_at))::numeric, 3) AS delay_seconds
FROM delivery_events AS e
JOIN runs AS r ON r.id = e.run_id
JOIN nodes AS n ON n.id = e.node_id
WHERE r.id = (SELECT max(id) FROM runs)
ORDER BY n.code, e.ingested_at;

SELECT count(*) AS stored_events
FROM delivery_events
WHERE run_id = (SELECT max(id) FROM runs);
