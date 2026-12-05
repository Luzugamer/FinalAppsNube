"""Exercise the deployment agent's real database grants on disposable PostgreSQL 16/TLS."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_production import Check, exclusive_lock


def check(work: Path):
    work = work.resolve()
    if work == ROOT or work.is_relative_to(ROOT):
        raise ValueError("Keep test data outside the repository")
    work.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(work / "production-check.lock"):
        fixture = Check(work)
        fixture.assert_owned()
        fixture.certificates()
        try:
            fixture.compose("up", "-d", "--wait", "postgres-check")
            password = fixture.values["CHECK_DB_PASSWORD"]
            statement = ("CREATE ROLE deployment_owner LOGIN NOSUPERUSER CREATEROLE PASSWORD '" + password +
                         "'; ALTER DATABASE sistec_production_check OWNER TO deployment_owner;")
            fixture.compose("exec", "-T", "postgres-check", "psql", "-v", "ON_ERROR_STOP=1", "-U", "fixture_admin",
                            "-d", "sistec_production_check", data=statement)
            common = (ROOT / "scripts/deployment/common.py").read_text()
            agent = (ROOT / "scripts/deployment/deploy.py").read_text()
            # Source travels through stdin; the immutable image remains read-only.
            script = f'''import types,sys,json
from pathlib import Path
from unittest.mock import Mock
common=types.ModuleType('common');sys.modules['common']=common
exec({common!r},common.__dict__)
agent=types.ModuleType('agent');exec({agent!r},agent.__dict__)
agent.CA=Path('/run/postgres-test-ca/ca.pem')
cfg={{'region':'us-east-1','db_host':'postgres-check','db_name':'sistec_production_check','db_secret_arn':'test-only'}}
secret=Mock();secret.get_secret_value.return_value={{'SecretString':json.dumps({{'username':'deployment_owner','password':{password!r}}})}}
agent.aws=lambda service,cfg:secret
value={{'db_migrator':'migration-check-only','db_runtime':'runtime-check-only'}}
with agent.database(cfg,'deployment_owner',{password!r}) as db:
 with db.cursor() as c:
  c.execute("SELECT current_setting('sistec.environment'),current_setting('server_version_num')::int/10000")
  assert c.fetchone()==('test',16)
  c.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user');assert c.fetchone()==(False,)
agent.prepare_roles(cfg,value)
agent.prepare_roles(cfg,value)
with agent.database(cfg,'sistec_migrator',value['db_migrator']) as db:
 with db.cursor() as c:
  c.execute('CREATE TABLE probe(id serial primary key, amount int CHECK(amount>=0))')
  c.execute('CREATE TABLE alembic_version(version_num varchar(32) primary key)')
  c.execute("INSERT INTO alembic_version VALUES ('check-head')")
agent.grant_runtime(cfg,value)
agent.grant_runtime(cfg,value)
with agent.database(cfg,'sistec_runtime',value['db_runtime']) as db:
 with db.cursor() as c:
  c.execute('INSERT INTO probe(amount) VALUES(10) RETURNING id');identifier=c.fetchone()[0]
  c.execute('UPDATE probe SET amount=20 WHERE id=%s',(identifier,))
  c.execute('SELECT amount FROM probe WHERE id=%s',(identifier,));assert c.fetchone()==(20,)
  c.execute('SELECT version_num FROM alembic_version');assert c.fetchone()==('check-head',)
for forbidden in ('CREATE TABLE forbidden(id int)','ALTER TABLE probe ADD COLUMN forbidden int','DELETE FROM alembic_version'):
 try:
  with agent.database(cfg,'sistec_runtime',value['db_runtime']) as db:
   with db.cursor() as c:c.execute(forbidden)
 except agent.psycopg2.errors.InsufficientPrivilege:pass
 else:raise AssertionError('Runtime role has forbidden schema privileges')
print(json.dumps({{'postgres16_tls':True,'master_not_superuser':True,'role_setup_idempotent':True,'runtime_crud_sequences':True,'runtime_schema_changes_denied':True,'migration_version_changes_denied':True}}))
'''
            result = fixture.compose("run", "--rm", "--no-deps", "-T", "--entrypoint", "python", "backend", "-", data=script)
            checks = json.loads(result.stdout.strip().splitlines()[-1])
            (fixture.output / "result.json").write_text(json.dumps({"passed": True, "checks": checks}, indent=2))
            print(json.dumps(checks))
        finally:
            fixture.assert_owned()
            fixture.compose("--profile", "*", "down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", type=Path, required=True)
    check(parser.parse_args().work_root)
