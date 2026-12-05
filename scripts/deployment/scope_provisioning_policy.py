"""Scope the IAM Policy Autopilot plan baseline to this campaign's resources.

The baseline comes from `terraform show -json` and is kept outside the repository.
Explicit supplements cover Terraform's state backend, data sources and IAM/RDS
dependencies, which are not represented by resource changes in a create plan.
"""
import argparse
import json
from pathlib import Path

ACCOUNT = "238913834779"
REGION = "us-east-1"
NAME = "sistec-campaign"


def documents(baseline: dict) -> dict:
    actions = {action for policy in baseline["Policies"] for statement in policy["Policy"]["Statement"]
               for action in statement["Action"]}
    def selected(prefix, excluded=()):
        return sorted(action for action in actions if action.startswith(prefix) and action not in excluded)
    def allow(sid, action, resource, condition=None):
        statement = {"Sid": sid, "Effect": "Allow", "Action": action, "Resource": resource}
        if condition:
            statement["Condition"] = condition
        return statement
    def policy(statements):
        return {"Version": "2012-10-17", "Statement": statements}
    ec2 = f"arn:aws:ec2:{REGION}:{ACCOUNT}:"
    iam = f"arn:aws:iam::{ACCOUNT}:"
    rds = f"arn:aws:rds:{REGION}:{ACCOUNT}:"
    ssm = f"arn:aws:ssm:{REGION}:{ACCOUNT}:"
    workloads = [iam + "role/" + NAME + suffix for suffix in ("-app", "-generator", "-github-deploy")]
    profiles = [iam + "instance-profile/" + NAME + suffix for suffix in ("-app", "-generator")]
    boundary = iam + "policy/" + NAME + "-workload-boundary"
    region = {"StringEquals": {"aws:RequestedRegion": REGION}}
    tagged = {"StringEquals": {"aws:RequestedRegion": REGION, "ec2:ResourceTag/Project": NAME}}
    creating = {"StringEquals": {"aws:RequestedRegion": REGION, "aws:RequestTag/Project": NAME}}
    # Keep optional provider branches out of the campaign's write permissions.
    # Standalone VPC rule resources use the newer rule-level read API.
    ec2_reads = sorted(set(selected("ec2:Describe") + ["ec2:DescribeAvailabilityZones", "ec2:DescribeSecurityGroupRules"]))
    # Routes do not support request tags; authorize them on the tagged route table.
    ec2_creates = [a for a in selected("ec2:Create") if a not in {"ec2:CreateTags", "ec2:CreateRoute"}] + ["ec2:AllocateAddress"]
    special = set(ec2_reads + ec2_creates + ["ec2:CreateTags", "ec2:DeleteTags", "ec2:RunInstances", "ec2:AllocateAddress"])
    ec2_changes = [a for a in selected("ec2:") if a not in special and a != "ec2:GetPasswordData"]
    # Route associations authorize both the table and its existing subnet.
    if "ec2:AssociateRouteTable" in ec2_changes:
        ec2_changes.remove("ec2:AssociateRouteTable")
    iam_reads = [a for a in selected("iam:") if a.split(":")[1].startswith(("Get", "List"))
                 and any(term in a for term in ("Role", "InstanceProfile"))]
    iam_roles = [a for a in selected("iam:") if a.split(":")[1].startswith(("CreateRole", "DeleteRole", "PutRolePolicy", "UpdateAssumeRolePolicy", "TagRole", "UntagRole")) and a != "iam:CreateRole"]
    iam_roles += ["iam:UpdateAssumeRolePolicy", "iam:UpdateRole", "iam:UpdateRoleDescription"]
    s3_buckets = [f"arn:aws:s3:::{NAME}-{purpose}-{ACCOUNT}-{REGION}" for purpose in ("photos", "artifacts")]
    s3_actions = [a for a in selected("s3:") if a.split(":")[1].startswith(("Get", "List"))
                  and ("Object" not in a or a == "s3:GetBucketObjectLockConfiguration")]
    s3_actions += [a for a in selected("s3:") if a in {
        "s3:CreateBucket", "s3:PutBucketPolicy", "s3:PutBucketPublicAccessBlock", "s3:PutBucketTagging",
        "s3:PutBucketVersioning", "s3:PutEncryptionConfiguration", "s3:PutLifecycleConfiguration"}]
    s3_actions += ["s3:GetBucketLocation", "s3:GetBucketOwnershipControls"]
    rds_reads = [a for a in selected("rds:") if a.split(":")[1].startswith(("Describe", "List"))]
    rds_writes = [a for a in selected("rds:") if a not in rds_reads and a not in {
        "rds:CreateDBInstanceReadReplica", "rds:CreateTenantDatabase", "rds:RestoreDBInstanceFromDBSnapshot",
        "rds:RestoreDBInstanceFromS3", "rds:RestoreDBInstanceToPointInTime"}]
    state = f"arn:aws:s3:::sistec-tfstate-{ACCOUNT}-{REGION}"
    return {
        "compute": policy([
            allow("ReadComputeMetadata", ec2_reads, "*", region),
            allow("CreateTaggedCompute", ec2_creates, ec2 + "*/*", creating),
            # Creation evaluates the existing parent VPC separately from the new
            # tagged subnet, security group or route table. RequestTag is absent there.
            allow("CreateWithinProjectVpc", [a for a in ec2_creates if a in {
                "ec2:CreateSubnet", "ec2:CreateSecurityGroup", "ec2:CreateRouteTable"}], ec2 + "vpc/*", tagged),
            allow("ConfigureProjectCompute", ec2_changes, ec2 + "*/*", tagged),
            allow("CreateTaggedSecurityGroupRules", ["ec2:AuthorizeSecurityGroupIngress", "ec2:AuthorizeSecurityGroupEgress"], ec2 + "security-group-rule/*", creating),
            allow("AssociateProjectRoutes", ["ec2:AssociateRouteTable"], [ec2 + "route-table/*", ec2 + "subnet/*"], tagged),
            allow("TagDuringCreation", ["ec2:CreateTags"], ec2 + "*/*", {"StringEquals": {"aws:RequestedRegion": REGION}, "Null": {"ec2:CreateAction": "false"}}),
            allow("UpdateProjectTags", ["ec2:CreateTags", "ec2:DeleteTags"], ec2 + "*/*", tagged),
            allow("LaunchProjectInstances", ["ec2:RunInstances"], [ec2 + "instance/*", ec2 + "volume/*"], creating),
            allow("CreateLaunchInterface", ["ec2:RunInstances"], ec2 + "network-interface/*", region),
            allow("LaunchImage", ["ec2:RunInstances"], f"arn:aws:ec2:{REGION}::image/*", region),
            allow("LaunchProjectDependencies", ["ec2:RunInstances"], [ec2 + "subnet/*", ec2 + "security-group/*"], tagged),
            allow("ReadIdentity", ["sts:GetCallerIdentity"], "*"),
            allow("ReadUbuntuImage", ["ssm:GetParameter"], f"arn:aws:ssm:{REGION}::parameter/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"),
        ]),
        "identity": policy([
            allow("ReadProjectRoles", sorted(set(iam_reads)), workloads + profiles),
            allow("ManageProjectRolePolicies", sorted(set(iam_roles)), workloads),
            allow("CreateBoundedRoles", ["iam:CreateRole", "iam:PutRolePermissionsBoundary"], workloads,
                  {"ArnEquals": {"iam:PermissionsBoundary": boundary}}),
            allow("CreateProjectProfiles", ["iam:CreateInstanceProfile", "iam:AddRoleToInstanceProfile", "iam:RemoveRoleFromInstanceProfile", "iam:TagInstanceProfile", "iam:UntagInstanceProfile"], profiles),
            allow("AttachAgentPolicy", ["iam:AttachRolePolicy", "iam:DetachRolePolicy"], workloads[:2],
                  {"ArnEquals": {"iam:PolicyARN": "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"}}),
            allow("PassOnlyProjectRoles", ["iam:PassRole"], workloads[:2], {"StringEquals": {"iam:PassedToService": "ec2.amazonaws.com"}}),
            allow("ReadBoundary", ["iam:GetPolicy", "iam:GetPolicyVersion"], boundary),
            allow("CreateRdsServiceRole", ["iam:CreateServiceLinkedRole"], iam + "role/aws-service-role/rds.amazonaws.com/AWSServiceRoleForRDS",
                  {"StringEquals": {"iam:AWSServiceName": "rds.amazonaws.com"}}),
        ]),
        "database": policy([
            allow("ReadDatabaseMetadata", rds_reads, "*", region),
            allow("ConfigureProjectDatabase", rds_writes, [rds + "db:" + NAME, rds + "pg:" + NAME + "-*", rds + "subgrp:" + NAME], region),
            allow("CreateManagedRdsSecret", ["secretsmanager:CreateSecret", "secretsmanager:TagResource"], f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:rds!db-*", region),
            allow("RdsPasswordGeneration", ["secretsmanager:GetRandomPassword"], "*", region),
            allow("AwsManagedEncryption", ["kms:DescribeKey", "kms:CreateGrant", "kms:Decrypt", "kms:GenerateDataKey"], f"arn:aws:kms:{REGION}:{ACCOUNT}:key/*",
                  {"StringEquals": {"kms:ViaService": [f"ec2.{REGION}.amazonaws.com", f"rds.{REGION}.amazonaws.com", f"secretsmanager.{REGION}.amazonaws.com"], "kms:CallerAccount": ACCOUNT}}),
        ]),
        "storage": policy([
            allow("ManageProjectBuckets", sorted(set(s3_actions)), s3_buckets),
            allow("ReadStateBucket", ["s3:ListBucket", "s3:GetBucketLocation"], state),
            allow("ReadWriteCampaignState", ["s3:GetObject", "s3:PutObject"], state + "/sistec/campaign/terraform.tfstate"),
            allow("StateLock", ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], state + "/sistec/campaign/terraform.tfstate.tflock"),
        ]),
        "commands": policy([
            allow("ManageProjectDocument", [a for a in selected("ssm:") if a != "ssm:DescribeActivations"], ssm + "document/" + NAME + "-deploy", region),
            allow("ReadManagedNodeStatus", ["ssm:DescribeInstanceInformation", "ssm:DescribeSessions", "ssm:GetConnectionStatus"], "*", region),
            allow("OpenProjectTerminal", ["ssm:StartSession"], ec2 + "instance/*", {"StringEquals": {"ssm:resourceTag/Project": NAME, "aws:RequestedRegion": REGION}}),
            allow("ApprovedSessionDocuments", ["ssm:StartSession"], [ssm + "document/SSM-SessionManagerRunShell", f"arn:aws:ssm:{REGION}::document/SSM-SessionManagerRunShell", f"arn:aws:ssm:{REGION}::document/AWS-StartPortForwardingSession"], region),
            allow("ManageOwnTerminals", ["ssm:ResumeSession", "ssm:TerminateSession"], [ssm + "session/sistec-operator-*", ssm + "session/sistec-terraform-*"], region),
        ]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    values = documents(json.loads(args.baseline.read_text(encoding="utf-8-sig")))
    args.output.mkdir(parents=True, exist_ok=True)
    for name, value in values.items():
        compact = json.dumps(value, separators=(",", ":"))
        if len(compact) > 6144:
            raise ValueError("Split the scoped policy before attaching it; managed-policy size exceeded")
        (args.output / (name + ".json")).write_text(json.dumps(value, indent=2) + "\n")
    print("Scoped provisioning policies generated. No AWS policies were uploaded.")
