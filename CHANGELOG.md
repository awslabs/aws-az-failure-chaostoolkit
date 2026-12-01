# Changelog

## [Unreleased]

### Added
- Opt-in EC2 integration test (`make integration-test`): deploys a dedicated zero-cost VPC via a
  TypeScript CDK app (`integration/ec2/cdk`), runs the network `fail_az`/`recover_az` cycle against
  real AWS, and destroys the environment afterwards. Requires explicit `AWS_PROFILE` and `AWS_REGION`
  plus `AZCT_INTEGRATION=1`; the default test suite is unaffected. A second integration test drives the
  `chaos` CLI with a YAML experiment to verify the Chaos Toolkit layer end to end

## [0.2.0][] - 2026-12-01
[0.2.0]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.2.0

### Removed
- Support for Python 3.7 (end of life June 2023); `python_requires` is now `>=3.8`

### Fixed
- `mq.actions.fail_az` only considered brokers on the last page of `list_brokers` results
- `mq.actions.fail_az` compared `EngineType` against `"ActiveMQ"`, but the API returns `"ACTIVEMQ"`,
  so no broker ever matched; the comparison is now case-insensitive
- `ec2`/`eks` `fail_az` reject an unknown `failure_type` up front instead of silently doing nothing
  and leaving behind an empty state file that blocks the next run
- `eks.fail_az` no longer aborts the remaining clusters when a nodegroup has no running instances
  in the target AZ; `network_failure` deletes a blackhole ACL it created if no subnet was moved onto it;
  compensating/cleanup errors are logged without masking the original error
- `ec2.actions` (and `eks.actions` instance failure) did not paginate `describe_instances`,
  missing instances in large accounts; `instance_state` only checked the first reservation
- `rds.actions.fail_az` crashed on DB clusters without a writer (e.g. Aurora Global Database secondary clusters)
- `elb.actions` was not exposed through `discover()`
- `fail_az` for `asg`, `ec2`, `eks`, `elb` and `elbv2` now writes the state file for the changes made so far
  when it fails part way through, so `recover_az` can roll them back (previously no state file was written)
- `elbv2.actions.fail_az` skips ALBs that would be left with fewer than 2 AZs, non-ALBs and non-active LBs
  instead of aborting the whole action (a 2-AZ NLB previously aborted it)
- `asg.actions.fail_az` matched multiple tags incorrectly (unpaired key/value `describe_tags` filters);
  now uses `describe_auto_scaling_groups` with `tag:<key>` filters. If updating subnets fails after
  `AZRebalance` was suspended, the suspension is undone
- `eks.actions.fail_az` skips tagged clusters without managed nodegroups in the AZ (e.g. Fargate/Karpenter only)
  instead of aborting; it fails without changing anything if no cluster has targets
- `ec2`/`eks` `recover_az` can be safely re-run after a partial rollback: ACLs are restored using the subnets'
  current associations, subnets moved to another ACL since `fail_az` are left alone, and already-deleted
  blackhole ACLs are ignored
- `elasticache.actions.fail_az`: waiting between failovers in the same cluster was broken (it expected N recovery
  events for the Nth shard, matched events from before the failover, and measured CPU instead of wall time).
  It now waits for a recovery event after the failover, and a wait timeout no longer marks the failover as failed
- Omitting `dry_run` raised `KeyError` instead of the intended error message

### Changed
- `elasticache.actions.fail_az` now allows up to 15 shards per rolling 24 hours, matching the current
  `TestFailover` API limit (was 5)
- Logging now goes through the `chaostoolkit` logger on Chaos Toolkit >= 1.19 / chaostoolkit-lib >= 1.42,
  so extension messages appear in `chaostoolkit.log`. `logzero` is no longer a dependency
- Fewer AWS API calls: ASG uses a single tag-filtered describe instead of `describe_tags` + a full scan +
  repeated describes per ASG; ELBv2 reuses the initial scan instead of describing each LB again; RDS
  looks up cluster writer AZs from the instances already fetched; MQ uses `describe_broker` (tags and subnets) and
  one batched `describe_subnets` (`mq:ListTags` is no longer used); `ec2`/`eks` `recover_az` check instance
  states with one batched describe instead of two calls per instance
- `ec2.actions` logs a warning for instances with unsupported lifecycles (e.g. `capacity-block`) instead of
  silently skipping them
- `.ruff.toml` moved to the `[lint]` section and pins the classic rule set (`E4`, `E7`, `E9`, `F`) so newer ruff versions don't enable extra rules
- CI: removed the custom CodeQL workflow — the repository uses GitHub's default CodeQL setup,
  which rejects results from advanced-configuration workflows; Python 3.8/3.9 jobs run on
  `ubuntu-24.04` since `ubuntu-latest` no longer provides them
- CI: bumped to current action versions (`checkout@v7`, `setup-python@v7`, `codeql-action@v4`,
  `action-gh-release@v3`), tests run on Python 3.8 - 3.15, lint checks formatting (`make fmt-check`)
  instead of rewriting files, Dependabot also updates GitHub Actions
- Release: build with `python -m build` and publish to PyPI / TestPyPI via Trusted Publishing
  (`pypa/gh-action-pypi-publish`) instead of username/password
- Packaging: sdist now includes `requirements*.txt` (building/installing from the sdist failed without them);
  removed `tests_require`/`pytest_runner`; `description-file` -> `description_file`; isort uses the black profile
- `make lint`/`make fmt` use `ruff check`; `make test` runs `pytest` directly (`setup.py test` was removed from setuptools)

## [0.1.10][] - 2023-10-21
[0.1.10]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.10

### Changed
- Added support for AWS Profile
- Minor type compare changes 

## [0.1.9][] - 2023-04-03
[0.1.9]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.9

### Changed

- Swaped flake8 for ruff to remove an issue with flake8 being stuck with an
  old dependency on Python 3.7. Bonus point, ruff is much faster. #12
- Updated Python version pattern matching in `setup.py` to work with most recent
  changes in the Python packaging world

## [0.1.8][] - 2023-03-07
[0.1.8]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.8

### Changed
- Removed support for python 3.6
- Pinned chaostoolkit-lib to 1.1.2,<1.31.1 due to a breaking change in the library
  
## [0.1.7][] - 2021-10-24
[0.1.7]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.7

### Changed
- Multithreaded support for io bounded mq tasks
- Minor refactoring and removal of broker_ids parameter
  
## [0.1.6][] - 2021-10-23
[0.1.6]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.6

### Changed
- Enhancements to rds.actions.fail_az
  
## [0.1.5][] - 2021-10-23
[0.1.5]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.5

### Changed
- Multithreaded support for io bounded rds tasks
  
## [0.1.4][] - 2021-10-19
[0.1.4]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.4

### Added
- Support for Aurora cluster failover in rds.actions.fail_az
  
## [0.1.3][] - 2021-10-16
[0.1.3]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.3

### Added
- Unit tests for rds, elasticache, elb, elbv2, mq, asg, eks
- Sorting for imports
  
### Changed
- Pinned core dependencies
- Separated read and write state to helper funcs
- Standardized usage of pagination API
- Reduced ElastiCache waiter delay

## [0.1.2][] - 2021-10-10
[0.1.2]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.2

### Added
- Black and flake8
- Unit test for ec2 fail_az action
  
### Changed
- Minor enhancements to existing actions
  
## [0.1.1][] - 2021-09-24
[0.1.1]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.1

### Changed
- Repository url
- Minor updates to docs

## [0.1.0][] - 2021-09-22
[0.1.0]: https://github.com/awslabs/aws-az-failure-chaostoolkit/tree/v0.1.0

### Added
- fail_az actions for EC2, ElastiCache, RDS, CLB, ALB, Amazon MQ (ActiveMQ), RDS, EKS (Managed NodeGroups) and ASG
- recover_az actions for EC2, CLB, ALB, EKS (Managed NodeGroups) and ASG