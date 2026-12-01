from azchaosaws import discover
from azchaosaws.log import logger


def test_discover_includes_all_service_modules():
    modules = {a["mod"] for a in discover()["activities"]}

    assert modules == {
        "azchaosaws.asg.actions",
        "azchaosaws.ec2.actions",
        "azchaosaws.eks.actions",
        "azchaosaws.elasticache.actions",
        "azchaosaws.elb.actions",
        "azchaosaws.elbv2.actions",
        "azchaosaws.mq.actions",
        "azchaosaws.rds.actions",
    }


def test_logger_uses_chaostoolkit_logger():
    # chaostoolkit-lib >= 1.42 / chaostoolkit >= 1.19 log via "chaostoolkit"
    assert logger.name == "chaostoolkit"
