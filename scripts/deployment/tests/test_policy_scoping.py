import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scope_provisioning_policy import documents


class ProvisioningScopeTests(unittest.TestCase):
    def setUp(self):
        actions = ["ec2:CreateSubnet", "ec2:CreateSecurityGroup", "ec2:CreateRouteTable",
                   "ec2:CreateRoute", "s3:GetBucketObjectLockConfiguration", "s3:GetObject"]
        self.policies = documents({"Policies": [{"Policy": {"Statement": [{"Action": actions}]}}]})

    def statement(self, policy, sid):
        return next(value for value in self.policies[policy]["Statement"] if value["Sid"] == sid)

    def test_parent_vpc_uses_existing_resource_tag(self):
        parent = self.statement("compute", "CreateWithinProjectVpc")
        self.assertEqual(set(parent["Action"]), {
            "ec2:CreateSubnet", "ec2:CreateSecurityGroup", "ec2:CreateRouteTable"})
        self.assertEqual(parent["Resource"], "arn:aws:ec2:us-east-1:238913834779:vpc/*")
        self.assertEqual(parent["Condition"]["StringEquals"], {
            "aws:RequestedRegion": "us-east-1", "ec2:ResourceTag/Project": "sistec-campaign"})
        created = self.statement("compute", "CreateTaggedCompute")
        self.assertEqual(created["Condition"]["StringEquals"]["aws:RequestTag/Project"], "sistec-campaign")

    def test_route_creation_does_not_require_unsupported_request_tags(self):
        self.assertNotIn("ec2:CreateRoute", self.statement("compute", "CreateTaggedCompute")["Action"])
        existing = self.statement("compute", "ConfigureProjectCompute")
        self.assertIn("ec2:CreateRoute", existing["Action"])
        self.assertEqual(existing["Condition"]["StringEquals"]["ec2:ResourceTag/Project"], "sistec-campaign")

    def test_bucket_metadata_read_does_not_grant_business_object_access(self):
        buckets = self.statement("storage", "ManageProjectBuckets")
        self.assertIn("s3:GetBucketObjectLockConfiguration", buckets["Action"])
        self.assertNotIn("s3:GetObject", buckets["Action"])
        self.assertEqual(len(buckets["Resource"]), 2)
        self.assertTrue(all(value.startswith("arn:aws:s3:::sistec-campaign-") for value in buckets["Resource"]))

    def test_new_security_group_rules_require_project_tags(self):
        rules = self.statement("compute", "CreateTaggedSecurityGroupRules")
        self.assertEqual(rules["Resource"], "arn:aws:ec2:us-east-1:238913834779:security-group-rule/*")
        self.assertEqual(rules["Condition"]["StringEquals"]["aws:RequestTag/Project"], "sistec-campaign")
        self.assertIn("ec2:DescribeSecurityGroupRules", self.statement("compute", "ReadComputeMetadata")["Action"])

    def test_route_associations_require_tagged_table_and_subnet(self):
        routes = self.statement("compute", "AssociateProjectRoutes")
        self.assertEqual(set(routes["Resource"]), {
            "arn:aws:ec2:us-east-1:238913834779:route-table/*",
            "arn:aws:ec2:us-east-1:238913834779:subnet/*"})
        self.assertEqual(routes["Condition"]["StringEquals"]["ec2:ResourceTag/Project"], "sistec-campaign")
