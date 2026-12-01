"""Regression tests for failures part way through fail_az / recover_az."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from chaoslib.exceptions import FailedActivity

TAGS = [{"Key": "AZ_FAILURE", "Value": "True"}]


def client_error(code="InternalError"):
    return ClientError({"Error": {"Code": code, "Message": code}}, "Op")


def paginators(pages_by_operation):
    return lambda op: MagicMock(
        paginate=MagicMock(return_value=pages_by_operation.get(op, []))
    )


def read_and_remove(path):
    with open(path) as f:
        state = json.load(f)
    os.remove(path)
    return state


def alb(name, zones, lb_type="application"):
    return {
        "LoadBalancerArn": "arn:{}".format(name),
        "LoadBalancerName": name,
        "Type": lb_type,
        "State": {"Code": "active"},
        "AvailabilityZones": [
            {"ZoneName": z, "SubnetId": "{}-{}".format(name, z)} for z in zones
        ],
    }


# --- ELBv2 -------------------------------------------------------------------


@patch("azchaosaws.elbv2.actions.client", autospec=True)
def test_elbv2_writes_partial_state_when_set_subnets_fails(client):
    from azchaosaws.elbv2.actions import fail_az

    m = MagicMock()
    client.return_value = m
    lbs = [alb("alb-1", "abc"), alb("alb-2", "abc")]
    m.get_paginator = paginators({"describe_load_balancers": [{"LoadBalancers": lbs}]})
    m.describe_tags.return_value = {
        "TagDescriptions": [
            {"ResourceArn": lb["LoadBalancerArn"], "Tags": TAGS} for lb in lbs
        ]
    }
    m.set_subnets.side_effect = [{}, client_error()]
    path = "test_elbv2_partial.json"

    with pytest.raises(ClientError):
        fail_az(az="a", dry_run=False, state_path=path)

    state = read_and_remove(path)
    assert [lb["LoadBalancerName"] for lb in state["LoadBalancers"]] == ["alb-1"]
    assert state["LoadBalancers"][0]["Before"]["SubnetIds"] == [
        "alb-1-a",
        "alb-1-b",
        "alb-1-c",
    ]


@patch("azchaosaws.elbv2.actions.client", autospec=True)
def test_elbv2_skips_ineligible_lbs_instead_of_aborting(client):
    from azchaosaws.elbv2.actions import fail_az

    m = MagicMock()
    client.return_value = m
    lbs = [
        alb("alb-2az", "ab"),
        alb("nlb-2az", "ab", lb_type="network"),
        alb("alb-3az", "abc"),
    ]
    m.get_paginator = paginators({"describe_load_balancers": [{"LoadBalancers": lbs}]})
    m.describe_tags.return_value = {
        "TagDescriptions": [
            {"ResourceArn": lb["LoadBalancerArn"], "Tags": TAGS} for lb in lbs
        ]
    }
    path = "test_elbv2_skip.json"

    state = fail_az(az="a", dry_run=False, state_path=path)
    os.remove(path)

    m.set_subnets.assert_called_once_with(
        LoadBalancerArn="arn:alb-3az", Subnets=["alb-3az-b", "alb-3az-c"]
    )
    assert [lb["LoadBalancerName"] for lb in state["LoadBalancers"]] == ["alb-3az"]
    m.describe_load_balancers.assert_not_called()


# --- EC2 ---------------------------------------------------------------------


@patch("azchaosaws.ec2.actions.client", autospec=True)
def test_ec2_instance_failure_records_stopped_instances_when_later_call_fails(client):
    from azchaosaws.ec2.actions import fail_az

    m = MagicMock()
    client.return_value = m
    m.get_paginator = paginators(
        {
            "describe_instances": [
                {
                    "Reservations": [
                        {
                            "Instances": [
                                {"InstanceId": "i-normal"},
                                {
                                    "InstanceId": "i-spot",
                                    "InstanceLifecycle": "spot",
                                    "SpotInstanceRequestId": "sir-1",
                                },
                            ]
                        }
                    ]
                }
            ],
            "describe_spot_instance_requests": [
                {
                    "SpotInstanceRequests": [
                        {
                            "InstanceId": "i-spot",
                            "SpotInstanceRequestId": "sir-1",
                            "Type": "persistent",
                        }
                    ]
                }
            ],
        }
    )
    normal_response = {
        "StoppingInstances": [
            {
                "InstanceId": "i-normal",
                "PreviousState": {"Name": "running"},
                "CurrentState": {"Name": "stopping"},
            }
        ]
    }
    m.stop_instances.side_effect = [
        normal_response,
        client_error("UnsupportedOperation"),
    ]
    path = "test_ec2_instance_partial.json"

    with pytest.raises(ClientError):
        fail_az(az="a", dry_run=False, failure_type="instance", state_path=path)

    state = read_and_remove(path)
    assert state["Instances"] == [
        {
            "InstanceId": "i-normal",
            "Before": {"State": "running"},
            "After": {"State": "stopping"},
        }
    ]


@patch("azchaosaws.ec2.actions.client", autospec=True)
def test_ec2_network_failure_records_replaced_acls_when_later_call_fails(client):
    from azchaosaws.ec2.actions import fail_az

    m = MagicMock()
    client.return_value = m
    subnets = [
        {"SubnetId": s, "VpcId": "vpc-1", "AvailabilityZone": "a"}
        for s in ("subnet-1", "subnet-2")
    ]
    m.get_paginator = paginators({"describe_subnets": [{"Subnets": subnets}]})
    m.describe_network_acls.return_value = {
        "NetworkAcls": [
            {
                "NetworkAclId": "acl-orig",
                "VpcId": "vpc-1",
                "Tags": [],
                "Associations": [
                    {
                        "NetworkAclAssociationId": "aclassoc-{}".format(s),
                        "NetworkAclId": "acl-orig",
                        "SubnetId": s,
                    }
                    for s in ("subnet-1", "subnet-2")
                ],
            }
        ]
    }
    m.create_network_acl.return_value = {"NetworkAcl": {"NetworkAclId": "acl-bh"}}
    m.replace_network_acl_association.side_effect = [
        {"NewAssociationId": "aclassoc-new-1"},
        client_error(),
    ]
    path = "test_ec2_network_partial.json"

    with pytest.raises(ClientError):
        fail_az(az="a", dry_run=False, failure_type="network", state_path=path)

    state = read_and_remove(path)
    assert state["Subnets"] == [
        {
            "SubnetId": "subnet-1",
            "VpcId": "vpc-1",
            "Before": {
                "NetworkAclAssociationId": "aclassoc-subnet-1",
                "NetworkAclId": "acl-orig",
            },
            "After": {
                "NetworkAclAssociationId": "aclassoc-new-1",
                "NetworkAclId": "acl-bh",
            },
        }
    ]


def test_ec2_no_state_file_when_nothing_changed():
    from azchaosaws.ec2.actions import fail_az

    with patch("azchaosaws.ec2.actions.client", autospec=True) as client:
        m = MagicMock()
        client.return_value = m
        m.get_paginator = paginators({"describe_instances": []})
        path = "test_ec2_nothing_changed.json"

        with pytest.raises(FailedActivity):
            fail_az(az="a", dry_run=False, failure_type="instance", state_path=path)

        assert not os.path.exists(path)


def test_restore_network_acls_is_idempotent():
    from azchaosaws.ec2.actions import restore_network_acls

    m = MagicMock()

    def state(subnet):
        return {
            "SubnetId": subnet,
            "Before": {"NetworkAclId": "acl-orig"},
            "After": {
                "NetworkAclId": "acl-bh",
                "NetworkAclAssociationId": "aclassoc-stale",
            },
        }

    current = [
        # Already rolled back by a previous, failed recover_az run
        {"SubnetId": "subnet-1", "NetworkAclId": "acl-orig"},
        # Still on the blackhole ACL, with a different association id than in the state file
        {"SubnetId": "subnet-2", "NetworkAclId": "acl-bh"},
        # Changed by someone else since fail_az: leave it alone
        {"SubnetId": "subnet-3", "NetworkAclId": "acl-other"},
    ]
    m.get_paginator = paginators(
        {
            "describe_network_acls": [
                {
                    "NetworkAcls": [
                        {
                            "NetworkAclId": c["NetworkAclId"],
                            "Associations": [
                                dict(
                                    c,
                                    NetworkAclAssociationId="aclassoc-cur-{}".format(
                                        c["SubnetId"]
                                    ),
                                )
                            ],
                        }
                        for c in current
                    ]
                }
            ]
        }
    )
    m.delete_network_acl.side_effect = client_error("InvalidNetworkAclID.NotFound")

    restore_network_acls(m, [state("subnet-1"), state("subnet-2"), state("subnet-3")])

    m.replace_network_acl_association.assert_called_once_with(
        AssociationId="aclassoc-cur-subnet-2", NetworkAclId="acl-orig"
    )
    m.delete_network_acl.assert_called_once_with(NetworkAclId="acl-bh")


def test_restore_network_acls_raises_other_delete_errors():
    from azchaosaws.ec2.actions import restore_network_acls

    m = MagicMock()
    m.get_paginator = paginators({"describe_network_acls": [{"NetworkAcls": []}]})
    m.delete_network_acl.side_effect = client_error("DependencyViolation")

    with pytest.raises(ClientError):
        restore_network_acls(
            m,
            [
                {
                    "SubnetId": "subnet-1",
                    "Before": {"NetworkAclId": "acl-orig"},
                    "After": {"NetworkAclId": "acl-bh"},
                }
            ],
        )


def test_partition_instances_for_start_uses_one_describe():
    from azchaosaws.ec2.actions import partition_instances_for_start

    m = MagicMock()
    instances = [
        {"InstanceId": "i-1", "State": {"Name": "stopped"}},
        {"InstanceId": "i-2", "State": {"Name": "stopping"}},
        {"InstanceId": "i-3", "State": {"Name": "terminated"}},
    ]
    m.get_paginator = MagicMock(
        side_effect=paginators(
            {"describe_instances": [{"Reservations": [{"Instances": instances}]}]}
        )
    )

    assert partition_instances_for_start(m, ["i-1", "i-2", "i-3", "i-4"]) == (
        ["i-1"],
        ["i-2"],
        ["i-3", "i-4"],
    )
    m.get_paginator.assert_called_once_with("describe_instances")


# --- ASG ---------------------------------------------------------------------


def asg(name, zones):
    return {
        "AutoScalingGroupName": name,
        "AvailabilityZones": list(zones),
        "SuspendedProcesses": [],
        "VPCZoneIdentifier": ",".join("{}-{}".format(name, z) for z in zones),
        "MinSize": 1,
        "MaxSize": 3,
        "DesiredCapacity": 2,
    }


def asg_paginators(asgs):
    return paginators(
        {
            "describe_auto_scaling_groups": [{"AutoScalingGroups": asgs}],
            "describe_subnets": [
                {
                    "Subnets": [
                        {"SubnetId": s, "AvailabilityZone": s.rsplit("-", 1)[1]}
                        for a in asgs
                        for s in a["VPCZoneIdentifier"].split(",")
                    ]
                }
            ],
        }
    )


def test_get_asg_by_tags_pairs_keys_with_values():
    from azchaosaws.asg.actions import get_asg_by_tags

    m = MagicMock()
    m.get_paginator.return_value.paginate.return_value = [
        {"AutoScalingGroups": [asg("asg-1", "ab")]}
    ]

    get_asg_by_tags(
        m, [{"Key": "Env", "Value": "test"}, {"Key": "AZ_FAILURE", "Value": "True"}]
    )

    m.get_paginator.assert_called_once_with("describe_auto_scaling_groups")
    m.get_paginator.return_value.paginate.assert_called_once_with(
        Filters=[
            {"Name": "tag:Env", "Values": ["test"]},
            {"Name": "tag:AZ_FAILURE", "Values": ["True"]},
        ]
    )


@patch("azchaosaws.asg.actions.client", autospec=True)
def test_asg_writes_partial_state_and_skips_other_azs(client):
    from azchaosaws.asg.actions import fail_az

    m = MagicMock()
    client.return_value = m
    m.get_paginator = asg_paginators(
        [asg("asg-1", "ab"), asg("asg-2", "ab"), asg("asg-other-az", "bc")]
    )
    # suspend asg-1, update asg-1, suspend asg-2, update asg-2 fails
    m.update_auto_scaling_group.side_effect = [{}, client_error()]
    path = "test_asg_partial.json"

    with pytest.raises(ClientError):
        fail_az(az="a", dry_run=False, tags=TAGS, state_path=path)

    state = read_and_remove(path)
    assert [a["AutoScalingGroupName"] for a in state["AutoScalingGroups"]] == ["asg-1"]
    # asg-2 had AZRebalance suspended, the failed update undoes it
    m.resume_processes.assert_called_once_with(
        AutoScalingGroupName="asg-2", ScalingProcesses=["AZRebalance"]
    )
    m.describe_auto_scaling_groups.assert_not_called()


# --- EKS ---------------------------------------------------------------------


@patch("azchaosaws.eks.actions.get_asgs_of_nodegroups_by_az")
@patch("azchaosaws.eks.actions.get_clusters_by_tags")
@patch("azchaosaws.eks.actions.client", autospec=True)
def test_eks_raises_without_changes_when_no_cluster_has_targets(
    client, get_clusters, get_asgs
):
    from azchaosaws.eks.actions import fail_az

    m = MagicMock()
    client.return_value = m
    get_clusters.return_value = [{"name": "fargate-only"}]
    get_asgs.return_value = {}
    path = "test_eks_no_targets.json"

    with pytest.raises(FailedActivity):
        fail_az(az="a", dry_run=False, state_path=path)

    assert not os.path.exists(path)
    m.update_auto_scaling_group.assert_not_called()


@patch("azchaosaws.eks.actions.remove_az_subnets")
@patch("azchaosaws.eks.actions.asg_in_single_az", return_value=False)
@patch("azchaosaws.eks.actions.get_asgs_of_nodegroups_by_az")
@patch("azchaosaws.eks.actions.get_clusters_by_tags")
@patch("azchaosaws.eks.actions.client", autospec=True)
def test_eks_skips_cluster_without_targets_and_persists_partial_state(
    client, get_clusters, get_asgs, single_az, remove_az_subnets
):
    from azchaosaws.eks.actions import fail_az

    client.return_value = MagicMock()
    get_clusters.return_value = [{"name": "a-fargate"}, {"name": "b-managed"}]
    get_asgs.side_effect = lambda az, cluster_name, **kw: (
        {}
        if cluster_name == "a-fargate"
        else {
            "ClusterName": cluster_name,
            "NodeGroups": [
                {"NodeGroupName": "ng-1", "AutoScalingGroups": ["asg-1", "asg-2"]}
            ],
        }
    )
    asg_1_state = {"AutoScalingGroupName": "asg-1", "Before": {}, "After": {}}
    remove_az_subnets.side_effect = [asg_1_state, client_error()]
    path = "test_eks_partial.json"

    with pytest.raises(ClientError):
        fail_az(az="a", dry_run=False, failure_type="network", state_path=path)

    state = read_and_remove(path)
    assert [c["ClusterName"] for c in state["Clusters"]] == ["b-managed"]
    assert state["Clusters"][0]["NodeGroups"][0]["AutoScalingGroups"] == [asg_1_state]


# --- RDS ---------------------------------------------------------------------


@patch("azchaosaws.rds.actions.client", autospec=True)
def test_rds_uses_fetched_instances_for_writer_az(client):
    from azchaosaws.rds.actions import fail_az

    m = MagicMock()
    client.return_value = m
    m.get_paginator = paginators(
        {
            "describe_db_instances": [
                {
                    "DBInstances": [
                        {
                            "DBInstanceIdentifier": "writer-1",
                            "AvailabilityZone": "a",
                            "MultiAZ": False,
                            "TagList": [],
                        }
                    ]
                }
            ],
            "describe_db_clusters": [
                {
                    "DBClusters": [
                        {
                            "DBClusterIdentifier": "cluster-1",
                            "MultiAZ": True,
                            "TagList": TAGS,
                            "DBClusterMembers": [
                                {
                                    "DBInstanceIdentifier": "writer-1",
                                    "IsClusterWriter": True,
                                }
                            ],
                        }
                    ]
                }
            ],
        }
    )

    fail_az(az="a", dry_run=False, tags=TAGS)

    m.describe_db_instances.assert_not_called()
    m.failover_db_cluster.assert_called_once_with(DBClusterIdentifier="cluster-1")


# --- ElastiCache -------------------------------------------------------------


@patch("azchaosaws.elasticache.actions.sleep")
@patch("azchaosaws.elasticache.actions.cluster_available_waiter")
@patch(
    "azchaosaws.elasticache.actions.get_elasticache_primary_nodes_by_az_and_tags",
    return_value=[],
)
@patch(
    "azchaosaws.elasticache.actions.filter_primary_nodes_by_cluster_id_and_az_and_tags"
)
@patch("azchaosaws.elasticache.actions.client", autospec=True)
def test_elasticache_waits_per_node_from_failover_time(
    client, filter_nodes, get_nodes, waiter_factory, sleep
):
    from azchaosaws.elasticache.actions import fail_az

    m = MagicMock()
    client.return_value = m
    filter_nodes.return_value = [
        {
            "CacheClusterId": "rg-{}-001".format(n),
            "ReplicationGroupId": "rg",
            "NodeGroupId": n,
            "ClusterEnabled": True,
        }
        for n in ("0001", "0002")
    ]
    waiter = waiter_factory.return_value
    # The first wait fails: the failover was still issued, so it must not be reported as failed
    waiter.wait.side_effect = [Exception("Max attempts exceeded"), None]

    result = fail_az(az="a", dry_run=False, replication_groups=[{}])

    assert [n["NodeGroupId"] for n in result["Shards"]["Success"]] == ["0001", "0002"]
    assert result["Shards"]["Failed"] == []
    for call in waiter_factory.call_args_list:
        assert "count" not in call.kwargs
    waits = waiter.wait.call_args_list
    assert [w.kwargs["SourceIdentifier"] for w in waits] == [
        "rg-0001-001",
        "rg-0002-001",
    ]
    assert all("StartTime" in w.kwargs and "Duration" not in w.kwargs for w in waits)


# --- args_fmt ----------------------------------------------------------------


def test_missing_dry_run_reports_friendly_error():
    from azchaosaws.rds.actions import fail_az

    with pytest.raises(FailedActivity, match="dry_run"):
        fail_az(az="a")


# --- Review follow-ups ---------------------------------------------------------


@pytest.mark.parametrize("module", ["ec2", "eks"])
def test_invalid_failure_type_fails_fast_without_state_file(module):
    import importlib

    actions = importlib.import_module("azchaosaws.{}.actions".format(module))
    path = "test_invalid_failure_type.{}.json".format(module)

    with patch.object(actions, "client", autospec=True):
        with pytest.raises(FailedActivity, match="failure_type"):
            actions.fail_az(
                az="a", dry_run=False, failure_type="instances", state_path=path
            )

    assert not os.path.exists(path)


def test_stop_instances_can_skip_instead_of_raise_when_az_empty():
    from azchaosaws.ec2.actions import stop_instances

    m = MagicMock()
    m.get_paginator = paginators({"describe_instances": [{"Reservations": []}]})

    with pytest.raises(FailedActivity):
        stop_instances(m, az="a", dry_run=False)

    assert stop_instances(m, az="a", dry_run=False, raise_on_empty=False) == {}


def test_network_failure_deletes_unused_blackhole_acl_on_error():
    from azchaosaws.ec2.actions import network_failure

    m = MagicMock()
    m.describe_network_acls.return_value = {
        "NetworkAcls": [
            {
                "NetworkAclId": "acl-orig",
                "VpcId": "v-1",
                "Tags": [],
                "Associations": [
                    {
                        "NetworkAclAssociationId": "as-1",
                        "NetworkAclId": "acl-orig",
                        "SubnetId": "s-1",
                    }
                ],
            }
        ]
    }
    m.create_network_acl.return_value = {"NetworkAcl": {"NetworkAclId": "acl-bh"}}
    # ACL created, but the very first association replacement fails
    m.replace_network_acl_association.side_effect = client_error()
    results = []

    with pytest.raises(ClientError):
        network_failure(
            m, vpc_ids=["v-1"], subnet_ids=["s-1"], dry_run=False, results=results
        )

    assert results == [], "no subnet was changed, so no state should be recorded"
    m.delete_network_acl.assert_called_once_with(NetworkAclId="acl-bh")


@patch("azchaosaws.mq.actions.client", autospec=True)
def test_mq_matches_uppercase_engine_type_from_real_api(client):
    from azchaosaws.mq.actions import fail_az

    m = MagicMock()
    client.return_value = m
    pages = {
        "list_brokers": [
            {
                "BrokerSummaries": [
                    {
                        "BrokerArn": "arn:b-1",
                        "BrokerId": "b-1",
                        # Real API value per the EngineType enum (not "ActiveMQ")
                        "EngineType": "ACTIVEMQ",
                        "DeploymentMode": "ACTIVE_STANDBY_MULTI_AZ",
                    }
                ]
            }
        ],
        "describe_subnets": [{"Subnets": [{"SubnetId": "s-a"}]}],
    }
    m.get_paginator = lambda op: MagicMock(paginate=MagicMock(return_value=pages[op]))
    m.describe_broker.return_value = {
        "Tags": {"AZ_FAILURE": "True"},
        "SubnetIds": ["s-a"],
    }

    result = fail_az(az="a", dry_run=False)

    m.reboot_broker.assert_called_once_with(BrokerId="b-1")
    assert result["Brokers"]["Success"]["BrokerIds"] == ["b-1"]
