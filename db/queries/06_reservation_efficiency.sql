-- 06. Эффективность бронирований.
-- Количество броней по статусам, среднее время ожидания (до готовности и до выдачи)
-- и конверсия в выдачу: fulfilled / (fulfilled + cancelled + expired).
-- Использует: reservations. Работает и на пустой таблице (одна строка с нулями).
WITH agg AS (
    SELECT
        count(*) AS total,
        count(*) FILTER (WHERE status = 'waiting') AS waiting,
        count(*) FILTER (WHERE status = 'ready') AS ready,
        count(*) FILTER (WHERE status = 'fulfilled') AS fulfilled,
        count(*) FILTER (WHERE status = 'cancelled') AS cancelled,
        count(*) FILTER (WHERE status = 'expired') AS expired,
        avg(EXTRACT(EPOCH FROM (ready_at - created_at)) / 3600.0)
            FILTER (WHERE ready_at IS NOT NULL) AS avg_wait_hours_to_ready,
        avg(EXTRACT(EPOCH FROM (closed_at - created_at)) / 3600.0)
            FILTER (WHERE status = 'fulfilled' AND closed_at IS NOT NULL) AS avg_wait_hours_to_fulfill
    FROM reservations
)
SELECT
    total,
    waiting,
    ready,
    fulfilled,
    cancelled,
    expired,
    round(COALESCE(avg_wait_hours_to_ready, 0)::numeric, 2) AS avg_wait_hours_to_ready,
    round(COALESCE(avg_wait_hours_to_fulfill, 0)::numeric, 2) AS avg_wait_hours_to_fulfill,
    CASE
        WHEN fulfilled + cancelled + expired > 0
            THEN round(fulfilled::numeric / (fulfilled + cancelled + expired), 4)
        ELSE 0
    END AS conversion_rate
FROM agg;
