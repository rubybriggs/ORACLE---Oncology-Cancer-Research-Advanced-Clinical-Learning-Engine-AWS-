import json
from aws_cdk import (Stack, CfnOutput, RemovalPolicy,
                     aws_s3 as s3, aws_dynamodb as dynamodb,
                     aws_iam as iam, aws_opensearchserverless as opensearchserverless)
from constructs import Construct


class DataStack(Stack):
    def __init__(self, scope: Construct, id: str, kms_key, vpc, aoss_vpce_id: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        self.protocols_bucket = s3.Bucket(self, "ProtocolsBucket",
                                          encryption=s3.BucketEncryption.KMS,
                                          encryption_key=kms_key,
                                          block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                          enforce_ssl=True,
                                          removal_policy=RemovalPolicy.DESTROY,
                                          auto_delete_objects=True)

        # Immutable audit: versioning + Object Lock (GOVERNANCE, 1 day) so teardown stays possible
        self.audit_bucket = s3.Bucket(self, "AuditBucket",
                                      encryption=s3.BucketEncryption.KMS,
                                      encryption_key=kms_key,
                                      block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                      enforce_ssl=True,
                                      versioned=True,
                                      object_lock_enabled=True,
                                      removal_policy=RemovalPolicy.DESTROY,
                                      auto_delete_objects=True)
        cfn_bucket = self.audit_bucket.node.default_child
        cfn_bucket.object_lock_configuration = s3.CfnBucket.ObjectLockConfigurationProperty(
            object_lock_enabled="Enabled",
            rule=s3.CfnBucket.ObjectLockRuleProperty(
                default_retention=s3.CfnBucket.DefaultRetentionProperty(mode="GOVERNANCE", days=1)))
        auto_del_role = getattr(self.audit_bucket, "auto_delete_objects_role", None)
        if auto_del_role:
            auto_del_role.add_to_policy(iam.PolicyStatement(
                actions=["s3:BypassGovernanceRetention"],
                resources=[self.audit_bucket.arn_for_objects("*")]))

        self.patients_table = dynamodb.Table(self, "PatientsTable",
                                             partition_key=dynamodb.Attribute(name="patient_id",
                                                                              type=dynamodb.AttributeType.STRING),
                                             encryption=dynamodb.TableEncryption.CUSTOMER_MANAGED,
                                             encryption_key=kms_key,
                                             billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
                                             removal_policy=RemovalPolicy.DESTROY)

        # Protocol index holds NO PHI (protocols only); PHI stays in KMS-encrypted S3/DynamoDB
        net_policy = opensearchserverless.CfnSecurityPolicy(
            self, "ProtocolNetPolicy", name="oracle-net", type="network",
            policy=json.dumps([{
                "Rules": [
                    {"ResourceType": "collection",
                     "Resource": ["collection/oracle-protocols"]},
                ],
                "AllowFromPublic": True,
            }]))
        
        enc_policy = opensearchserverless.CfnSecurityPolicy(
            self, "ProtocolEncPolicy", name="oracle-enc", type="encryption",
            policy=json.dumps({
                "Rules": [
                    {"ResourceType": "collection",
                     "Resource": ["collection/oracle-protocols"]},
                ],
                "AWSOwnedKey": True,
            }))
        self.collection = opensearchserverless.CfnCollection(self, "ProtocolCollection",
                                                             name="oracle-protocols",
                                                             type="VECTORSEARCH",
                                                             description="ORACLE protocol chunks (non-PHI)")
        self.collection.node.add_dependency(net_policy)
        self.collection.node.add_dependency(enc_policy)

        CfnOutput(self, "ProtocolsBucketName", value=self.protocols_bucket.bucket_name)
        CfnOutput(self, "AuditBucketName", value=self.audit_bucket.bucket_name)
        CfnOutput(self, "PatientsTableName", value=self.patients_table.table_name)
        CfnOutput(self, "CollectionName", value=self.collection.name)
        CfnOutput(self, "CollectionEndpoint", value=self.collection.attr_collection_endpoint)
                # Keep cross-stack reference alive so CFN doesn't try to delete the VPCE export
        CfnOutput(self, "AossVpceIdEcho", value=aoss_vpce_id)