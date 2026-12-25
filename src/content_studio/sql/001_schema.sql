-- Content studio data model (PostgreSQL 15+). Everything here lives in the studio's own schema.

-- Every outbound message and post passes through here and needs approval.
CREATE TABLE IF NOT EXISTS drafts (
  id           BIGSERIAL PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('outreach','followup','activation','content','reply')),
  contact_id   BIGINT,
  channel      TEXT NOT NULL,             -- email | telegram | x | linkedin | blog
  subject      TEXT,
  body         TEXT NOT NULL,
  compliance   JSONB,                     -- result of compliance check
  status       TEXT NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','approved','rejected','sent','failed','auto_approved')),
  sequence_step INTEGER DEFAULT 0,
  reviewer_note TEXT,
  created_at   TIMESTAMPTZ DEFAULT now(),
  decided_at   TIMESTAMPTZ,
  sent_at      TIMESTAMPTZ
);

