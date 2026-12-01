"""EC2 network fail_az/recover_az integration test against a real AWS account.

Deliberately opt-in and explicit — this test mutates real (dedicated, zero-cost)
resources. It only runs when ALL of the following are set:

    AZCT_INTEGRATION=1          explicit opt-in
    AWS_PROFILE=<profile>       explicit credentials, no default-chain fallback
    AWS_REGION=<region>         explicit region

Run with:  make integration-test

The environment (a dedicated VPC with one tagged isolated subnet per AZ, in two
AZs) is deployed from the CDK app in integration/ec2/cdk and destroyed afterwards,
pass or fail. Requires Node.js >= 20.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import boto3
import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
CDK_DIR = REPO_ROOT / "integration" / "ec2" / "cdk"
STACK_NAME = "AzChaosToolkitItEc2"
SAFETY_TAG = "azchaosaws-integration-test"

PROFILE = os.environ.get("AWS_PROFILE")
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


def _gate():
    if os.environ.get("AZCT_INTEGRATION") != "1":
        pytest.skip("integration test not enabled (set AZCT_INTEGRATION=1)")
    if not PROFILE:
        pytest.skip("AWS_PROFILE must be set explicitly for the integration test")
    if not REGION:
        pytest.skip("AWS_REGION must be set explicitly for the integration test")
    if shutil.which("npx") is None:
        pytest.skip("Node.js/npx is required to deploy the CDK test environment")


def _cdk(args, timeout):
    cmd = ["npx", "cdk", *args, "--profile", PROFILE]
    subprocess.run(
        cmd,
        cwd=CDK_DIR,
        check=True,
        timeout=timeout,
        env={**os.environ, "AWS_REGION": REGION, "CDK_DEFAULT_REGION": REGION},
    )


@pytest.fixture(scope="module")
def test_env():
    """Deploys the dedicated VPC, yields its outputs, destroys it afterwards."""
    _gate()

    lockfile = CDK_DIR / "package-lock.json"
    install = ["npm", "ci"] if lockfile.exists() else ["npm", "install"]
    subprocess.run(install, cwd=CDK_DIR, check=True, timeout=600)

    outputs_file = CDK_DIR / "cdk.outputs.json"
    try:
        _cdk(
            [
                "deploy",
                STACK_NAME,
                "--require-approval",
                "never",
                "--outputs-file",
                str(outputs_file),
            ],
            timeout=1200,
        )
        outputs = json.loads(outputs_file.read_text())[STACK_NAME]
        yield {
            "vpc_id": outputs["VpcId"],
            "subnets": {
                outputs["Subnet0Az"]: outputs["Subnet0Id"],
                outputs["Subnet1Az"]: outputs["Subnet1Id"],
            },
        }
    finally:
        _cdk(["destroy", STACK_NAME, "--force"], timeout=1200)
        outputs_file.unlink(missing_ok=True)


@pytest.fixture()
def ec2_client():
    return boto3.Session(profile_name=PROFILE, region_name=REGION).client("ec2")


def acl_associations(ec2_client, subnet_ids):
    """Returns {subnet_id: network_acl_id} for the given subnets."""
    response = ec2_client.describe_network_acls(
        Filters=[{"Name": "association.subnet-id", "Values": subnet_ids}]
    )
    result = {}
    for acl in response["NetworkAcls"]:
        for association in acl["Associations"]:
            if association["SubnetId"] in subnet_ids:
                result[association["SubnetId"]] = association["NetworkAclId"]
    return result


def test_fail_az_and_recover_az_network(test_env, ec2_client, tmp_path):
    from azchaosaws.ec2.actions import fail_az, recover_az

    subnets = test_env["subnets"]
    target_az, other_az = sorted(subnets)
    target_subnet, other_subnet = subnets[target_az], subnets[other_az]
    all_subnets = [target_subnet, other_subnet]

    # Safety: only proceed against subnets this suite created
    tags = ec2_client.describe_tags(
        Filters=[
            {"Name": "resource-id", "Values": [target_subnet]},
            {"Name": "key", "Values": [SAFETY_TAG]},
        ]
    )["Tags"]
    assert tags, "refusing to run against a subnet without the {} tag".format(
        SAFETY_TAG
    )

    original = acl_associations(ec2_client, all_subnets)
    state_path = str(tmp_path / "it_state")
    configuration = {"aws_region": REGION, "aws_profile_name": PROFILE}
    filters = [
        {"Name": "tag:{}".format(SAFETY_TAG), "Values": ["true"]},
        {"Name": "vpc-id", "Values": [test_env["vpc_id"]]},
    ]

    # 1. Dry run: reports targets, changes nothing
    dry_state = fail_az(
        az=target_az,
        dry_run=True,
        failure_type="network",
        filters=filters,
        state_path=state_path,
        configuration=configuration,
    )
    assert [s["SubnetId"] for s in dry_state["Subnets"]] == [target_subnet]
    assert acl_associations(ec2_client, all_subnets) == original
    os.remove(state_path + ".ec2.json")

    # 2. Real run: target subnet moves to a deny-all blackhole ACL, the other AZ is untouched
    state = fail_az(
        az=target_az,
        dry_run=False,
        failure_type="network",
        filters=filters,
        state_path=state_path,
        configuration=configuration,
    )
    try:
        current = acl_associations(ec2_client, all_subnets)
        blackhole_acl = current[target_subnet]
        assert blackhole_acl != original[target_subnet]
        assert current[other_subnet] == original[other_subnet]

        acl = ec2_client.describe_network_acls(NetworkAclIds=[blackhole_acl])[
            "NetworkAcls"
        ][0]
        assert {"Key": "Name", "Value": "blackhole_nacl"} in acl["Tags"]
        deny_all = [
            e
            for e in acl["Entries"]
            if e["RuleAction"] == "deny" and e["CidrBlock"] == "0.0.0.0/0"
        ]
        assert any(e["Egress"] for e in deny_all)
        assert any(not e["Egress"] for e in deny_all)
        assert state["Subnets"][0]["After"]["NetworkAclId"] == blackhole_acl
    except Exception:
        # Leave no blackhole behind even if an assertion fails
        recover_az(state_path=state_path + ".ec2.json", configuration=configuration)
        raise

    # 3. Recover: original association restored, blackhole ACL deleted, state file gone
    assert recover_az(state_path=state_path + ".ec2.json", configuration=configuration)
    assert acl_associations(ec2_client, all_subnets) == original
    with pytest.raises(ec2_client.exceptions.ClientError, match="NotFound"):
        ec2_client.describe_network_acls(NetworkAclIds=[blackhole_acl])
    assert not os.path.exists(state_path + ".ec2.json")
