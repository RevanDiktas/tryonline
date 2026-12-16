-- 016: Shopify's own visitor id (web pixel event.clientId) paired with the widget visitor id.
--
-- Our visitor id (tryon_vid) lives in the store's localStorage, which Safari clears after 7
-- days without a visit. Shopify's analytics cookie lasts longer. The TryOn Web Pixel reports
-- the pair on page views of a widget visitor (POST /api/events/client-link) and sends the
-- client id with every checkout, so a checkout whose storage lost tryon_vid still finds its
-- widget visitor. The pixel runs only with analytics consent (Shopify gates it), and the
-- server also requires the visitor's latest consent_log row to say analytics=true.
--
-- Service role only (RLS on, no policies), like the other pipeline tables. Removed by
-- customers/redact (by visitor) and shop/redact; purged 13 months after last seen.

CREATE TABLE IF NOT EXISTS shopify_client_links (
  shop_domain   text NOT NULL,
  client_id     text NOT NULL,        -- Shopify's event.clientId
  visitor_id    text NOT NULL,        -- our tryon_vid
  first_seen_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shop_domain, client_id, visitor_id)
);
CREATE INDEX IF NOT EXISTS shopify_client_links_lookup_idx
  ON shopify_client_links (shop_domain, client_id, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS shopify_client_links_visitor_idx
  ON shopify_client_links (shop_domain, visitor_id);
CREATE INDEX IF NOT EXISTS shopify_client_links_seen_idx
  ON shopify_client_links (last_seen_at);
ALTER TABLE shopify_client_links ENABLE ROW LEVEL SECURITY;

-- The client id a checkout reported, kept on the link for audit.
ALTER TABLE checkout_links ADD COLUMN IF NOT EXISTS client_id text;

-- Retention: same function as 013, plus the new table.
CREATE OR REPLACE FUNCTION purge_expired_pipeline_data() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE a int; b int; c int; d int;
BEGIN
  DELETE FROM interaction_points  WHERE created_at < now() - interval '180 days';                    GET DIAGNOSTICS a = ROW_COUNT;
  DELETE FROM session_body_inputs WHERE created_at < now() - interval '24 months' AND user_id IS NULL; GET DIAGNOSTICS b = ROW_COUNT;
  DELETE FROM consent_log         WHERE created_at < now() - interval '36 months';                   GET DIAGNOSTICS c = ROW_COUNT;
  DELETE FROM shopify_client_links WHERE last_seen_at < now() - interval '13 months';                GET DIAGNOSTICS d = ROW_COUNT;
  UPDATE compliance_requests SET export = NULL, customer_id = NULL
    WHERE (export IS NOT NULL OR customer_id IS NOT NULL) AND topic = 'customers/data_request'
    AND (fetched_at IS NOT NULL OR created_at < now() - interval '30 days');
  RETURN jsonb_build_object('interaction_points', a, 'session_body_inputs', b, 'consent_log', c,
                            'shopify_client_links', d);
END $$;
REVOKE ALL ON FUNCTION purge_expired_pipeline_data() FROM PUBLIC, anon, authenticated;
