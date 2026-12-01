import boto3
from botocore.waiter import WaiterModel, create_waiter_with_client


def cluster_available_waiter(
    client: boto3.client,
    cache_node_id: str = "0001",
    delay: int = 20,
    max_attempts: int = 50,
):
    """Waits until describe_events reports that the cache node finished recovering.

    Call wait() with StartTime set to just before the failover, so that recovery events
    from earlier failovers are not counted.
    """

    waiter_name = "ClusterAvailable"
    waiter_config = {
        "version": 2,
        "waiters": {
            "ClusterAvailable": {
                "operation": "DescribeEvents",
                "delay": delay,
                "maxAttempts": max_attempts,
                "acceptors": [
                    {
                        "matcher": "path",
                        "expected": True,
                        "argument": "length(Events[?contains(Message, 'Finished recovery for cache nodes {}')]) > `0`".format(
                            cache_node_id
                        ),
                        "state": "success",
                    }
                ],
            }
        },
    }
    waiter_model = WaiterModel(waiter_config)
    return create_waiter_with_client(waiter_name, waiter_model, client)
