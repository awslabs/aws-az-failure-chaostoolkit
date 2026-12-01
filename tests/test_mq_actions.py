from unittest.mock import MagicMock, patch

from azchaosaws.mq.actions import fail_az


@patch("azchaosaws.mq.actions.client", autospec=True)
def test_fail_az_activemq(client):
    mock_client = MagicMock()
    client.return_value = mock_client
    az = "ap-southeast-1a"
    dry_run = False
    broker_id = "b-1234a5b6-78cd-901e-2fgh-3i45j6k178l9"

    mock_client.get_paginator = get_mock_paginate

    mock_client.describe_broker.return_value = {
        "Tags": {"AZ_FAILURE": "True"},
        "SubnetIds": ["subnet-az-a", "subnet-az-b"],
    }

    fail_az(az=az, dry_run=dry_run)

    mock_client.reboot_broker.assert_called_with(BrokerId=broker_id)


def get_mock_paginate(operation_name):
    return {
        "list_brokers": MagicMock(
            paginate=MagicMock(
                return_value=[
                    {
                        "BrokerSummaries": [
                            {
                                "BrokerArn": "arn:aws:mq:ap-southeast-1:123456789012:broker:MyBroker:b-1234a5b6-78cd-901e-2fgh-3i45j6k178l9",
                                "BrokerId": "b-1234a5b6-78cd-901e-2fgh-3i45j6k178l9",
                                "BrokerName": "MyBroker",
                                "BrokerState": "RUNNING",
                                "DeploymentMode": "ACTIVE_STANDBY_MULTI_AZ",
                                "EngineType": "ActiveMQ",  # mixed case on purpose: matching must be case-insensitive,
                            },
                        ]
                    }
                ]
            )
        ),
        "describe_subnets": MagicMock(
            paginate=MagicMock(
                return_value=[{"Subnets": [{"SubnetId": "subnet-az-a"}]}]
            )
        ),
    }.get(operation_name, MagicMock())


@patch("azchaosaws.mq.actions.client", autospec=True)
def test_fail_az_brokers_across_pages(client):
    mock_client = MagicMock()
    client.return_value = mock_client
    broker_ids = ["b-page-1", "b-page-2"]

    list_brokers_pages = [
        {
            "BrokerSummaries": [
                {
                    "BrokerArn": "arn:aws:mq:ap-southeast-1:123456789012:broker:B:{}".format(
                        broker_id
                    ),
                    "BrokerId": broker_id,
                    "DeploymentMode": "ACTIVE_STANDBY_MULTI_AZ",
                    "EngineType": "ACTIVEMQ",
                }
            ]
        }
        for broker_id in broker_ids
    ]
    pages = {
        "list_brokers": list_brokers_pages,
        "describe_subnets": [{"Subnets": [{"SubnetId": "subnet-az-a"}]}],
    }
    mock_client.get_paginator = lambda op: MagicMock(
        paginate=MagicMock(return_value=pages[op])
    )
    mock_client.describe_broker.return_value = {
        "Tags": {"AZ_FAILURE": "True"},
        "SubnetIds": ["subnet-az-a"],
    }

    result = fail_az(az="ap-southeast-1a", dry_run=False)

    for broker_id in broker_ids:
        mock_client.reboot_broker.assert_any_call(BrokerId=broker_id)
    assert sorted(result["Brokers"]["Success"]["BrokerIds"]) == broker_ids


@patch("azchaosaws.mq.actions.client", autospec=True)
def test_fail_az_skips_untagged_and_other_az_brokers(client):
    mock_client = MagicMock()
    client.return_value = mock_client

    summaries = [
        {
            "BrokerArn": "arn:{}".format(b),
            "BrokerId": b,
            "DeploymentMode": "ACTIVE_STANDBY_MULTI_AZ",
            "EngineType": "ACTIVEMQ",
        }
        for b in ("b-target", "b-untagged", "b-other-az")
    ]
    describe = {
        "b-target": {"Tags": {"AZ_FAILURE": "True"}, "SubnetIds": ["subnet-a"]},
        "b-untagged": {"Tags": {}, "SubnetIds": ["subnet-a"]},
        "b-other-az": {"Tags": {"AZ_FAILURE": "True"}, "SubnetIds": ["subnet-b"]},
    }
    pages = {
        "list_brokers": [{"BrokerSummaries": summaries}],
        # Only subnet-a is in the target AZ
        "describe_subnets": [{"Subnets": [{"SubnetId": "subnet-a"}]}],
    }
    mock_client.get_paginator = lambda op: MagicMock(
        paginate=MagicMock(return_value=pages[op])
    )
    mock_client.describe_broker.side_effect = lambda BrokerId: describe[BrokerId]

    result = fail_az(az="ap-southeast-1a", dry_run=False)

    mock_client.reboot_broker.assert_called_once_with(BrokerId="b-target")
    assert result["Brokers"]["Success"]["BrokerIds"] == ["b-target"]
    mock_client.list_tags.assert_not_called()
