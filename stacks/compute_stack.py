import json
from aws_cdk import (Stack, Duration, CfnOutput,
                     aws_bedrock as bedrock, aws_ec2 as ec2, aws_iam as iam,
                     aws_lambda as lambda_, aws_opensearchserverless as opensearchserverless,
                     aws_sns as sns, aws_sns_subscriptions as subs, aws_sqs as sqs,
                     aws_stepfunctions as sfn, aws_stepfunctions_tasks as tasks)
from constructs import Construct

CHAT_MODEL_ID = "us.amazon.nova-pro-v1:0"
EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
RETRY_ERRORS = ["Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException",
                "Lambda.TooManyRequestsException", "States.Timeout", "ThrottlingException"]


class ComputeStack(Stack):
    def __init__(self, scope: Construct, id: str, kms_key, vpc, protocols_bucket,
                 audit_bucket, patients_table, collection_name: str,
                 collection_id: str,
                 collection_endpoint: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        # --- Guardrail (PII anonymization + MRN regex) ---
        guardrail = bedrock.CfnGuardrail(
            self, "OraclePhiGuardrail",
            name="oracle-phi-guardrail",
            blocked_input_messaging="Input blocked: PHI policy violation.",
            blocked_outputs_messaging="Output blocked: PHI policy violation.",
            sensitive_information_policy_config=bedrock.CfnGuardrail.SensitiveInformationPolicyConfigProperty(
                pii_entities_config=[
                    bedrock.CfnGuardrail.PiiEntityConfigProperty(type=t, action="ANONYMIZE")
                    for t in ["NAME", "ADDRESS", "PHONE", "EMAIL",
                              "US_SOCIAL_SECURITY_NUMBER"]
                ],
                regexes_config=[
                    bedrock.CfnGuardrail.RegexConfigProperty(
                        action="ANONYMIZE", name="MedicalRecordNumber",
                        description="US MRN patterns",
                        pattern=r"\bMRN[-: ]?\d{6,12}\b")
                ]))

        common_env = {
            "PROTOCOLS_BUCKET": protocols_bucket.bucket_name,
            "AUDIT_BUCKET": audit_bucket.bucket_name,
            "PATIENTS_TABLE": patients_table.table_name,
            "COLLECTION_ENDPOINT": collection_endpoint,
            "COLLECTION_NAME": collection_name,
            "GUARDRAIL_ID": guardrail.attr_guardrail_id,
            "CHAT_MODEL_ID": CHAT_MODEL_ID,
            "EMBED_MODEL_ID": EMBED_MODEL_ID,
        }

        # --- Lambdas (all in private VPC) ---
        fns = {}
        for logical, folder, timeout in [("IngestionFn", "ingestion", 60),
                                         ("RetrieverFn", "retriever", 60),
                                         ("AgentFn", "agent_logic", 120),
                                         ("ApplyDecisionFn", "clinician_callback", 60),
                                         ("SeederFn", "seeder", 600)]:
            role = iam.Role(self, f"{logical}Role",
                            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"))
            role.add_managed_policy(iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AWSLambdaVPCAccessExecutionRole"))
            fns[logical] = lambda_.Function(
                self, logical,
                runtime=lambda_.Runtime.PYTHON_3_12,
                handler="index.handler",
                code=lambda_.Code.from_asset(f"lambda_functions/{folder}"),
                timeout=Duration.seconds(timeout),
                memory_size=512,
                vpc=vpc,
                vpc_subnets=ec2.SubnetSelection(
                    subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
                environment=dict(common_env),
                role=role,
                tracing=lambda_.Tracing.ACTIVE)
            role.add_to_policy(iam.PolicyStatement(
                actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
                resources=["*"]))

        # --- Per-function least privilege ---

        # Ingestion: read patient from DDB
        fns["IngestionFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem"], resources=[patients_table.table_arn]))
        # Ingestion: read patient from DDB
        fns["IngestionFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem"], resources=[patients_table.table_arn]))
        fns["IngestionFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["kms:Decrypt"], resources=[kms_key.key_arn]))

        # Retriever: read protocols from S3, query AOSS, embed via Titan, decrypt KMS for S3 reads
        fns["RetrieverFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["s3:GetObject"], resources=[protocols_bucket.arn_for_objects("*")]))
        fns["RetrieverFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["aoss:APIAccessAll"],
            resources=[f"arn:aws:aoss:{self.region}:{self.account}:collection/{collection_id}"]))
        fns["RetrieverFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel"],
            resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{EMBED_MODEL_ID}"]))
        fns["RetrieverFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["kms:Decrypt"], resources=[kms_key.key_arn]))

        # Agent: converse + guardrail, write audit, KMS for audit writes
        fns["AgentFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:Converse", "bedrock:ApplyGuardrail"],
            resources=[
                f"arn:aws:bedrock:{self.region}::foundation-model/*",
                f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/*",
                guardrail.attr_guardrail_arn]))
        fns["AgentFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["s3:PutObject"], resources=[audit_bucket.arn_for_objects("*")]))
        fns["AgentFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["kms:GenerateDataKey", "kms:Decrypt"], resources=[kms_key.key_arn]))

        # ApplyDecision: write audit, KMS for audit writes
        fns["ApplyDecisionFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["s3:PutObject"], resources=[audit_bucket.arn_for_objects("*")]))
        fns["ApplyDecisionFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["kms:GenerateDataKey", "kms:Decrypt"], resources=[kms_key.key_arn]))

        # Seeder: read protocols from S3, embed via Titan, decrypt KMS for S3 reads, write to AOSS
        fns["SeederFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["s3:GetObject"], resources=[protocols_bucket.arn_for_objects("*")]))
        fns["SeederFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel"],
            resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{EMBED_MODEL_ID}"]))
        fns["SeederFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["kms:Decrypt"], resources=[kms_key.key_arn]))
        fns["SeederFn"].role.add_to_policy(iam.PolicyStatement(
            actions=["aoss:APIAccessAll"],
            resources=[f"arn:aws:aoss:{self.region}:{self.account}:collection/{collection_id}"]))

        # --- AOSS data-access policies ---

        # Read-only policy for RetrieverFn (Uses collection_name, NOT collection_id)
        opensearchserverless.CfnAccessPolicy(
            self, "ProtocolDataPolicy",
            name="oracle-data", type="data",
            policy=json.dumps([{
                "Rules": [
                    {"ResourceType": "collection",
                     "Resource": [f"collection/{collection_name}"],
                     "Permission": ["aoss:DescribeCollectionItems"]},
                    {"ResourceType": "index",
                     "Resource": [f"index/{collection_name}/*"],
                     "Permission": ["aoss:ReadDocument", "aoss:DescribeIndex"]},
                ],
                "Principal": [
                    fns["RetrieverFn"].role.role_arn,
                    f"arn:aws:iam::{self.account}:root",
                ],
            }]))

        # Admin policy for SeederFn (index creation + bulk writes) (Uses collection_name)
        opensearchserverless.CfnAccessPolicy(
            self, "ProtocolDataAdminPolicy",
            name="oracle-data-admin", type="data",
            policy=json.dumps([{
                "Rules": [
                    {"ResourceType": "collection",
                     "Resource": [f"collection/{collection_name}"],
                     "Permission": ["aoss:CreateCollectionItems",
                                     "aoss:UpdateCollectionItems",
                                     "aoss:DescribeCollectionItems"]},
                    {"ResourceType": "index",
                     "Resource": [f"index/{collection_name}/*"],
                     "Permission": ["aoss:CreateIndex", "aoss:UpdateIndex",
                                     "aoss:WriteDocument", "aoss:ReadDocument",
                                     "aoss:DescribeIndex"]},
                ],
                "Principal": [
                    fns["SeederFn"].role.role_arn,
                    f"arn:aws:iam::{self.account}:root",
                ],
            }]))

        # --- KMS grants for SNS / SQS / Step Functions (encrypted messaging) ---
        kms_key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowSNSEncrypt",
            principals=[iam.ServicePrincipal("sns.amazonaws.com")],
            actions=["kms:GenerateDataKey", "kms:Decrypt"],
            resources=["*"]))
        kms_key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowSQSEncrypt",
            principals=[iam.ServicePrincipal("sqs.amazonaws.com")],
            actions=["kms:GenerateDataKey", "kms:Decrypt"],
            resources=["*"]))
        kms_key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowStatesEncrypt",
            principals=[iam.ServicePrincipal("states.amazonaws.com")],
            actions=["kms:GenerateDataKey", "kms:Decrypt"],
            resources=["*"]))

        # --- SNS topic + SQS queue (both KMS-encrypted) ---
        topic = sns.Topic(self, "ClinicianTopic", master_key=kms_key)
        email = self.node.try_get_context("clinician_email")
        if email:
            topic.add_subscription(subs.EmailSubscription(email))
        queue = sqs.Queue(self, "ReviewQueue",
                          encryption=sqs.QueueEncryption.KMS,
                          encryption_master_key=kms_key,
                          visibility_timeout=Duration.seconds(300))
        topic.add_subscription(subs.SqsSubscription(queue))

        # --- State machine ---
        def _task(name, fn):
            t = tasks.LambdaInvoke(self, name, lambda_function=fn, output_path="$.Payload")
            t.add_retry(errors=RETRY_ERRORS, interval=Duration.seconds(2),
                        max_attempts=3, backoff_rate=2.0)
            return t

        load_patient = _task("LoadPatient", fns["IngestionFn"])
        retrieve = _task("RetrieveProtocol", fns["RetrieverFn"])
        evaluate = _task("EvaluateMatch", fns["AgentFn"])

        choice = sfn.Choice(self, "NeedsClinicianReview")

        wait = tasks.SnsPublish(
            self, "WaitForClinician", topic=topic,
            message=sfn.TaskInput.from_object({
                "patient_id": sfn.JsonPath.string_at("$.patient_id"),
                "trial_id": sfn.JsonPath.string_at("$.trial_id"),
                "eligible": sfn.JsonPath.object_at("$.eligible"),
                "confidence": sfn.JsonPath.number_at("$.confidence"),
                "review_reasons": sfn.JsonPath.string_at("$.review_reasons"),
                "audit_key": sfn.JsonPath.string_at("$.audit_key"),
                "token": sfn.JsonPath.task_token}),
            integration_pattern=sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
            task_timeout=sfn.Timeout.duration(Duration.hours(24)))

        approve = sfn.Pass(self, "ApprovePath")
        deny = sfn.Pass(self, "DenyPath")
        expire = sfn.Pass(self, "ExpirePath")

        wait.add_catch(deny, errors=["ReviewDenied"])
        wait.add_catch(expire, errors=["States.Timeout"])
        wait.add_catch(expire, errors=["States.ALL"])

        apply_task = _task("ApplyDecision", fns["ApplyDecisionFn"])
        done = sfn.Succeed(self, "Done")

        definition = (load_patient.next(retrieve).next(evaluate)
                      .next(choice.when(sfn.Condition.boolean_equals("$.requires_clinician_review", True), wait)
                            .otherwise(approve)))
        wait.next(approve)
        approve.next(apply_task)
        deny.next(apply_task)
        expire.next(apply_task)
        apply_task.next(done)

        sm = sfn.StateMachine(
            self, "ORACLEStateMachine",
            definition_body=sfn.DefinitionBody.from_chainable(definition),
            tracing_enabled=True,
            timeout=Duration.hours(48))

        CfnOutput(self, "StateMachineArn", value=sm.state_machine_arn)
        CfnOutput(self, "ReviewQueueUrl", value=queue.queue_url)