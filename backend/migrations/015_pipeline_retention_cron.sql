-- 015 (opt-in): run the retention purge daily with pg_cron. Needs the pg_cron extension
-- enabled on the project (available, not installed as of 2026-12-05). Without it, the
-- backend's daily run calls purge_expired_pipeline_data() instead.
CREATE EXTENSION IF NOT EXISTS pg_cron;
SELECT cron.schedule('pipeline-retention', '17 3 * * *', $$SELECT purge_expired_pipeline_data()$$);
