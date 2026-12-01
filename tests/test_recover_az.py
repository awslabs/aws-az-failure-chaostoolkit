"""Tests for the recover_az rollback paths (previously untested)."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest
from chaoslib.exceptions import FailedActivity


def write_state(path, state):
    with open(path, "w") as f:
        json.dump(state, f)


def paginators(pages_by_operation):
    return lambda op: MagicMock(
        paginate=MagicMock(return_value=pages_by_operation.get(op, []))
    )


def test_recover_az_refuses_dry_run_state():
    from azchaosaws.asg.actions import recover_az

    path = "test_recover_dryrun.asg.json"
    write_state(path, {"DryRun": True, "AutoScalingGroups": []})
    try:
        with pytest.raises(FailedActivity, match="dry run"):
            recover_az(state_path=path)
    finally:
        os.remove(path)


def test_recover_az_requires_state_file():
    from azchaosaws.asg.actions import recover_az

    with pytest.raises(FailedActivity, match="rollback"):
        recover_az(state_path="test_recover_missing.asg.json")


@patch("azchaosaws.asg.actions.client", autospec=True)
def test_asg_recover_restores_subnets_azrebalance_and_capacity(client):
    from azchaosaws.asg.actions import recover_az

    m = MagicMock()
    client.return_value = m
    asgs = {
        name: {
            "AutoScalingGroupName": name,
            "MinSize": 0,
            "MaxSize": 0,
            "DesiredCapacity": 0,
        }
        for name in ("asg-multi", "asg-single")
    }

    def describe_paginate(AutoScalingGroupNames=None, **kw):
        names = AutoScalingGroupNames or list(asgs)
        return [{"AutoScalingGroups": [asgs[n] for n in names]}]

    m.get_paginator = lambda op: MagicMock(
        paginate=MagicMock(side_effect=describe_paginate)
    )
    path = "test_recover.asg.json"
    write_state(
        path,
        {
            "AvailabilityZone": "a",
            "DryRun": False,
            "AutoScalingGroups": [
                {
                    "AutoScalingGroupName": "asg-multi",
                    "Before": {
                        "SubnetIds": ["s-a", "s-b"],
                        "AZRebalance": True,
                    },
                    "After": {"SubnetIds": ["s-b"], "AZRebalance": False},
                },
                {
                    "AutoScalingGroupName": "asg-single",
                    "Before": {"MinSize": 1, "MaxSize": 3, "DesiredCapacity": 2},
                    "After": {"MinSize": 0, "MaxSize": 0, "DesiredCapacity": 0},
                },
            ],
        },
    )

    assert recover_az(state_path=path) is True

    m.resume_processes.assert_called_once_with(
        AutoScalingGroupName="asg-multi", ScalingProcesses=["AZRebalance"]
    )
    m.update_auto_scaling_group.assert_any_call(
        AutoScalingGroupName="asg-multi", VPCZoneIdentifier="s-a,s-b"
    )
    m.update_auto_scaling_group.assert_any_call(
        AutoScalingGroupName="asg-single", MinSize=1, MaxSize=3, DesiredCapacity=2
    )
    assert not os.path.exists(path), "state file should be removed after rollback"


@patch("azchaosaws.elbv2.actions.client", autospec=True)
def test_elbv2_recover_restores_subnets_and_removes_state(client):
    from azchaosaws.elbv2.actions import recover_az

    m = MagicMock()
    client.return_value = m
    m.describe_load_balancers.return_value = {
        "LoadBalancers": [
            {
                "LoadBalancerArn": "arn:alb-1",
                "LoadBalancerName": "alb-1",
                "Type": "application",
                "State": {"Code": "active"},
            }
        ]
    }
    path = "test_recover.elbv2.json"
    write_state(
        path,
        {
            "AvailabilityZone": "a",
            "DryRun": False,
            "LoadBalancers": [
                {
                    "LoadBalancerName": "alb-1",
                    "Type": "application",
                    "Before": {"SubnetIds": ["s-a", "s-b", "s-c"]},
                    "After": {"SubnetIds": ["s-b", "s-c"]},
                }
            ],
        },
    )

    assert recover_az(state_path=path) is True

    m.set_subnets.assert_called_once_with(
        LoadBalancerArn="arn:alb-1", Subnets=["s-a", "s-b", "s-c"]
    )
    assert not os.path.exists(path)


@patch("azchaosaws.elb.actions.client", autospec=True)
def test_elb_recover_reattaches_subnets_and_azs(client):
    from azchaosaws.elb.actions import recover_az

    m = MagicMock()
    client.return_value = m
    path = "test_recover.elb.json"
    write_state(
        path,
        {
            "AvailabilityZone": "a",
            "DryRun": False,
            "LoadBalancers": [
                {
                    "LoadBalancerName": "clb-nondefault",
                    "Before": {"SubnetIds": ["s-a", "s-b"]},
                    "After": {"SubnetIds": ["s-b"]},
                },
                {
                    "LoadBalancerName": "clb-default",
                    "Before": {"AvailabilityZones": ["a", "b"]},
                    "After": {"AvailabilityZones": ["b"]},
                },
            ],
        },
    )

    assert recover_az(state_path=path) is True

    m.attach_load_balancer_to_subnets.assert_called_once_with(
        LoadBalancerName="clb-nondefault", Subnets=["s-a", "s-b"]
    )
    m.enable_availability_zones_for_load_balancer.assert_called_once_with(
        LoadBalancerName="clb-default", AvailabilityZones=["a", "b"]
    )
    assert not os.path.exists(path)


@patch("azchaosaws.ec2.actions.client", autospec=True)
def test_ec2_recover_restores_acls_and_starts_instances(client):
    from azchaosaws.ec2.actions import recover_az

    m = MagicMock()
    client.return_value = m
    m.get_paginator = paginators(
        {
            # Subnet still on the blackhole ACL; instance stopped
            "describe_network_acls": [
                {
                    "NetworkAcls": [
                        {
                            "NetworkAclId": "acl-bh",
                            "Associations": [
                                {
                                    "NetworkAclAssociationId": "as-cur",
                                    "NetworkAclId": "acl-bh",
                                    "SubnetId": "s-1",
                                }
                            ],
                        }
                    ]
                }
            ],
            "describe_instances": [
                {
                    "Reservations": [
                        {
                            "Instances": [
                                {"InstanceId": "i-1", "State": {"Name": "stopped"}}
                            ]
                        }
                    ]
                }
            ],
        }
    )
    path = "test_recover.ec2.json"
    write_state(
        path,
        {
            "AvailabilityZone": "a",
            "DryRun": False,
            "Subnets": [
                {
                    "SubnetId": "s-1",
                    "VpcId": "v-1",
                    "Before": {
                        "NetworkAclId": "acl-orig",
                        "NetworkAclAssociationId": "as-old",
                    },
                    "After": {
                        "NetworkAclId": "acl-bh",
                        "NetworkAclAssociationId": "as-stale",
                    },
                }
            ],
            "Instances": [
                {
                    "InstanceId": "i-1",
                    "Before": {"State": "running"},
                    "After": {"State": "stopping"},
                }
            ],
        },
    )

    assert recover_az(state_path=path) is True

    # Restored using the subnet's CURRENT association id, not the stale one from the state file
    m.replace_network_acl_association.assert_called_once_with(
        AssociationId="as-cur", NetworkAclId="acl-orig"
    )
    m.delete_network_acl.assert_called_once_with(NetworkAclId="acl-bh")
    m.start_instances.assert_called_once_with(InstanceIds=["i-1"])
    assert not os.path.exists(path)


@patch("azchaosaws.ec2.actions.client", autospec=True)
def test_ec2_recover_fails_while_instances_still_stopping(client):
    from azchaosaws.ec2.actions import recover_az

    m = MagicMock()
    client.return_value = m
    m.get_paginator = paginators(
        {
            "describe_instances": [
                {
                    "Reservations": [
                        {
                            "Instances": [
                                {"InstanceId": "i-1", "State": {"Name": "stopping"}}
                            ]
                        }
                    ]
                }
            ]
        }
    )
    path = "test_recover_stopping.ec2.json"
    write_state(
        path,
        {
            "AvailabilityZone": "a",
            "DryRun": False,
            "Subnets": [],
            "Instances": [
                {
                    "InstanceId": "i-1",
                    "Before": {"State": "running"},
                    "After": {"State": "stopping"},
                }
            ],
        },
    )

    try:
        with pytest.raises(FailedActivity, match="stopping"):
            recover_az(state_path=path)
        m.start_instances.assert_not_called()
        # State file must survive a failed rollback so it can be retried
        assert os.path.exists(path)
    finally:
        os.remove(path)
