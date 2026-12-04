#!/usr/bin/env python3
import os

import aws_cdk as cdk

from stacks.research_aid_stack import ResearchAidStack

app = cdk.App()
ResearchAidStack(
    app,
    "ResearchAutomationAid",
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
    ),
    description="RAG tool that extracts research design from empirical economics papers with page citations",
)
app.synth()
