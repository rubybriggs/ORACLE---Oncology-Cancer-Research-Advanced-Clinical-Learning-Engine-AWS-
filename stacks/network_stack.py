from aws_cdk import (Stack, CfnOutput, RemovalPolicy,
                     aws_ec2 as ec2, aws_kms as kms, aws_iam as iam,
                     aws_s3 as s3, aws_cloudtrail as cloudtrail,
                     aws_config as config, aws_macie as macie)
from constructs import Construct


class NetworkStack(Stack):
    def __init__(self, scope: Construct, id: str, **kwargs):
        super().__init__(scope, id, **kwargs)
        acct = self.account

        # ---- KMS CMK with CloudTrail grants FIRST ----
        self.kms_key = kms.Key(self, "ORACLEKmsKey", alias="alias/oracle-key",
                               enable_key_rotation=True,
                               removal_policy=RemovalPolicy.DESTROY)
        self.kms_key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowCloudTrailEncrypt",
            principals=[iam.ServicePrincipal("cloudtrail.amazonaws.com")],
            actions=["kms:GenerateDataKey*"],
            resources=["*"]))
        self.kms_key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowCloudTrailDecrypt",
            principals=[iam.ServicePrincipal("cloudtrail.amazonaws.com")],
            actions=["kms:Decrypt"],
            resources=["*"],
            conditions={"Null": {"kms:EncryptionContext:aws:cloudtrail:arn": "false"}}))

        # ---- Network ----
        self.vpc = ec2.Vpc(self, "ORACLEVpc", max_azs=2, nat_gateways=1,
                           subnet_configuration=[
                               ec2.SubnetConfiguration(name="Public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                               ec2.SubnetConfiguration(name="Private", subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS, cidr_mask=24),
                           ])
        ep_sg = ec2.SecurityGroup(self, "EndpointSG", vpc=self.vpc,
                                  allow_all_outbound=True,
                                  description="TLS from VPC to PrivateLink endpoints")
        ep_sg.add_ingress_rule(ec2.Peer.ipv4(self.vpc.vpc_cidr_block), ec2.Port.tcp(443),
                               "TLS from VPC to PrivateLink endpoints")

        self.vpc.add_gateway_endpoint("S3Endpoint", service=ec2.GatewayVpcEndpointAwsService.S3)
        self.vpc.add_gateway_endpoint("DdbEndpoint", service=ec2.GatewayVpcEndpointAwsService.DYNAMODB)
        for name, svc in [
            ("Bedrock", ec2.InterfaceVpcEndpointAwsService.BEDROCK),
            ("BedrockRuntime", ec2.InterfaceVpcEndpointAwsService.BEDROCK_RUNTIME),
            ("Lambda", ec2.InterfaceVpcEndpointAwsService.LAMBDA_),
            ("States", ec2.InterfaceVpcEndpointAwsService.STEP_FUNCTIONS),
            ("Logs", ec2.InterfaceVpcEndpointAwsService.CLOUDWATCH_LOGS),
            ("Ecr", ec2.InterfaceVpcEndpointAwsService.ECR),
            ("EcrDocker", ec2.InterfaceVpcEndpointAwsService.ECR_DOCKER),
        ]:
            self.vpc.add_interface_endpoint(name, service=svc, security_groups=[ep_sg])

        aoss_ep = self.vpc.add_interface_endpoint(
            "AossEndpoint",
            service=ec2.InterfaceVpcEndpointService(name=f"com.amazonaws.{self.region}.aoss", port=443),
            security_groups=[ep_sg],
            private_dns_enabled=True)
        self.aoss_vpce_id = aoss_ep.vpc_endpoint_id

        # ---- Compliance bucket + its policy BEFORE the Trail ----
        self.compliance_bucket = s3.Bucket(self, "ComplianceLogsBucket",
                                           encryption=s3.BucketEncryption.S3_MANAGED,
                                           block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                           enforce_ssl=True,
                                           removal_policy=RemovalPolicy.DESTROY,
                                           auto_delete_objects=True)
        self.compliance_bucket.add_to_resource_policy(iam.PolicyStatement(
            sid="AWSCloudTrailBucketPolicyCheck",
            principals=[iam.ServicePrincipal("cloudtrail.amazonaws.com")],
            actions=["s3:GetBucketAcl"],
            resources=[self.compliance_bucket.bucket_arn]))
        self.compliance_bucket.add_to_resource_policy(iam.PolicyStatement(
            sid="AWSCloudTrailBucketPolicyWrite",
            principals=[iam.ServicePrincipal("cloudtrail.amazonaws.com")],
            actions=["s3:PutObject"],
            resources=[self.compliance_bucket.arn_for_objects(f"AWSLogs/{acct}/*")],
            conditions={"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control"}}))

        trail = cloudtrail.Trail(self, "ORACLETrail", bucket=self.compliance_bucket,
                                 encryption_key=self.kms_key,
                                 include_global_service_events=True,
                                 is_multi_region_trail=False)
        if self.compliance_bucket.policy:
            trail.node.add_dependency(self.compliance_bucket.policy)

        # ---- Config & Macie (flag-guarded) ----
        if self.node.try_get_context("enable_config") != "false":
            cfg_role = iam.Role(self, "ConfigRole",
                                assumed_by=iam.ServicePrincipal("config.amazonaws.com"),
                                managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                                    "service-role/AWS_ConfigRole")])
            self.compliance_bucket.add_to_resource_policy(iam.PolicyStatement(
                principals=[iam.ServicePrincipal("config.amazonaws.com")],
                actions=["s3:GetBucketAcl"], resources=[self.compliance_bucket.bucket_arn]))
            self.compliance_bucket.add_to_resource_policy(iam.PolicyStatement(
                principals=[iam.ServicePrincipal("config.amazonaws.com")],
                actions=["s3:PutObject"],
                resources=[self.compliance_bucket.arn_for_objects(f"AWSLogs/{acct}/Config/*")],
                conditions={"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control"}}))
            config.CfnConfigurationRecorder(self, "ConfigRecorder", role_arn=cfg_role.role_arn,
                                            recording_group=config.CfnConfigurationRecorder.RecordingGroupProperty(
                                                all_supported=True, include_global_resource_types=True))
            config.CfnDeliveryChannel(self, "ConfigChannel", name="default",
                                      s3_bucket_name=self.compliance_bucket.bucket_name)

        if self.node.try_get_context("enable_macie") != "false":
            macie.CfnSession(self, "MacieSession", status="ENABLED")

        CfnOutput(self, "VpcId", value=self.vpc.vpc_id)
        CfnOutput(self, "KmsKeyArn", value=self.kms_key.key_arn)
        CfnOutput(self, "AossVpceId", value=self.aoss_vpce_id)