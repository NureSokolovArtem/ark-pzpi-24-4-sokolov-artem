SELECT r.id AS run_id, r.finish_reason, r.started_at, r.deadline_at, r.finished_at,
       n.code AS node, e.kind, e.event_id, e.occurred_at, e.ingested_at, e.late
FROM runs AS r
JOIN delivery_events AS e ON e.run_id = r.id
JOIN nodes AS n ON n.id = e.node_id
WHERE r.id = (SELECT max(id) FROM runs)
ORDER BY e.ingested_at, e.id;
