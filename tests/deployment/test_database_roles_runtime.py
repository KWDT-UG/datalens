"""Opt-in fresh PostgreSQL privilege rehearsal; no production secrets/files/Compose."""

import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
from pathlib import Path
import json,os,secrets,subprocess,sys,tempfile,time,uuid,shutil
p=json.load(sys.stdin);prefix='datalens-role-test-'+uuid.uuid4().hex[:10]
root=Path(tempfile.mkdtemp(prefix=prefix+'-',dir='/home/ubuntu'));os.chmod(root,0o700)
network=prefix+'-net';pg=prefix+'-postgres';checks=[]
passwords={name:secrets.token_urlsafe(36) for name in ['bootstrap','migration','runtime']}
database='role_test';migrator='fixture_migrator';runtime='fixture_runtime'
pgimage='registry.access.redhat.com/hi/postgresql@sha256:82aa15b3d6a770eac08bdb9ce9fd786527ddef4b3340b7758339136d95a7766e'
appimage='dmjx/datalens@sha256:f81912dd4aa5c2252821909d7bf628dd0fda6dc90c628a48adf5dc8f5de9d609'
def command(args,input=None,timeout=120,allow_failure=False):
 r=subprocess.run(['sudo','-n','docker',*args],input=input,text=True,capture_output=True,timeout=timeout)
 if r.returncode and not allow_failure:
  detail=r.stderr
  for value in passwords.values():detail=detail.replace(value,'[REDACTED]')
  raise RuntimeError('Fixture operation failed: '+args[0]+' '+detail[-700:])
 return r
def psql(sql,role='bootstrap',variables=True,allow_failure=False,connection_db=None,override_runtime=None):
 db=connection_db or database
 args=['exec','-i',pg,'psql','-X','-q','-t','-A','-v','ON_ERROR_STOP=1','-U',role,'-d',db]
 if variables:args+=['-v','database_name='+db,'-v','migration_role='+migrator,'-v','runtime_role='+(override_runtime or runtime),'-v','allow_new_database=true']
 return command(args,input=sql,allow_failure=allow_failure)
def check(name,passed):checks.append({'check':name,'passed':bool(passed)})
def envfile(name,values):
 f=root/name;f.write_text(''.join(k+'='+v+'\n' for k,v in values.items()));os.chmod(f,0o600);return f
try:
 for image in [pgimage,appimage]:command(['image','inspect','--format','{{.Architecture}}',image])
 command(['network','create','--label','io.kwdt.fixture='+prefix,network])
 bootstrap=envfile('bootstrap.env',{'POSTGRES_USER':'bootstrap','POSTGRES_DB':database,'POSTGRES_PASSWORD':passwords['bootstrap'],'POSTGRES_INITDB_ARGS':'--auth-host=scram-sha-256 --auth-local=trust'})
 command(['run','-d','--pull','never','--name',pg,'--network',network,'--network-alias','postgres','--label','io.kwdt.fixture='+prefix,'--tmpfs','/var/lib/postgresql:rw,mode=1777','--env-file',str(bootstrap),pgimage])
 for _ in range(60):
  r=command(['exec',pg,'pg_isready','-U','bootstrap','-d',database],allow_failure=True)
  if r.returncode==0:break
  time.sleep(.5)
 else:raise RuntimeError('Fixture PostgreSQL did not initialize')
 def reject_preserving_acl(name,setup,cleanup,db=database):
  psql(setup,connection_db=db)
  before=psql("SELECT coalesce(datacl::text,'DEFAULT') FROM pg_database WHERE datname=current_database();",connection_db=db).stdout.strip()
  rejected=psql(p['prepare'],allow_failure=True,connection_db=db).returncode!=0
  after=psql("SELECT coalesce(datacl::text,'DEFAULT') FROM pg_database WHERE datname=current_database();",connection_db=db).stdout.strip()
  count=psql("SELECT count(*) FROM pg_roles WHERE rolname IN ('fixture_migrator','fixture_runtime');",connection_db=db).stdout.strip()
  check(name,rejected and before==after and count=='0')
  if count!='0':
   psql('DROP OWNED BY fixture_runtime; DROP OWNED BY fixture_migrator; DROP ROLE fixture_runtime; DROP ROLE fixture_migrator;',connection_db=db)
  psql(cleanup,connection_db=db)
 reject_preserving_acl('existing_nonpublic_data_rejected_without_acl_change','CREATE SCHEMA retained; CREATE TABLE retained.keep_me(value int);','DROP SCHEMA retained CASCADE;')
 reject_preserving_acl('existing_public_routine_rejected_without_acl_change','CREATE FUNCTION public.retained_fn() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;','DROP FUNCTION public.retained_fn();')
 reject_preserving_acl('maintenance_database_rejected_without_acl_change','SELECT 1;','SELECT 1;',db='postgres')
 psql(p['prepare'])
 check('roles_created_without_login',psql("SELECT count(*) FROM pg_roles WHERE rolname IN ('fixture_migrator','fixture_runtime') AND NOT rolcanlogin;").stdout.strip()=='2')
 # Synthetic credentials only, passed privately through stdin; never arguments/output.
 psql("ALTER ROLE fixture_migrator LOGIN PASSWORD '%s'; ALTER ROLE fixture_runtime LOGIN PASSWORD '%s';"%(passwords['migration'],passwords['runtime']))
 base={'POSTGRES_HOST':'postgres','POSTGRES_PORT':'5432','POSTGRES_DB':database,'DJANGO_SETTINGS_MODULE':'config.settings.base','DJANGO_DEBUG':'false','DJANGO_ALLOWED_HOSTS':'localhost,127.0.0.1','DJANGO_SECRET_KEY':secrets.token_urlsafe(64),'DJANGO_EMAIL_BACKEND':'django.core.mail.backends.dummy.EmailBackend'}
 migration_env=envfile('migration.env',{**base,'POSTGRES_USER':migrator,'POSTGRES_PASSWORD':passwords['migration']})
 runtime_env=envfile('runtime.env',{**base,'POSTGRES_USER':runtime,'POSTGRES_PASSWORD':passwords['runtime']})
 command(['run','--rm','--pull','never','--network',network,'--env-file',str(migration_env),appimage,'python','manage.py','migrate','--noinput'])
 check('real_django_migrations_as_nonprivileged_migrator',True)
 psql(p['finalize'])
 orm="from apps.communities.models import Community; c=Community.objects.create(name='Role fixture synthetic'); c.name='Role fixture updated'; c.save(); c.refresh_from_db(); assert c.name=='Role fixture updated'; c.delete(); print('ORM_OK')"
 r=command(['run','--rm','--pull','never','--network',network,'--env-file',str(runtime_env),appimage,'python','manage.py','shell','-c',orm])
 check('real_django_runtime_crud', 'ORM_OK' in r.stdout)
 psql('CREATE TABLE public.future_migration_probe(id serial PRIMARY KEY, value text);',role=migrator)
 runtime_code=r"""
import os,json,psycopg
connection=psycopg.connect(host=os.environ['POSTGRES_HOST'],dbname=os.environ['POSTGRES_DB'],user=os.environ['POSTGRES_USER'],password=os.environ['POSTGRES_PASSWORD'],connect_timeout=5,autocommit=True)
checks=[]
def check(name,passed):checks.append({'check':name,'passed':bool(passed)})
with connection.cursor() as c:
 c.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')
 check('runtime_privileged_flags_all_false',c.fetchone()==(False,False,False,False,False))
 c.execute("INSERT INTO public.future_migration_probe(value) VALUES ('synthetic') RETURNING id")
 check('future_table_default_grants_and_sequence_usage',c.fetchone()[0]==1)
 c.execute("UPDATE public.future_migration_probe SET value='updated' WHERE id=1")
 c.execute('SELECT value FROM public.future_migration_probe WHERE id=1');check('future_table_read_update',c.fetchone()[0]=='updated')
 c.execute('DELETE FROM public.future_migration_probe WHERE id=1')
 for name,sql in [
  ('create_table_denied','CREATE TABLE public.not_allowed(id int)'),
  ('create_temp_table_denied','CREATE TEMP TABLE not_allowed(id int)'),
  ('alter_table_denied','ALTER TABLE public.future_migration_probe ADD COLUMN not_allowed int'),
  ('drop_table_denied','DROP TABLE public.future_migration_probe'),
  ('truncate_denied','TRUNCATE public.future_migration_probe'),
  ('create_role_denied','CREATE ROLE not_allowed'),
  ('create_database_denied','CREATE DATABASE not_allowed'),
  ('set_role_migrator_denied','SET ROLE fixture_migrator'),
  ('set_role_admin_denied','SET ROLE bootstrap'),
  ('migration_history_insert_denied',"INSERT INTO django_migrations(app,name,applied) VALUES ('bad','bad',now())"),
  ('migration_history_update_denied',"UPDATE django_migrations SET name='bad' WHERE false"),
  ('migration_history_delete_denied','DELETE FROM django_migrations WHERE false'),
 ]:
  try:c.execute(sql);check(name,False)
  except psycopg.errors.InsufficientPrivilege:check(name,True)
try:
 psycopg.connect(host=os.environ['POSTGRES_HOST'],dbname=os.environ['POSTGRES_DB'],user=os.environ['POSTGRES_USER'],password='wrong-password',connect_timeout=5).close()
 check('wrong_runtime_password_rejected',False)
except psycopg.OperationalError:check('wrong_runtime_password_rejected',True)
connection.close();print(json.dumps(checks))
"""
 r=command(['run','--rm','-i','--pull','never','--network',network,'--env-file',str(runtime_env),appimage,'python','-c',runtime_code])
 checks.extend(json.loads(r.stdout))
 psql(p['audit'],role=runtime)
 check('runtime_audit_is_executable_read_only',True)
 psql('ALTER ROLE fixture_migrator SUPERUSER;')
 check('finalizer_rejects_privileged_migrator',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('ALTER ROLE fixture_migrator NOSUPERUSER;')
 psql('GRANT fixture_migrator TO fixture_runtime;')
 check('finalizer_rejects_runtime_role_membership',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('REVOKE fixture_migrator FROM fixture_runtime;')
 psql('GRANT CREATE ON SCHEMA public TO fixture_runtime;')
 check('finalizer_rejects_runtime_schema_creation',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('REVOKE CREATE ON SCHEMA public FROM fixture_runtime;')
 psql('GRANT TEMP ON DATABASE role_test TO fixture_runtime;')
 check('finalizer_rejects_runtime_temp_privilege',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('REVOKE TEMP ON DATABASE role_test FROM fixture_runtime;')
 psql('CREATE ROLE fixture_unrelated NOLOGIN;')
 before=psql("SELECT has_table_privilege('fixture_unrelated','public.future_migration_probe','SELECT');").stdout.strip()
 rejected=psql(p['finalize'],allow_failure=True,override_runtime='fixture_unrelated').returncode!=0
 after=psql("SELECT has_table_privilege('fixture_unrelated','public.future_migration_probe','SELECT');").stdout.strip()
 check('finalizer_rejects_unrelated_role_without_grant_changes',rejected and before=='f' and after=='f')
 psql('GRANT UPDATE,TRUNCATE ON public.django_migrations TO PUBLIC;')
 check('finalizer_rejects_effective_public_ledger_writes',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('REVOKE UPDATE,TRUNCATE ON public.django_migrations FROM PUBLIC;')
 psql('GRANT UPDATE (name) ON public.django_migrations TO fixture_runtime;')
 check('finalizer_rejects_column_ledger_writes',psql(p['finalize'],allow_failure=True).returncode!=0)
 psql('REVOKE UPDATE (name) ON public.django_migrations FROM fixture_runtime;')
 check('repeat_prepare_refuses_existing_db_roles',psql(p['prepare'],allow_failure=True).returncode!=0)
finally:
 subprocess.run(['sudo','-n','docker','rm','-f',pg],capture_output=True,timeout=30)
 subprocess.run(['sudo','-n','docker','network','rm',network],capture_output=True,timeout=30)
 shutil.rmtree(root)
print(json.dumps(checks))
'''


@unittest.skipUnless(
    os.environ.get("DATALENS_DB_ROLE_VM_TEST") == "1",
    "opt-in disposable DB role rehearsal",
)
class DatabaseRoleRuntimeTests(unittest.TestCase):
    def test_new_database_roles_migrations_crud_and_denials(self):
        path = ROOT / "deploy/production/database"
        payload = {
            key: (path / name).read_text()
            for key, name in [
                ("prepare", "prepare-new-roles.sql"),
                ("finalize", "finalize-runtime-grants.sql"),
                ("audit", "audit-runtime.sql"),
            ]
        }
        result = subprocess.run(
            [
                "multipass",
                "exec",
                os.environ.get("DATALENS_TEST_VM", "datalens-prod-test"),
                "--",
                "python3",
                "-c",
                HARNESS,
            ],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])
        checks = json.loads(result.stdout)
        notes = ROOT / "notes/deploy/testing-notes"
        notes.mkdir(parents=True, exist_ok=True)
        (notes / "database-role-results.json").write_text(
            json.dumps(checks, indent=2) + "\n"
        )
        for check in checks:
            with self.subTest(check=check["check"]):
                self.assertTrue(check["passed"])


if __name__ == "__main__":
    unittest.main()
