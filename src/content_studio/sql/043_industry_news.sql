-- v43: Industry news Intelligence & Trending Content Engine.
--
-- Strictly additive and idempotent: migrate.run() executes every file in app/sql/ on startup,
-- so every statement below is safe to run repeatedly.
--
-- Tenant isolation: every table carries `org_id BIGINT NOT NULL DEFAULT 1 REFERENCES
-- organisations(id)`, matching migrations 012+ (see app/orgs.py).

-- ---------------------------------------------------------------------------------------------
-- A. industry_news_sources: configurable RSS / Atom / JSON feed registry & health tracking
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS industry_news_sources (
  id                     BIGSERIAL PRIMARY KEY,
  org_id                 BIGINT NOT NULL DEFAULT 1 REFERENCES organisations(id),
  name                   TEXT NOT NULL,
  slug                   TEXT NOT NULL,
  feed_url               TEXT NOT NULL,
  feed_type              TEXT NOT NULL DEFAULT 'rss'
                         CHECK (feed_type IN ('rss', 'atom', 'json')),
  publisher              TEXT NOT NULL,
  category               TEXT NOT NULL DEFAULT 'general',
  tier                   SMALLINT NOT NULL DEFAULT 2 CHECK (tier IN (1, 2, 3)),
  reliability_weight     NUMERIC(4, 3) NOT NULL DEFAULT 0.700
                         CHECK (reliability_weight >= 0.0 AND reliability_weight <= 1.0),
  enabled                BOOLEAN NOT NULL DEFAULT true,
  is_primary_source      BOOLEAN NOT NULL DEFAULT false,
  fetch_interval_seconds INTEGER NOT NULL DEFAULT 600
                         CHECK (fetch_interval_seconds >= 60 AND fetch_interval_seconds <= 86400),
  etag                   TEXT,
  last_modified          TEXT,
  last_fetched_at        TIMESTAMPTZ,
  last_success_at        TIMESTAMPTZ,
  last_error             TEXT,
  last_http_status       INTEGER,
  total_articles         INTEGER NOT NULL DEFAULT 0 CHECK (total_articles >= 0),
  failed_fetches         INTEGER NOT NULL DEFAULT 0 CHECK (failed_fetches >= 0),
  retry_after_until      TIMESTAMPTZ,
  created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_news_sources_org_slug
  ON industry_news_sources (org_id, slug);
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_news_sources_org_url
  ON industry_news_sources (org_id, feed_url);
CREATE INDEX IF NOT EXISTS idx_industry_news_sources_due
  ON industry_news_sources (org_id, enabled, last_fetched_at);

-- ---------------------------------------------------------------------------------------------
-- B. industry_news_items: individual normalized articles (headlines & permitted excerpts only)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS industry_news_items (
  id               BIGSERIAL PRIMARY KEY,
  org_id           BIGINT NOT NULL DEFAULT 1 REFERENCES organisations(id),
  source_id        BIGINT NOT NULL REFERENCES industry_news_sources(id) ON DELETE CASCADE,
  external_id      TEXT,
  title            TEXT NOT NULL,
  description      TEXT NOT NULL DEFAULT '',
  canonical_url    TEXT NOT NULL,
  author           TEXT,
  image_url        TEXT,
  published_at     TIMESTAMPTZ,
  discovered_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  content_hash     TEXT NOT NULL,
  normalized_title TEXT NOT NULL,
  language         TEXT NOT NULL DEFAULT 'en',
  category         TEXT,
  categories       TEXT[] NOT NULL DEFAULT '{}',
  asset_symbols    TEXT[] NOT NULL DEFAULT '{}',
  metadata         JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_news_items_org_url
  ON industry_news_items (org_id, canonical_url);
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_news_items_source_ext
  ON industry_news_items (source_id, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_industry_news_items_hash
  ON industry_news_items (org_id, content_hash);
CREATE INDEX IF NOT EXISTS idx_industry_news_items_norm_title
  ON industry_news_items (org_id, normalized_title);
CREATE INDEX IF NOT EXISTS idx_industry_news_items_published
  ON industry_news_items (org_id, published_at DESC NULLS LAST, id DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_items_assets
  ON industry_news_items USING gin (asset_symbols);

-- ---------------------------------------------------------------------------------------------
-- C. industry_news_stories: deduplicated / clustered events with separate trend & relevance scores
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS industry_news_stories (
  id                        BIGSERIAL PRIMARY KEY,
  org_id                    BIGINT NOT NULL DEFAULT 1 REFERENCES organisations(id),
  primary_title             TEXT NOT NULL,
  summary                   TEXT NOT NULL DEFAULT '',
  category                  TEXT NOT NULL DEFAULT 'Industry News',
  categories                TEXT[] NOT NULL DEFAULT '{}',
  subcategory               TEXT NOT NULL DEFAULT '',
  primary_asset             TEXT,
  asset_symbols             TEXT[] NOT NULL DEFAULT '{}',
  keywords                  TEXT[] NOT NULL DEFAULT '{}',
  entities                  TEXT[] NOT NULL DEFAULT '{}',
  event_type                TEXT NOT NULL DEFAULT 'news',
  sentiment                 TEXT NOT NULL DEFAULT 'neutral'
                            CHECK (sentiment IN ('positive', 'negative', 'neutral', 'mixed')),
  sentiment_confidence      NUMERIC(4, 3) NOT NULL DEFAULT 0.500
                            CHECK (sentiment_confidence >= 0.0 AND sentiment_confidence <= 1.0),
  classification_provenance TEXT NOT NULL DEFAULT 'deterministic',
  first_seen_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  latest_seen_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  article_count             INTEGER NOT NULL DEFAULT 1 CHECK (article_count >= 0),
  independent_source_count  INTEGER NOT NULL DEFAULT 1 CHECK (independent_source_count >= 0),
  trend_score               NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                            CHECK (trend_score >= 0.0 AND trend_score <= 100.0),
  trend_label               TEXT NOT NULL DEFAULT 'normal'
                            CHECK (trend_label IN ('breaking', 'trending', 'hot', 'rising',
                                                   'developing', 'normal')),
  trend_direction           TEXT NOT NULL DEFAULT 'stable'
                            CHECK (trend_direction IN ('rising', 'stable', 'declining')),
  trend_components          JSONB NOT NULL DEFAULT '{}'::jsonb,
  relevance_score           NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                            CHECK (relevance_score >= 0.0 AND relevance_score <= 100.0),
  relevance_components      JSONB NOT NULL DEFAULT '{}'::jsonb,
  importance_score          NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                            CHECK (importance_score >= 0.0 AND importance_score <= 100.0),
  confidence_score          NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                            CHECK (confidence_score >= 0.0 AND confidence_score <= 100.0),
  status                    TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'archived')),
  breaking                  BOOLEAN NOT NULL DEFAULT false,
  verified                  BOOLEAN NOT NULL DEFAULT false,
  verification_status       TEXT NOT NULL DEFAULT 'unverified'
                            CHECK (verification_status IN ('unverified', 'needs_review',
                                                           'corroborated', 'disputed',
                                                           'verified', 'archived')),
  evidence_urls             TEXT[] NOT NULL DEFAULT '{}',
  supporting_claims         JSONB NOT NULL DEFAULT '[]'::jsonb,
  contradictory_claims      JSONB NOT NULL DEFAULT '[]'::jsonb,
  verification_notes        TEXT NOT NULL DEFAULT '',
  editorial_notes           TEXT NOT NULL DEFAULT '',
  reviewed_by               BIGINT REFERENCES users(id) ON DELETE SET NULL,
  reviewed_at               TIMESTAMPTZ,
  verified_by               BIGINT REFERENCES users(id) ON DELETE SET NULL,
  verified_at               TIMESTAMPTZ,
  content_item_ids          BIGINT[] NOT NULL DEFAULT '{}',
  video_project_ids         BIGINT[] NOT NULL DEFAULT '{}',
  last_used_in_autopilot_at TIMESTAMPTZ,
  created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_industry_news_stories_trend
  ON industry_news_stories (org_id, status, trend_score DESC, latest_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_relevance
  ON industry_news_stories (org_id, status, relevance_score DESC, trend_score DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_breaking
  ON industry_news_stories (org_id, status, breaking, trend_score DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_verification
  ON industry_news_stories (org_id, verification_status, trend_score DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_category
  ON industry_news_stories (org_id, status, category, trend_score DESC);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_assets
  ON industry_news_stories USING gin (asset_symbols);
CREATE INDEX IF NOT EXISTS idx_industry_news_stories_categories
  ON industry_news_stories USING gin (categories);

-- ---------------------------------------------------------------------------------------------
-- D. industry_news_story_items: many-to-many story <-> article provenance link
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS industry_news_story_items (
  org_id                 BIGINT NOT NULL DEFAULT 1 REFERENCES organisations(id),
  story_id               BIGINT NOT NULL REFERENCES industry_news_stories(id) ON DELETE CASCADE,
  item_id                BIGINT NOT NULL REFERENCES industry_news_items(id) ON DELETE CASCADE,
  publisher_relationship TEXT NOT NULL DEFAULT 'independent'
                         CHECK (publisher_relationship IN ('primary', 'independent',
                                                           'syndicated', 'update')),
  similarity_score       NUMERIC(4, 3) NOT NULL DEFAULT 1.000
                         CHECK (similarity_score >= 0.0 AND similarity_score <= 1.0),
  added_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (story_id, item_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_news_story_items_item
  ON industry_news_story_items (item_id);
CREATE INDEX IF NOT EXISTS idx_industry_news_story_items_org_story
  ON industry_news_story_items (org_id, story_id);

-- ---------------------------------------------------------------------------------------------
-- E. industry_news_snapshots: historical trend measurements for velocity & lifecycle tracking
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS industry_news_snapshots (
  id                               BIGSERIAL PRIMARY KEY,
  org_id                           BIGINT NOT NULL DEFAULT 1 REFERENCES organisations(id),
  story_id                         BIGINT NOT NULL REFERENCES industry_news_stories(id) ON DELETE CASCADE,
  captured_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
  article_count                    INTEGER NOT NULL DEFAULT 0 CHECK (article_count >= 0),
  independent_source_count         INTEGER NOT NULL DEFAULT 0 CHECK (independent_source_count >= 0),
  new_articles_since_last_snapshot INTEGER NOT NULL DEFAULT 0 CHECK (new_articles_since_last_snapshot >= 0),
  trend_score                      NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                                   CHECK (trend_score >= 0.0 AND trend_score <= 100.0),
  relevance_score                  NUMERIC(5, 2) NOT NULL DEFAULT 0.00
                                   CHECK (relevance_score >= 0.0 AND relevance_score <= 100.0),
  engagement_signals               JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_industry_news_snapshots_story_time
  ON industry_news_snapshots (org_id, story_id, captured_at DESC);

-- ---------------------------------------------------------------------------------------------
-- Link autopilot runs back to industry news stories (additive, nullable)
-- ---------------------------------------------------------------------------------------------
ALTER TABLE autopilot_runs
  ADD COLUMN IF NOT EXISTS industry_news_story_id BIGINT
  REFERENCES industry_news_stories(id) ON DELETE SET NULL;

ALTER TABLE autopilot_plans
  ADD COLUMN IF NOT EXISTS use_industry_news BOOLEAN NOT NULL DEFAULT false;

-- The default sources are added by `industry_news.sources.seed_defaults`, the one place they are
-- listed.

