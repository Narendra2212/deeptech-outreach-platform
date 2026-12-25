-- v2: more kinds of draft

ALTER TABLE drafts DROP CONSTRAINT IF EXISTS drafts_kind_check;
ALTER TABLE drafts ADD CONSTRAINT drafts_kind_check
  CHECK (kind IN ('outreach','followup','activation','content','reply','affiliate','partner','launch'));
