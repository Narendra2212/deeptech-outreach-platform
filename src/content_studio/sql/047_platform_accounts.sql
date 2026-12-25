-- v47: people sign in to the platform. A studio user mirrors a platform account, and a studio
-- session ends with the platform session that opened it.
ALTER TABLE users ADD COLUMN IF NOT EXISTS platform_user_id BIGINT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_platform ON users (platform_user_id)
  WHERE platform_user_id IS NOT NULL;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS platform_session_id BIGINT;
DROP TABLE IF EXISTS login_attempts;
