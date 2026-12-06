-- Run as migration object owner/admin after successful migrations, not as web runtime.
-- All application objects must be owned by migration_role. Passwords are not inputs.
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
SELECT current_database() = :'database_name'
  AND :'migration_role' <> :'runtime_role'
  AND :'migration_role' !~ '^pg_' AND :'runtime_role' !~ '^pg_'
  AND has_database_privilege(:'runtime_role',current_database(),'CONNECT')
  AND has_schema_privilege(:'runtime_role','public','USAGE')
  AND (SELECT count(DISTINCT a.privilege_type)=4
       FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=:'migration_role')
       AND d.defaclnamespace='public'::regnamespace AND d.defaclobjtype='r'
       AND a.grantee=(SELECT oid FROM pg_roles WHERE rolname=:'runtime_role')
       AND a.privilege_type IN ('SELECT','INSERT','UPDATE','DELETE'))
  AND EXISTS (SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=:'migration_role')
       AND d.defaclnamespace='public'::regnamespace AND d.defaclobjtype='S'
       AND a.grantee=(SELECT oid FROM pg_roles WHERE rolname=:'runtime_role')
       AND a.privilege_type='USAGE')
  AND EXISTS (SELECT FROM pg_roles WHERE rolname=:'runtime_role' AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls)
  AND EXISTS (SELECT FROM pg_roles WHERE rolname=:'migration_role' AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls)
  AND NOT EXISTS (
    SELECT FROM pg_auth_members
    WHERE member=(SELECT oid FROM pg_roles WHERE rolname=:'runtime_role')
  )
  AND NOT has_database_privilege(:'runtime_role',current_database(),'CREATE')
  AND NOT has_database_privilege(:'runtime_role',current_database(),'TEMP')
  AND NOT has_schema_privilege(:'runtime_role','public','CREATE')
  AND NOT EXISTS (
    SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
      AND pg_get_userbyid(c.relowner) <> :'migration_role'
  ) AS ownership_matches \gset
\if :ownership_matches
\else
  \echo 'Refusing unexpected role privileges or object ownership; audit before applying grants'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected; see preceding diagnostic'; END $guard$;
\endif
BEGIN;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"runtime_role";
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO :"runtime_role";
-- Runtime must not rewrite migration history; SELECT is retained for diagnostics.
REVOKE INSERT, UPDATE, DELETE ON TABLE public.django_migrations FROM :"runtime_role";
SELECT NOT (has_table_privilege(:'runtime_role','public.django_migrations','INSERT')
  OR has_table_privilege(:'runtime_role','public.django_migrations','UPDATE')
  OR has_table_privilege(:'runtime_role','public.django_migrations','DELETE')
  OR has_table_privilege(:'runtime_role','public.django_migrations','TRUNCATE')
  OR EXISTS (SELECT FROM pg_attribute a WHERE a.attrelid='public.django_migrations'::regclass
    AND a.attnum > 0 AND NOT a.attisdropped
    AND (has_column_privilege(:'runtime_role',a.attrelid,a.attname,'INSERT')
      OR has_column_privilege(:'runtime_role',a.attrelid,a.attname,'UPDATE')))) AS ledger_readonly \gset
\if :ledger_readonly
\else
  \echo 'Refusing effective migration-ledger writes; audit PUBLIC and inherited grants'
  DO $guard$ BEGIN RAISE EXCEPTION 'Role policy preflight rejected'; END $guard$;
\endif
COMMIT;
