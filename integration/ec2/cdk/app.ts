import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";

/**
 * Minimal, zero-cost environment for the ec2 fail_az/recover_az integration test:
 * a dedicated VPC with one isolated (no NAT, no IGW) subnet per AZ in two AZs,
 * tagged so the extension's default tag filter targets them.
 *
 * The stack deliberately has no assets (no lambdas, no custom resources) so it can
 * be deployed with plain CloudFormation permissions.
 */
const app = new cdk.App();

const stack = new cdk.Stack(app, "AzChaosToolkitItEc2", {
  // No cdk-bootstrap requirement: deploy with the CLI profile's own credentials.
  // Fine here because the stack is asset-free (no lambdas/custom resources).
  synthesizer: new cdk.CliCredentialsStackSynthesizer(),
  description:
    "Throwaway environment for aws-az-failure-chaostoolkit EC2 integration tests. Safe to delete.",
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    region: process.env.CDK_DEFAULT_REGION,
  },
});

const vpc = new ec2.Vpc(stack, "Vpc", {
  ipAddresses: ec2.IpAddresses.cidr("10.242.0.0/24"),
  maxAzs: 2,
  natGateways: 0,
  subnetConfiguration: [
    {
      name: "it",
      subnetType: ec2.SubnetType.PRIVATE_ISOLATED,
      cidrMask: 26,
    },
  ],
  // Keep the stack asset-free: the default-SG restriction uses a custom resource
  restrictDefaultSecurityGroup: false,
});

// Cascades to the subnets, which is what fail_az filters on
cdk.Tags.of(vpc).add("AZ_FAILURE", "True");
cdk.Tags.of(vpc).add("azchaosaws-integration-test", "true");

new cdk.CfnOutput(stack, "VpcId", { value: vpc.vpcId });
vpc.isolatedSubnets.forEach((subnet, i) => {
  new cdk.CfnOutput(stack, `Subnet${i}Id`, { value: subnet.subnetId });
  new cdk.CfnOutput(stack, `Subnet${i}Az`, {
    value: subnet.availabilityZone,
  });
});
