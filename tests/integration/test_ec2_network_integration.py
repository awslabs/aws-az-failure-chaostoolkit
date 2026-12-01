"""EC2 network fail_az/recover_az integration tests against a real AWS account.

Deliberately opt-in and explicit — these tests mutate real (dedicated, zero-cost)
resources. They only run when ALL of the following are set:

    AZCT_INTEGRATION=1          explicit opt-in
    AWS_PROFILE=<profile>       explicit credentials, no default-chain fallback
    AWS_REGION=<region>         explicit region

Run with:  make integration-test

The environment (a dedicated VPC with one tagged isolated subnet per AZ, in two
AZs) is authored as a CDK app (integration/ec2/cdk), synthesized with `cdk synth`,
deployed via plain CloudFormation (no `cdk bootstrap` required), and deleted
afterwards, pass or fail. Requires Node.js >= 20.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import boto3
import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
CDK_DIR = REPO_ROOT / "integration" / "ec2" / "cdk"
STACK_NAME = "AzChaosToolkitItEc2"
SAFETY_TAG = "azchaosaws-integration-test"
EXPERIMENT = Path(__file__).parent / "experiment-ec2-network.yaml"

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
        pytest.skip("Node.js/npx is required to synthesize the CDK test environment")


def _session():
    return boto3.Session(profile_name=PROFILE, region_name=REGION)


def _synthesize() -> str:
    """Synthesizes the CDK app and returns the template body."""
    lockfile = CDK_DIR / "package-lock.json"
    install = ["npm", "ci"] if lockfile.exists() else ["npm", "install"]
    subprocess.run(install, cwd=CDK_DIR, check=True, timeout=600)
    subprocess.run(
        ["npx", "cdk", "synth", "--quiet"],
        cwd=CDK_DIR,
        check=True,
        timeout=300,
        env={**os.environ, "CDK_DEFAULT_REGION": REGION},
    )
    return (CDK_DIR / "cdk.out" / "{}.template.json".format(STACK_NAME)).read_text()


@pytest.fixture(scope="module")
def test_env():
    """Deploys the dedicated VPC stack, yields its outputs, deletes it afterwards."""
    _gate()

    template = _synthesize()
    cfn = _session().client("cloudformation")
    try:
        cfn.create_stack(
            StackName=STACK_NAME,
            TemplateBody=template,
            OnFailure="DELETE",
            Tags=[{"Key": SAFETY_TAG, "Value": "true"}],
        )
        cfn.get_waiter("stack_create_complete").wait(
            StackName=STACK_NAME, WaiterConfig={"Delay": 10, "MaxAttempts": 60}
        )
        outputs = {
            o["OutputKey"]: o["OutputValue"]
            for o in cfn.describe_stacks(StackName=STACK_NAME)["Stacks"][0]["Outputs"]
        }
        yield {
            "vpc_id": outputs["VpcId"],
            "subnets": {
                outputs["Subnet0Az"]: outputs["Subnet0Id"],
                outputs["Subnet1Az"]: outputs["Subnet1Id"],
            },
        }
    finally:
        cfn.delete_stack(StackName=STACK_NAME)
        cfn.get_waiter("stack_delete_complete").wait(
            StackName=STACK_NAME, WaiterConfig={"Delay": 10, "MaxAttempts": 60}
        )


@pytest.fixture()
def ec2_client():
    return _session().client("ec2")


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


def assert_safety_tag(ec2_client, subnet_id):
    tags = ec2_client.describe_tags(
        Filters=[
            {"Name": "resource-id", "Values": [subnet_id]},
            {"Name": "key", "Values": [SAFETY_TAG]},
        ]
    )["Tags"]
    assert tags, "refusing to run against a subnet without the {} tag".format(
        SAFETY_TAG
    )


def target_filters(vpc_id):
    return [
        {"Name": "tag:{}".format(SAFETY_TAG), "Values": ["true"]},
        {"Name": "vpc-id", "Values": [vpc_id]},
    ]


def assert_blackhole(ec2_client, acl_id):
    acl = ec2_client.describe_network_acls(NetworkAclIds=[acl_id])["NetworkAcls"][0]
    assert {"Key": "Name", "Value": "blackhole_nacl"} in acl["Tags"]
    deny_all = [
        e
        for e in acl["Entries"]
        if e["RuleAction"] == "deny" and e["CidrBlock"] == "0.0.0.0/0"
    ]
    assert any(e["Egress"] for e in deny_all)
    assert any(not e["Egress"] for e in deny_all)


def test_fail_az_and_recover_az_network(test_env, ec2_client, tmp_path):
    """Calls the extension's Python API directly."""
    from azchaosaws.ec2.actions import fail_az, recover_az

    subnets = test_env["subnets"]
    target_az, other_az = sorted(subnets)
    target_subnet, other_subnet = subnets[target_az], subnets[other_az]
    all_subnets = [target_subnet, other_subnet]

    assert_safety_tag(ec2_client, target_subnet)
    original = acl_associations(ec2_client, all_subnets)
    state_path = str(tmp_path / "it_state")
    state_file = state_path + ".ec2.json"
    configuration = {"aws_region": REGION, "aws_profile_name": PROFILE}
    filters = target_filters(test_env["vpc_id"])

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
    os.remove(state_file)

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
        assert_blackhole(ec2_client, blackhole_acl)
        assert state["Subnets"][0]["After"]["NetworkAclId"] == blackhole_acl
    except Exception:
        # Leave no blackhole behind even if an assertion fails
        recover_az(state_path=state_file, configuration=configuration)
        raise

    # 3. Recover: original association restored, blackhole ACL deleted, state file gone
    assert recover_az(state_path=state_file, configuration=configuration)
    assert acl_associations(ec2_client, all_subnets) == original
    with pytest.raises(ec2_client.exceptions.ClientError, match="NotFound"):
        ec2_client.describe_network_acls(NetworkAclIds=[blackhole_acl])
    assert not os.path.exists(state_file)


def test_chaos_cli_yaml_experiment(test_env, ec2_client, tmp_path):
    """Drives the extension through the chaos CLI with a YAML experiment,
    verifying the Chaos Toolkit layer: experiment loading, env-var configuration
    substitution, string->bool dry_run coercion, and rollbacks."""
    # Prefer the chaos CLI from the running interpreter's environment
    chaos_cli = Path(sys.executable).parent / "chaos"
    if not chaos_cli.exists():
        chaos_cli = shutil.which("chaos")
    if not chaos_cli:
        pytest.skip("chaostoolkit CLI not installed (pip install chaostoolkit)")

    subnets = test_env["subnets"]
    target_az, other_az = sorted(subnets)
    target_subnet, other_subnet = subnets[target_az], subnets[other_az]
    all_subnets = [target_subnet, other_subnet]

    assert_safety_tag(ec2_client, target_subnet)
    original = acl_associations(ec2_client, all_subnets)
    state_path = str(tmp_path / "cli_state")
    state_file = state_path + ".ec2.json"
    journal_path = str(tmp_path / "journal.json")

    env = {
        **os.environ,
        # Ensure the chaos subprocess can import azchaosaws even without `pip install -e .`
        "PYTHONPATH": str(REPO_ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "AWS_PROFILE": PROFILE,
        "AWS_REGION": REGION,
        "AZCT_IT_AZ": target_az,
        "AZCT_IT_VPC_ID": test_env["vpc_id"],
        "AZCT_IT_STATE_PATH": state_path,
    }
    try:
        run = subprocess.run(
            [
                str(chaos_cli),
                "run",
                "--journal-path",
                journal_path,
                "--rollback-strategy=always",
                str(EXPERIMENT),
            ],
            env=env,
            timeout=600,
            capture_output=True,
            text=True,
        )
    finally:
        # Whatever happened, make sure no blackhole survives this test
        if os.path.exists(state_file):
            from azchaosaws.ec2.actions import recover_az

            recover_az(
                state_path=state_file,
                configuration={"aws_region": REGION, "aws_profile_name": PROFILE},
            )

    assert run.returncode == 0, run.stdout + run.stderr

    journal = json.loads(Path(journal_path).read_text())
    assert journal["status"] == "completed"

    # The fail_az activity really blackholed the target subnet mid-experiment...
    [fail_activity] = journal["run"]
    assert fail_activity["status"] == "succeeded"
    fail_output = fail_activity["output"]
    assert fail_output["DryRun"] is False  # "false" (str) was coerced to False
    assert [s["SubnetId"] for s in fail_output["Subnets"]] == [target_subnet]
    blackhole_acl = fail_output["Subnets"][0]["After"]["NetworkAclId"]
    assert blackhole_acl != original[target_subnet]

    # ...and the rollback restored everything
    [rollback_activity] = journal["rollbacks"]
    assert rollback_activity["status"] == "succeeded"
    assert acl_associations(ec2_client, all_subnets) == original
    with pytest.raises(ec2_client.exceptions.ClientError, match="NotFound"):
        ec2_client.describe_network_acls(NetworkAclIds=[blackhole_acl])
