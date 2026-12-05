import configparser
import io
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aws_session
import check_oidc
import update_duckdns


class SessionTests(unittest.TestCase):
    def test_bridge_preserves_login_and_other_profiles_without_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config"
            path.write_text("[profile sistec-login]\nlogin_session = arn:aws:iam::238913834779:root\nregion = us-east-1\n[profile other]\nregion = eu-west-1\n")
            executable = Path("/opt/AWS CLI/aws")
            aws_session.configure_bridge(path, executable)
            original = path.read_text()
            aws_session.configure_bridge(path, executable)
            self.assertEqual(path.read_text(), original)
            value = configparser.RawConfigParser()
            value.read(path)
            self.assertEqual(value["profile other"]["region"], "eu-west-1")
            self.assertIn(f'"{executable}" configure export-credentials', value["profile sistec-session"]["credential_process"])
            self.assertNotIn("aws_secret_access_key", original)

    def test_existing_profile_with_different_credentials_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config"
            path.write_text("[profile sistec-login]\nlogin_session = test\n[profile sistec-session]\nrole_arn = existing\n")
            with self.assertRaises(RuntimeError):
                aws_session.configure_bridge(path, Path("/bin/aws"))
            self.assertIn("role_arn = existing", path.read_text())

    def test_operator_profile_uses_a_separate_login_and_the_limited_role(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config"
            path.write_text("[profile sistec-login]\nlogin_session = bootstrap-root\n")
            aws_session.configure_operator_profiles(path, Path("/bin/aws"))
            value = configparser.RawConfigParser()
            value.read(path)
            self.assertEqual(value["profile sistec-login"]["login_session"], "bootstrap-root")
            self.assertEqual(value["profile sistec-terraform"]["source_profile"], "sistec-operator-session")
            self.assertIn("--profile sistec-operator-login", value["profile sistec-operator-session"]["credential_process"])
            self.assertNotIn("login_session", value["profile sistec-operator-login"])


class ProvisioningPolicyTests(unittest.TestCase):
    def policy(self, name):
        root = Path(__file__).resolve().parents[3]
        return json.loads((root / "infrastructure/terraform/operator/policies" / (name + ".json")).read_text())

    def test_roles_cannot_be_created_without_the_fixed_permissions_boundary(self):
        statements = self.policy("identity")["Statement"]
        creators = [statement for statement in statements if "iam:CreateRole" in statement["Action"]]
        self.assertEqual(len(creators), 1)
        self.assertEqual(creators[0]["Condition"]["ArnEquals"]["iam:PermissionsBoundary"],
                         "arn:aws:iam::238913834779:policy/sistec-campaign-workload-boundary")
        self.assertNotIn("arn:aws:iam::238913834779:role/sistec-campaign-terraform", creators[0]["Resource"])

    def test_passrole_is_limited_to_the_two_ec2_roles(self):
        statement = next(item for item in self.policy("identity")["Statement"] if "iam:PassRole" in item["Action"])
        self.assertEqual(set(statement["Resource"]), {"arn:aws:iam::238913834779:role/sistec-campaign-app", "arn:aws:iam::238913834779:role/sistec-campaign-generator"})
        self.assertEqual(statement["Condition"]["StringEquals"]["iam:PassedToService"], "ec2.amazonaws.com")

    def test_storage_policy_is_limited_to_project_buckets_and_state(self):
        for statement in self.policy("storage")["Statement"]:
            resources = statement["Resource"]
            if isinstance(resources, str):
                resources = [resources]
            self.assertTrue(all(resource.startswith(("arn:aws:s3:::sistec-campaign-", "arn:aws:s3:::sistec-tfstate-238913834779-us-east-1")) for resource in resources))


class OidcTests(unittest.TestCase):
    def claims(self):
        return {"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
                "sub": check_oidc.SUBJECT, "repository": "Luzugamer/FinalAppsNube", "repository_id": "1481354913",
                "repository_owner_id": "178255475", "ref": "refs/heads/main", "event_name": "push"}

    def test_trusted_main_claims_are_accepted(self):
        check_oidc.validate_claims(self.claims())

    def test_other_repository_fork_branch_audience_and_event_are_rejected(self):
        for key, value in (("repository_id", "1"), ("repository_owner_id", "2"), ("ref", "refs/heads/other"),
                           ("aud", "other"), ("event_name", "pull_request"),
                           ("sub", "repo:Luzugamer/FinalAppsNube:ref:refs/heads/main")):
            with self.subTest(key=key):
                claims = {**self.claims(), key: value}
                with self.assertRaises(ValueError):
                    check_oidc.validate_claims(claims)


class DuckDnsTests(unittest.TestCase):
    def test_update_always_sends_the_explicit_ip_and_approved_subdomain(self):
        response = Mock()
        response.read.return_value = b"OK\n"
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch.object(update_duckdns.urllib.request, "build_opener", return_value=opener):
            update_duckdns.update(update_duckdns.HOSTNAME, "8.8.8.8", "private-test-token")
        request = opener.open.call_args.args[0]
        parameters = parse_qs(urlsplit(request.full_url).query)
        self.assertEqual(parameters, {"domains": ["sistecdomain"], "ip": ["8.8.8.8"], "token": ["private-test-token"]})

    def test_wrong_host_private_ip_and_missing_token_do_not_contact_duckdns(self):
        with patch.object(update_duckdns.urllib.request, "build_opener") as opener:
            for host, address, token in (("other.duckdns.org", "8.8.8.8", "test"),
                                         (update_duckdns.HOSTNAME, "10.0.0.1", "test"),
                                         (update_duckdns.HOSTNAME, "8.8.8.8", "")):
                with self.assertRaises(ValueError):
                    update_duckdns.update(host, address, token)
            opener.assert_not_called()

    def test_http_exception_never_exposes_the_secret_url(self):
        secret = "never-log-this-token"
        opener = Mock()
        opener.open.side_effect = HTTPError("https://www.duckdns.org/update?token=" + secret, 500, "error", {}, None)
        with patch.object(update_duckdns.urllib.request, "build_opener", return_value=opener):
            with self.assertRaises(RuntimeError) as error:
                update_duckdns.update(update_duckdns.HOSTNAME, "8.8.8.8", secret)
        self.assertNotIn(secret, str(error.exception))
        self.assertNotIn("https://", str(error.exception))

    def test_duckdns_rejection_stops_deployment(self):
        response = Mock()
        response.read.return_value = b"KO"
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch.object(update_duckdns.urllib.request, "build_opener", return_value=opener):
            with self.assertRaisesRegex(RuntimeError, "rejected"):
                update_duckdns.update(update_duckdns.HOSTNAME, "8.8.8.8", "test")

    def test_dns_wait_rejects_a_stale_ipv6_record_and_converges(self):
        ipv4 = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 443))
        ipv6 = (socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("2001:db8::1", 443, 0, 0))
        with patch.object(update_duckdns.socket, "getaddrinfo", side_effect=[[ipv4, ipv6], [ipv4]]), \
                patch.object(update_duckdns.time, "sleep") as sleep:
            update_duckdns.wait_for_dns(update_duckdns.HOSTNAME, "8.8.8.8")
        sleep.assert_called_once_with(5)

    def test_dns_wait_times_out_for_the_wrong_ip(self):
        answer = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", 443))
        with patch.object(update_duckdns.socket, "getaddrinfo", return_value=[answer]):
            with self.assertRaisesRegex(RuntimeError, "not converged"):
                update_duckdns.wait_for_dns(update_duckdns.HOSTNAME, "8.8.8.8", timeout=0)


if __name__ == "__main__":
    unittest.main()
