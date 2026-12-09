#!/usr/bin/env python3
import aws_cdk as cdk
from stacks.network_stack import NetworkStack
from stacks.data_stack import DataStack
from stacks.compute_stack import ComputeStack

app = cdk.App()
env = cdk.Environment(account=app.node.try_get_context("account") or None,
                      region="us-east-1")

net = NetworkStack(app, "ORACLE-NetworkStack", env=env)
data = DataStack(app, "ORACLE-DataStack", kms_key=net.kms_key,
                 vpc=net.vpc,
                 aoss_vpce_id=net.aoss_vpce_id, env=env)
LIVE_COLLECTION_ID = "p5sa7wfq0sl1wdswrs4g"
compute = ComputeStack(
    app, "ORACLE-ComputeStack",
    kms_key=net.kms_key, vpc=net.vpc,
    protocols_bucket=data.protocols_bucket,
    audit_bucket=data.audit_bucket,
    patients_table=data.patients_table,
    collection_name="oracle-protocols",
    collection_id=LIVE_COLLECTION_ID,
    collection_endpoint=f"https://{LIVE_COLLECTION_ID}.us-east-1.aoss.amazonaws.com",
    env=env)
app.synth()