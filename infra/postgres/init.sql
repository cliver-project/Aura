-- Runs once on an empty PostgreSQL data volume, as the bootstrap superuser
-- (POSTGRES_USER = AURA_USERNAME, POSTGRES_PASSWORD = AURA_PASSWORD).
-- The default database (aura) already exists via POSTGRES_DB; Gitea gets its
-- own database in the same cluster. The database owner is looked up from
-- the session user, so the script works for any identity.

SELECT 'CREATE DATABASE gitea OWNER "' || current_user || '"'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'gitea')\gexec
