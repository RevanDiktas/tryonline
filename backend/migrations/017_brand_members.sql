-- 017: logins that may view a brand's store besides its owner.
--
-- brands.user_id stays the single owner (webhooks, the Shopify token and garments all key on it).
-- A row here lets another login read that store's dashboard and chat, without owning it:
-- role 'viewer' cannot decide actions, start runs, list data exports or edit garments.
-- get_brand_scope (backend/app/api/deps.py) reads this table; /api/brand/me lists the stores.
--
-- Service role only (RLS on, no policies), like the other pipeline tables: the browser never
-- reads it directly, the backend does after checking the login.

CREATE TABLE IF NOT EXISTS brand_members (
  brand_id   uuid NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  user_id    uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  role       text NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (brand_id, user_id)
);
CREATE INDEX IF NOT EXISTS brand_members_user_idx ON brand_members (user_id);

ALTER TABLE brand_members ENABLE ROW LEVEL SECURITY;
