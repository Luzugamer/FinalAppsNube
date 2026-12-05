import hashlib
import base64
import gzip
import io
import json
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/deployment"))
if sys.platform == "win32":
    sys.modules.setdefault("fcntl", types.SimpleNamespace(flock=Mock(), LOCK_EX=2, LOCK_NB=4))
from common import SERVICES, digest, extract_verified
import deploy
import publish_release
from botocore.exceptions import ClientError
import yaml

SHA = "a" * 40


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def archive(self, extra=None, alter_manifest=None):
        contents = {"compose.production.yml": b"services: {}\n", "config/nested/public.yml": b"safe: true\n"}
        manifest = {"format": 1, "commit": SHA,
                    "images": {name: {"tag": f"sistec/{name}:{SHA}", "id": "sha256:" + "b" * 64} for name in SERVICES},
                    "files": {name: hashlib.sha256(value).hexdigest() for name, value in contents.items()}}
        if alter_manifest:
            alter_manifest(manifest)
        path = self.root / "release.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, value in {**contents, "manifest.json": json.dumps(manifest).encode()}.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(value)
                archive.addfile(entry, io.BytesIO(value))
            if extra:
                archive.addfile(extra, io.BytesIO(b"x") if extra.isfile() else None)
        return path

    def test_verified_bundle_preserves_nonroot_configuration_access(self):
        path = self.archive()
        manifest = extract_verified(path, self.root / "extracted", digest(path), SHA)
        self.assertEqual(manifest["commit"], SHA)
        if sys.platform != "win32":
            self.assertEqual((self.root / "extracted/config/nested").stat().st_mode & 0o777, 0o755)
            self.assertEqual((self.root / "extracted/config/nested/public.yml").stat().st_mode & 0o777, 0o644)

    def test_changed_archive_is_rejected_before_extracting(self):
        path = self.archive()
        with self.assertRaisesRegex(ValueError, "checksum"):
            extract_verified(path, self.root / "extracted", "0" * 64, SHA)
        self.assertFalse((self.root / "extracted").exists())

    def test_other_commit_is_rejected(self):
        path = self.archive()
        with self.assertRaisesRegex(ValueError, "manifest"):
            extract_verified(path, self.root / "extracted", digest(path), "c" * 40)

    def test_unsafe_paths_and_links_are_rejected_before_writes(self):
        for name, kind in [("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE),
                           ("C:/escape", tarfile.REGTYPE), ("./duplicate", tarfile.REGTYPE),
                           ("..\\escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE)]:
            with self.subTest(name=name):
                entry = tarfile.TarInfo(name)
                entry.type = kind
                entry.size = 1 if kind == tarfile.REGTYPE else 0
                entry.linkname = "/etc/passwd" if kind != tarfile.REGTYPE else ""
                path = self.archive(extra=entry)
                with self.assertRaisesRegex(ValueError, "Unsafe"):
                    extract_verified(path, self.root / "extracted", digest(path), SHA)
                self.assertFalse((self.root / "extracted").exists())

    def test_unlisted_files_and_bad_member_hash_are_rejected(self):
        path = self.archive(alter_manifest=lambda value: value["files"].pop("compose.production.yml"))
        with self.assertRaisesRegex(ValueError, "Unlisted"):
            extract_verified(path, self.root / "extracted", digest(path), SHA)
        path = self.archive(alter_manifest=lambda value: value["files"].update({"compose.production.yml": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "member checksum"):
            extract_verified(path, self.root / "extracted", digest(path), SHA)

    def test_caddy_and_monitoring_images_are_mandatory(self):
        path = self.archive(alter_manifest=lambda value: value["images"].pop("edge"))
        with self.assertRaisesRegex(ValueError, "images"):
            extract_verified(path, self.root / "extracted", digest(path), SHA)


class DeploymentTests(unittest.TestCase):
    def test_versioned_agent_update_validates_before_replacing_files(self):
        template = (ROOT / "infrastructure/terraform/campaign/update-agent.py.tftpl").read_text()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config, agent = root / "config.json", root / "agent.py"
            config.write_text('{"original":true}')
            agent.write_text("original = True\n")
            def install(source):
                payload = {str(config): {"content": base64.b64encode(b'{"updated":true}').decode(), "mode": 384},
                           str(agent): {"content": base64.b64encode(source).decode(), "mode": 448}}
                script = template.replace("${payload}", base64.b64encode(json.dumps(payload).encode()).decode())
                script = script.replace("'/var/lib/sistec/deploy.lock'", repr(str(root / "deploy.lock")))
                exec(compile("\n".join(script.splitlines()[1:-1]), "update-agent", "exec"), {})
            with self.assertRaises(SyntaxError):
                install(b"def invalid(\n")
            self.assertEqual(json.loads(config.read_text()), {"original": True})
            self.assertEqual(agent.read_text(), "original = True\n")
            install(b"updated = True\n")
            self.assertEqual(json.loads(config.read_text()), {"updated": True})
            self.assertEqual(agent.read_text(), "updated = True\n")
            self.assertFalse(list(root.glob("*.pending")))
            if sys.platform != "win32":
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                self.assertEqual(agent.stat().st_mode & 0o777, 0o700)

    def test_cloud_init_is_valid_and_fits_the_ec2_userdata_limit(self):
        template = (ROOT / "infrastructure/terraform/campaign/cloud-init.yml.tftpl").read_text()
        source = {"agent": (ROOT / "scripts/deployment/deploy.py").read_bytes(),
                  "common": (ROOT / "scripts/deployment/common.py").read_bytes(),
                  "config": json.dumps({"region": "us-east-1", "domain": "203.0.113.1.sslip.io", "padding": "x" * 1500}).encode()}
        for key, value in source.items():
            template = template.replace("${" + key + "}", base64.b64encode(value).decode())
        parsed = yaml.safe_load(template)
        self.assertIn("docker-compose-v2", parsed["packages"])
        self.assertLessEqual(len(gzip.compress(template.encode())), 16384)
        files = {entry["path"]: entry for entry in parsed["write_files"]}
        self.assertEqual(files["/etc/sistec/infrastructure.json"]["permissions"], "0600")

    def test_secret_generation_does_not_overwrite_existing_credentials(self):
        client = Mock()
        client.get_parameter.return_value = {"Parameter": {"Value": '{"jwt":"persistent"}'}}
        with patch.object(deploy, "aws", return_value=client):
            self.assertEqual(deploy.runtime_secrets({"parameter_name": "/campaign/runtime"}), {"jwt": "persistent"})
        client.put_parameter.assert_not_called()

    def test_first_secret_creation_is_conditional_and_encrypted(self):
        client = Mock()
        class Missing(Exception):
            pass
        client.exceptions.ParameterNotFound = Missing
        client.get_parameter.side_effect = Missing()
        with patch.object(deploy, "aws", return_value=client):
            value = deploy.runtime_secrets({"parameter_name": "/campaign/runtime"})
        arguments = client.put_parameter.call_args.kwargs
        self.assertEqual(arguments["Type"], "SecureString")
        self.assertFalse(arguments["Overwrite"])
        self.assertEqual(len(set(value.values())), 8)

    def test_dns_preflight_rejects_the_wrong_machine(self):
        with patch.object(deploy.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("203.0.113.9", 80))]):
            with self.assertRaisesRegex(RuntimeError, "DNS A"):
                deploy.check_dns({"domain": "sistec.example.org", "public_ip": "203.0.113.10"})

    def test_remote_command_failure_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bundle"
            path.write_bytes(b"test")
            s3, ssm = Mock(), Mock()
            ssm.send_command.return_value = {"Command": {"CommandId": "command-test"}}
            ssm.get_command_invocation.return_value = {"Status": "Failed", "StandardOutputContent": "secret"}
            with patch.object(publish_release.boto3, "client", side_effect=[s3, ssm]), patch.object(publish_release.time, "sleep"):
                with self.assertRaisesRegex(RuntimeError, "Failed") as error:
                    publish_release.publish(path, "bucket", SHA, "us-east-1", "i-0123456789abcdef0", "campaign-deploy")
            self.assertNotIn("secret", str(error.exception))
            self.assertTrue(s3.put_object.call_args.kwargs["IfNoneMatch"] == "*")
            parameters = ssm.send_command.call_args.kwargs
            self.assertEqual(set(parameters["Parameters"]), {"Commit", "Checksum"})

    def test_an_existing_release_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bundle"
            path.write_bytes(b"test")
            s3, ssm = Mock(), Mock()
            s3.put_object.side_effect = ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
            s3.head_object.return_value = {"Metadata": {"sha256": "0" * 64}}
            with patch.object(publish_release.boto3, "client", side_effect=[s3, ssm]):
                with self.assertRaisesRegex(RuntimeError, "different release"):
                    publish_release.publish(path, "bucket", SHA, "us-east-1", "i-0123456789abcdef0", "campaign-deploy")
            ssm.send_command.assert_not_called()

    def test_workflow_has_no_privileged_pull_request_or_unconditional_deploy(self):
        value = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        events = value.get("on", value.get(True)) # PyYAML 1.1 parses "on" as true.
        self.assertNotIn("pull_request_target", events)
        self.assertEqual(value["permissions"], {"contents": "read"})
        job = value["jobs"]["deploy"]
        self.assertIn("vars.AWS_DEPLOY_ENABLED == 'true'", job["if"])
        self.assertIn("refs/heads/main", job["if"])
        self.assertEqual(set(job["needs"]), {"frontend", "backend", "infrastructure", "production"})
        self.assertFalse(job["concurrency"]["cancel-in-progress"])
        for job in value["jobs"].values():
            for step in job.get("steps", []):
                if "uses" in step:
                    self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")

    def test_release_images_use_the_ec2_containerd_store(self):
        value = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        steps = value["jobs"]["deploy"]["steps"]
        setup = next(step for step in steps if step.get("uses", "").startswith("docker/setup-docker-action@"))
        self.assertEqual(setup["with"]["version"], "v29.1.3")
        self.assertTrue(json.loads(setup["with"]["daemon-config"])["features"]["containerd-snapshotter"])
        build = next(step for step in steps if "package_release.py" in step.get("run", ""))
        self.assertLess(steps.index(setup), steps.index(build))

    def activation_failure(self, changed_schema):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            old, new = state / "old", state / "new"
            old.mkdir()
            new.mkdir()
            (state / "current").symlink_to(old, target_is_directory=True)
            environment = state / "production.env"
            environment.write_text("old-configuration")
            calls = []
            def compose(directory, *arguments):
                calls.append((directory, arguments))
                if "initialize" in arguments:
                    self.assertNotIn("--no-build", arguments)
                    self.assertIn("--pull", arguments)
                    environment.write_text("new-configuration")
                    raise RuntimeError("Simulated initialization failure")
                return Mock(stdout=b"")
            with patch.object(deploy, "STATE", state), patch.object(deploy, "ENV", environment), \
                    patch.object(deploy, "compose", side_effect=compose), \
                    patch.object(deploy, "revision", side_effect=["0009", "0010" if changed_schema else "0009"]), \
                    patch.object(deploy, "backup") as backup, patch.object(deploy, "write_environment"):
                with self.assertRaisesRegex(RuntimeError, "Simulated"):
                    deploy.activate_release({}, {}, {"commit": SHA}, new, "b" * 64)
            backup.assert_called_once()
            self.assertEqual((state / "current").resolve(), old.resolve())
            restores = [arguments for directory, arguments in calls if directory == old and "up" in arguments]
            self.assertEqual(bool(restores), not changed_schema)
            self.assertEqual(environment.read_text(), "new-configuration" if changed_schema else "old-configuration")
            self.assertTrue(any(directory == new and arguments == ("stop", "edge", "gateway", "backend") for directory, arguments in calls))

    @unittest.skipIf(sys.platform == "win32", "EC2 symlink lifecycle is verified on Linux")
    def test_failed_release_restores_only_an_unchanged_schema(self):
        self.activation_failure(changed_schema=False)

    @unittest.skipIf(sys.platform == "win32", "EC2 symlink lifecycle is verified on Linux")
    def test_changed_schema_failure_does_not_restore_images_or_database(self):
        self.activation_failure(changed_schema=True)


if __name__ == "__main__":
    unittest.main()
