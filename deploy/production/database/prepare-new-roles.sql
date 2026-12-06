-- NEW/EMPTY application database only. Run as an authorized DB administrator.
-- This does not set passwords or enable login. Do not use to adopt an existing DB.
-- Required psql variables: database_name, migration_role, runtime_role, allow_new_database=true.
\set ON_ERROR_STOP on
\if :{?database_name}
\else
  \echo 'database_name is required'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif
\if :{?migration_role}
\else
  \echo 'migration_role is required'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif
\if :{?runtime_role}
\else
  \echo 'runtime_role is required'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif
\if :{?allow_new_database}
\else
  \echo 'Explicit allow_new_database=true is required after review'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif
\if :allow_new_database
\else
  \echo 'Refusing without explicit new-database approval'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif

SELECT current_database() = :'database_name'
   AND :'migration_role' ~ '^[a-z][a-z0-9_]{0,62}$'
   AND :'runtime_role' ~ '^[a-z][a-z0-9_]{0,62}$'
   AND :'migration_role' <> :'runtime_role'
   AND :'migration_role' !~ '^pg_' AND :'runtime_role' !~ '^pg_'
   AND current_database() NOT IN ('postgres','template0','template1')
   AND NOT (SELECT datistemplate FROM pg_database WHERE datname=current_database()) AS valid_target \gset
\if :valid_target
\else
  \echo 'Database target or role names are invalid'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif

SELECT NOT EXISTS (
  SELECT FROM pg_namespace WHERE nspname NOT IN ('public','information_schema') AND nspname !~ '^pg_'
) AND NOT EXISTS (
  SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
) AND NOT EXISTS (
  SELECT FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public'
) AND NOT EXISTS (
  SELECT FROM pg_extension WHERE extname <> 'plpgsql'
) AND NOT EXISTS (
  SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
) AND NOT EXISTS (
  SELECT FROM pg_roles WHERE rolname IN (:'migration_role', :'runtime_role')
) AS empty_new_target \gset
\if :empty_new_target
\else
  \echo 'Refusing existing application objects or existing roles; use a reviewed migration plan'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif

BEGIN;
CREATE ROLE :"migration_role" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE :"runtime_role" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE CONNECT, TEMPORARY ON DATABASE :"database_name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database_name" TO :"migration_role", :"runtime_role";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO :"migration_role";
GRANT USAGE ON SCHEMA public TO :"runtime_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"runtime_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
  GRANT USAGE ON SEQUENCES TO :"runtime_role";
COMMIT;

-- Next, provision passwords through a protected interactive/secret-management channel,
-- enable LOGIN deliberately, run Django migrations as migration_role, then finalize grants.
