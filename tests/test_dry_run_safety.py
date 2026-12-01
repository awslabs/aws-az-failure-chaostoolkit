"""Dry-run safety net: fail_az with dry_run=True must never call a mutating AWS API.

Each case drives a module's fail_az far enough to reach its mutation points
(targets found, state reported), then asserts only read calls were made.
"""

import os
from unittest.mock import MagicMock, patch

import pytest

MUTATING_CALLS = (
    "set_subnets update_auto_scaling_group suspend_processes resume_processes "
    "stop_instances terminate_instances cancel_spot_instance_requests start_instances "
    "create_network_acl create_network_acl_entry delete_network_acl "
    "replace_network_acl_association "
    "detach_load_balancer_from_subnets disable_availability_zones_for_load_balancer "
    "attach_load_balancer_to_subnets enable_availability_zones_for_load_balancer "
    "reboot_db_instance failover_db_cluster reboot_broker test_failover"
).split()

TAGS = [{"Key": "AZ_FAILURE", "Value": "True"}]


def paginators(pages_by_operation):
    return lambda op: MagicMock(
        paginate=MagicMock(return_value=pages_by_operation.get(op, []))
    )


def assert_read_only(mock_client):
    mutated = [c for c in MUTATING_CALLS if getattr(mock_client, c).called]
    assert not mutated, "dry_run must not mutate, but called: {}".format(mutated)


def run_elbv2(m):
    from azchaosaws.elbv2.actions import fail_az

    lb = {
        "LoadBalancerArn": "arn:alb-1",
        "LoadBalancerName": "alb-1",
        "Type": "application",
        "State": {"Code": "active"},
        "AvailabilityZones": [{"ZoneName": z, "SubnetId": "alb-1-" + z} for z in "abc"],
    }
    m.get_paginator = paginators({"describe_load_balancers": [{"LoadBalancers": [lb]}]})
    m.describe_tags.return_value = {
        "TagDescriptions": [{"ResourceArn": "arn:alb-1", "Tags": TAGS}]
    }
    path = "test_dry_run.elbv2.json"
    state = fail_az(az="a", dry_run=True, state_path=path)
    os.remove(path)
    assert state["LoadBalancers"], "dry run should still report its targets"


def run_asg(m):
    from azchaosaws.asg.actions import fail_az

    def asg(name, zones):
        return {
            "AutoScalingGroupName": name,
            "AvailabilityZones": list(zones),
            "SuspendedProcesses": [],
            "VPCZoneIdentifier": ",".join(name + "-" + z for z in zones),
            "MinSize": 1,
            "MaxSize": 3,
            "DesiredCapacity": 2,
        }

    m.get_paginator = paginators(
        {
            "describe_auto_scaling_groups": [
                {"AutoScalingGroups": [asg("asg-multi", "ab"), asg("asg-single", "a")]}
            ],
            "describe_subnets": [
                {
                    "Subnets": [
                        {"SubnetId": "asg-multi-a", "AvailabilityZone": "a"},
                        {"SubnetId": "asg-multi-b", "AvailabilityZone": "b"},
                    ]
                }
            ],
        }
    )
    path = "test_dry_run.asg.json"
    state = fail_az(az="a", dry_run=True, state_path=path)
    os.remove(path)
    assert len(state["AutoScalingGroups"]) == 2


def run_ec2_network(m):
    from azchaosaws.ec2.actions import fail_az

    m.get_paginator = paginators(
        {
            "describe_subnets": [
                {
                    "Subnets": [
                        {"SubnetId": "s-1", "VpcId": "v-1", "AvailabilityZone": "a"}
                    ]
                }
            ]
        }
    )
    m.describe_network_acls.return_value = {
        "NetworkAcls": [
            {
                "NetworkAclId": "acl-1",
                "VpcId": "v-1",
                "Tags": [],
                "Associations": [
                    {
                        "NetworkAclAssociationId": "as-1",
                        "NetworkAclId": "acl-1",
                        "SubnetId": "s-1",
                    }
                ],
            }
        ]
    }
    path = "test_dry_run.ec2net.json"
    fail_az(az="a", dry_run=True, failure_type="network", state_path=path)
    os.remove(path)


def run_ec2_instance(m):
    from azchaosaws.ec2.actions import fail_az

    m.get_paginator = paginators(
        {
            "describe_instances": [
                {"Reservations": [{"Instances": [{"InstanceId": "i-1"}]}]}
            ]
        }
    )
    path = "test_dry_run.ec2inst.json"
    state = fail_az(az="a", dry_run=True, failure_type="instance", state_path=path)
    os.remove(path)
    assert state["Instances"], "dry run should still report its targets"


def run_elb(m):
    from azchaosaws.elb.actions import fail_az

    lb = {
        "LoadBalancerName": "clb-1",
        "AvailabilityZones": ["a", "b"],
        "Subnets": ["s-a", "s-b"],
        "VPCId": "v-1",
    }
    m.get_paginator = paginators(
        {
            "describe_load_balancers": [{"LoadBalancerDescriptions": [lb]}],
            "describe_subnets": [
                {"Subnets": [{"SubnetId": "s-a", "AvailabilityZone": "a"}]}
            ],
        }
    )
    m.describe_tags.return_value = {
        "TagDescriptions": [{"LoadBalancerName": "clb-1", "Tags": TAGS}]
    }
    m.describe_vpcs.return_value = {"Vpcs": []}
    m.describe_load_balancers.return_value = {"LoadBalancerDescriptions": [lb]}
    path = "test_dry_run.elb.json"
    state = fail_az(az="a", dry_run=True, state_path=path)
    os.remove(path)
    assert state["LoadBalancers"], "dry run should still report its targets"


def run_rds(m):
    from azchaosaws.rds.actions import fail_az

    m.get_paginator = paginators(
        {
            "describe_db_instances": [
                {
                    "DBInstances": [
                        {
                            "DBInstanceIdentifier": "db-1",
                            "AvailabilityZone": "a",
                            "MultiAZ": True,
                            "TagList": TAGS,
                        }
                    ]
                }
            ],
            "describe_db_clusters": [{"DBClusters": []}],
        }
    )
    fail_az(az="a", dry_run=True)


def run_mq(m):
    from azchaosaws.mq.actions import fail_az

    m.get_paginator = paginators(
        {
            "list_brokers": [
                {
                    "BrokerSummaries": [
                        {
                            "BrokerArn": "arn:b-1",
                            "BrokerId": "b-1",
                            "DeploymentMode": "ACTIVE_STANDBY_MULTI_AZ",
                            "EngineType": "ActiveMQ",
                        }
                    ]
                }
            ],
            "describe_subnets": [{"Subnets": [{"SubnetId": "s-a"}]}],
        }
    )
    m.describe_broker.return_value = {
        "Tags": {"AZ_FAILURE": "True"},
        "SubnetIds": ["s-a"],
    }
    fail_az(az="a", dry_run=True)


CASES = {
    "azchaosaws.elbv2.actions": run_elbv2,
    "azchaosaws.asg.actions": run_asg,
    "azchaosaws.ec2.actions:network": run_ec2_network,
    "azchaosaws.ec2.actions:instance": run_ec2_instance,
    "azchaosaws.elb.actions": run_elb,
    "azchaosaws.rds.actions": run_rds,
    "azchaosaws.mq.actions": run_mq,
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_fail_az_dry_run_makes_no_mutating_calls(case):
    module = case.split(":")[0]
    m = MagicMock()
    with patch("{}.client".format(module), autospec=True, return_value=m):
        CASES[case](m)
    assert_read_only(m)


@patch(
    "azchaosaws.elasticache.actions.get_elasticache_primary_nodes_by_az_and_tags",
    return_value=[],
)
@patch(
    "azchaosaws.elasticache.actions.filter_primary_nodes_by_cluster_id_and_az_and_tags"
)
@patch("azchaosaws.elasticache.actions.client", autospec=True)
def test_elasticache_fail_az_dry_run_makes_no_mutating_calls(
    client, filter_nodes, get_nodes
):
    from azchaosaws.elasticache.actions import fail_az

    m = MagicMock()
    client.return_value = m
    filter_nodes.return_value = [
        {
            "CacheClusterId": "rg-0001-001",
            "ReplicationGroupId": "rg",
            "NodeGroupId": "0001",
            "ClusterEnabled": True,
        }
    ]

    state = fail_az(az="a", dry_run=True, replication_groups=[{}])

    assert state["Shards"]["Success"], "dry run should still report its targets"
    assert_read_only(m)
