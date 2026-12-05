"""OIDC-authenticated S3 publication and restricted SSM deployment from GitHub."""
import argparse
import json
import re
import time
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from common import COMMIT, digest


def publish(path: Path, bucket: str, commit: str, region: str, instance: str, document: str) -> None:
    if not COMMIT.fullmatch(commit) or not re.fullmatch(r"i-[0-9a-f]{8,17}", instance):
        raise ValueError("Invalid deployment identity")
    config = Config(connect_timeout=5, read_timeout=60, retries={"mode": "standard", "total_max_attempts": 3})
    s3 = boto3.client("s3", region_name=region, config=config)
    ssm = boto3.client("ssm", region_name=region, config=config)
    checksum = digest(path)
    key = f"releases/{commit}/{checksum}.tar.gz"
    try:
        with path.open("rb") as stream:
            s3.put_object(Bucket=bucket, Key=key, Body=stream, ServerSideEncryption="AES256",
                          IfNoneMatch="*", Metadata={"sha256": checksum}, ContentType="application/gzip")
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
            raise
        existing = s3.head_object(Bucket=bucket, Key=key)
        if existing.get("Metadata", {}).get("sha256") != checksum:
            raise RuntimeError("This commit already has a different release; publish a new commit") from None
    response = ssm.send_command(
        InstanceIds=[instance], DocumentName=document,
        Parameters={"Commit": [commit], "Checksum": [checksum]}, TimeoutSeconds=3600,
        Comment=f"SisTec release {commit}", MaxConcurrency="1", MaxErrors="0",
    )
    command = response["Command"]["CommandId"]
    print(json.dumps({"command_id": command, "commit": commit, "sha256": checksum}), flush=True)
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        time.sleep(10)
        try:
            invocation = ssm.get_command_invocation(CommandId=command, InstanceId=instance)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        status = invocation["Status"]
        if status == "Success":
            print("Deployment passed initialization and availability checks.")
            return
        if status not in {"Pending", "InProgress", "Delayed"}:
            # Do not echo arbitrary remote output that could contain credentials.
            raise RuntimeError(f"Deployment command {command} finished with status {status}; inspect SSM")
    raise TimeoutError(f"Deployment command {command} exceeded the waiting window; inspect SSM before retrying")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for argument in ("bucket", "commit", "region", "instance", "document"):
        parser.add_argument("--" + argument, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    publish(args.archive, args.bucket, args.commit, args.region, args.instance, args.document)
