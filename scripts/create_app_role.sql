-- Crop Solution Assistance v4.1 — Least-Privilege PostgreSQL Application Role
-- Run this script AS the database owner/admin AFTER running `alembic upgrade head`.
-- Replace 'REPLACE_WITH_STRONG_RANDOM_PASSWORD' before executing in a real environment.
-- The runtime application role `csa_app` gets DML ONLY (SELECT, INSERT, UPDATE, DELETE)
-- and cannot create, alter, or drop tables/schemas.

CREATE ROLE csa_app WITH
    LOGIN
    PASSWORD 'REPLACE_WITH_STRONG_RANDOM_PASSWORD'
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    INHERIT;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO csa_app', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO csa_app;

-- Existing tables created by Alembic migrations
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO csa_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO csa_app;

-- Prevent accidental application-role DDL
REVOKE CREATE ON SCHEMA public FROM csa_app;

-- Automatically grant DML on future tables created by the migration owner role
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO csa_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO csa_app;

-- Never grant application access to Alembic version bookkeeping
REVOKE INSERT, UPDATE, DELETE ON TABLE alembic_version FROM csa_app;
