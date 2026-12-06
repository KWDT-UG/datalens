-- Read-only, run through the actual runtime connection (never prints passwords/verifiers).
\set ON_ERROR_STOP on
BEGIN READ ONLY;
SELECT current_database(), current_user, session_user;
SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname=current_user;
SELECT has_database_privilege(current_user,current_database(),'CREATE') AS can_create_database_objects,
       has_database_privilege(current_user,current_database(),'TEMP') AS can_create_temp_objects,
       has_schema_privilege(current_user,'public','CREATE') AS can_create_in_public;
SELECT count(*) AS owned_public_relations
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
  AND c.relkind IN ('r','p','v','m','S','f');
SELECT pg_get_userbyid(roleid) AS member_of, inherit_option, set_option, admin_option
FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user);
SELECT has_table_privilege(current_user,to_regclass('public.django_migrations'),'INSERT') AS can_insert_migration_history,
       has_table_privilege(current_user,to_regclass('public.django_migrations'),'UPDATE') AS can_update_migration_history,
       has_table_privilege(current_user,to_regclass('public.django_migrations'),'DELETE') AS can_delete_migration_history,
       has_table_privilege(current_user,to_regclass('public.django_migrations'),'TRUNCATE') AS can_truncate_migration_history;
SELECT bool_or(has_column_privilege(current_user,a.attrelid,a.attname,'INSERT')
  OR has_column_privilege(current_user,a.attrelid,a.attname,'UPDATE')) AS can_write_migration_history_column
FROM pg_attribute a WHERE a.attrelid=to_regclass('public.django_migrations')
  AND a.attnum > 0 AND NOT a.attisdropped;
SELECT ssl,version,cipher FROM pg_stat_ssl WHERE pid=pg_backend_pid();
COMMIT;
