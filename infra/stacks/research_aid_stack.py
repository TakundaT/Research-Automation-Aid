"""All AWS resources for Research Automation Aid."""

from __future__ import annotations

import hashlib
from pathlib import Path

from aws_cdk import (
    CfnOutput,
    CustomResource,
    Duration,
    RemovalPolicy,
    Stack,
)
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integrations
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cloudwatch as cw
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_event_sources as sources
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_s3_notifications as s3n
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subs
from aws_cdk import aws_sqs as sqs
from aws_cdk import aws_synthetics as synthetics
from aws_cdk import custom_resources as cr
from constructs import Construct

ROOT = Path(__file__).resolve().parents[2]
BACKEND_BUILD = ROOT / "backend" / "build"
FRONTEND_DIST = ROOT / "frontend" / "dist"
SCHEMA = ROOT / "backend" / "src" / "raa" / "schema.sql"

MAX_RECEIVES = 3  # keep in sync with MAX_RECEIVES in the ingest/extract handlers
WORKER_TIMEOUT = Duration.minutes(5)

CANARY_CODE = """
const synthetics = require('Synthetics');
const https = require('https');
exports.handler = async () => {
  const url = process.env.HEALTH_URL;
  await new Promise((resolve, reject) => {
    https.get(url, (res) => {
      res.resume();
      if (res.statusCode === 200) resolve(); else reject(new Error('status ' + res.statusCode));
    }).on('error', reject);
  });
  synthetics.getLogger && synthetics.getLogger().info('health ok');
};
"""


class ResearchAidStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        ctx = self.node.try_get_context
        llm_model_id = ctx("llmModelId") or "us.anthropic.claude-sonnet-4-20250514-v1:0"
        embed_model_id = ctx("embedModelId") or "amazon.titan-embed-text-v2:0"
        alarm_email = ctx("alarmEmail")
        min_acu = float(ctx("minAcu") if ctx("minAcu") is not None else 0)
        enable_canary = str(ctx("enableCanary") if ctx("enableCanary") is not None else "true").lower() == "true"

        # ---------------- storage ----------------
        papers_bucket = s3.Bucket(
            self,
            "PapersBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
            cors=[
                s3.CorsRule(
                    allowed_methods=[s3.HttpMethods.POST, s3.HttpMethods.GET],
                    allowed_origins=["*"],
                    allowed_headers=["*"],
                    max_age=3000,
                )
            ],
        )

        vpc = ec2.Vpc(
            self,
            "DbVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="db", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24)
            ],
        )

        # Aurora Serverless v2 is RDS; the Data API lets Lambdas query it without joining the VPC.
        cluster = rds.DatabaseCluster(
            self,
            "Database",
            engine=rds.DatabaseClusterEngine.aurora_postgres(version=rds.AuroraPostgresEngineVersion.VER_16_8),
            writer=rds.ClusterInstance.serverless_v2("writer"),
            serverless_v2_min_capacity=min_acu,  # 0 = auto-pause when idle
            serverless_v2_max_capacity=4,
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            default_database_name="raa",
            credentials=rds.Credentials.from_generated_secret("raa_admin"),
            enable_data_api=True,
            storage_encrypted=True,
            removal_policy=RemovalPolicy.SNAPSHOT,
        )

        access_secret = secretsmanager.Secret(
            self,
            "AccessCode",
            description="Shared access code required by the API (send as x-access-code header)",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                exclude_punctuation=True, password_length=24
            ),
        )

        # ---------------- queues (retries + dead-letter) ----------------
        def queue_pair(name: str) -> tuple[sqs.Queue, sqs.Queue]:
            dlq = sqs.Queue(self, f"{name}Dlq", retention_period=Duration.days(14), enforce_ssl=True)
            queue = sqs.Queue(
                self,
                f"{name}Queue",
                visibility_timeout=Duration.minutes(30),  # >= 6x function timeout
                enforce_ssl=True,
                dead_letter_queue=sqs.DeadLetterQueue(max_receive_count=MAX_RECEIVES, queue=dlq),
            )
            return queue, dlq

        ingest_queue, ingest_dlq = queue_pair("Ingest")
        extract_queue, extract_dlq = queue_pair("Extract")

        papers_bucket.add_event_notification(
            s3.EventType.OBJECT_CREATED,
            s3n.SqsDestination(ingest_queue),
            s3.NotificationKeyFilter(prefix="papers/", suffix=".pdf"),
        )

        # ---------------- functions ----------------
        code = lambda_.Code.from_asset(str(BACKEND_BUILD))
        env = {
            "PAPERS_BUCKET": papers_bucket.bucket_name,
            "DB_CLUSTER_ARN": cluster.cluster_arn,
            "DB_SECRET_ARN": cluster.secret.secret_arn,
            "DB_NAME": "raa",
            "EXTRACT_QUEUE_URL": extract_queue.queue_url,
            "ACCESS_SECRET_ARN": access_secret.secret_arn,
            "LLM_MODEL_ID": llm_model_id,
            "EMBED_MODEL_ID": embed_model_id,
            "EMBED_DIMENSIONS": "1024",
        }

        def make_fn(name: str, handler: str, timeout: Duration, memory: int) -> lambda_.Function:
            fn = lambda_.Function(
                self,
                name,
                runtime=lambda_.Runtime.PYTHON_3_12,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=code,
                timeout=timeout,
                memory_size=memory,
                environment=env,
                tracing=lambda_.Tracing.ACTIVE,
                log_group=logs.LogGroup(
                    self,
                    f"{name}Logs",
                    retention=logs.RetentionDays.ONE_MONTH,
                    removal_policy=RemovalPolicy.DESTROY,
                ),
            )
            cluster.grant_data_api_access(fn)
            return fn

        api_fn = make_fn("ApiFn", "raa.handlers.api.handler", Duration.seconds(30), 512)
        ingest_fn = make_fn("IngestFn", "raa.handlers.ingest.handler", WORKER_TIMEOUT, 1536)
        extract_fn = make_fn("ExtractFn", "raa.handlers.extract.handler", WORKER_TIMEOUT, 1024)
        migrate_fn = make_fn("MigrateFn", "raa.handlers.migrate.handler", WORKER_TIMEOUT, 256)

        papers_bucket.grant_read_write(api_fn)  # presigned POST/GET are signed with this role
        papers_bucket.grant_read(ingest_fn)
        access_secret.grant_read(api_fn)
        extract_queue.grant_send_messages(api_fn)
        extract_queue.grant_send_messages(ingest_fn)

        bedrock_policy = iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources=[
                "arn:aws:bedrock:*::foundation-model/*",
                f"arn:aws:bedrock:*:{self.account}:inference-profile/*",
            ],
        )
        ingest_fn.add_to_role_policy(bedrock_policy)
        extract_fn.add_to_role_policy(bedrock_policy)

        ingest_fn.add_event_source(
            sources.SqsEventSource(ingest_queue, batch_size=1, report_batch_item_failures=True)
        )
        extract_fn.add_event_source(
            sources.SqsEventSource(
                extract_queue, batch_size=1, report_batch_item_failures=True, max_concurrency=5
            )
        )

        # Apply schema.sql on deploy; the hash makes schema changes re-run it.
        provider = cr.Provider(self, "MigrateProvider", on_event_handler=migrate_fn)
        migration = CustomResource(
            self,
            "SchemaMigration",
            service_token=provider.service_token,
            properties={"schemaHash": hashlib.sha256(SCHEMA.read_bytes()).hexdigest()},
        )
        migration.node.add_dependency(cluster)

        # ---------------- HTTP API ----------------
        http_api = apigw.HttpApi(
            self,
            "HttpApi",
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=["*"],
                allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST],
                allow_headers=["content-type", "x-access-code"],
                max_age=Duration.hours(1),
            ),
        )
        integration = integrations.HttpLambdaIntegration("ApiIntegration", api_fn)
        for path, methods in [
            ("/health", [apigw.HttpMethod.GET]),
            ("/papers", [apigw.HttpMethod.GET, apigw.HttpMethod.POST]),
            ("/papers/{id}", [apigw.HttpMethod.GET]),
            ("/papers/{id}/reprocess", [apigw.HttpMethod.POST]),
        ]:
            http_api.add_routes(path=path, methods=methods, integration=integration)

        stage = http_api.default_stage.node.default_child
        stage.add_property_override("DefaultRouteSettings.ThrottlingBurstLimit", 20)
        stage.add_property_override("DefaultRouteSettings.ThrottlingRateLimit", 10)

        # ---------------- frontend ----------------
        site_bucket = s3.Bucket(
            self,
            "SiteBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        distribution = cloudfront.Distribution(
            self,
            "SiteDistribution",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            ),
            default_root_object="index.html",
            error_responses=[
                cloudfront.ErrorResponse(http_status=404, response_http_status=200, response_page_path="/index.html"),
                cloudfront.ErrorResponse(http_status=403, response_http_status=200, response_page_path="/index.html"),
            ],
        )
        site_sources = [s3deploy.Source.json_data("config.json", {"apiUrl": http_api.api_endpoint})]
        if FRONTEND_DIST.exists():
            site_sources.insert(0, s3deploy.Source.asset(str(FRONTEND_DIST)))
        s3deploy.BucketDeployment(
            self,
            "DeploySite",
            sources=site_sources,
            destination_bucket=site_bucket,
            distribution=distribution,
            distribution_paths=["/*"],
        )

        # ---------------- monitoring ----------------
        alarm_topic = sns.Topic(self, "AlarmTopic")
        if alarm_email:
            alarm_topic.add_subscription(subs.EmailSubscription(alarm_email))
        alarm_action = cw_actions.SnsAction(alarm_topic)
        five_min = Duration.minutes(5)

        def alarm(name: str, metric: cw.IMetric, threshold: float, periods: int = 1) -> cw.Alarm:
            a = cw.Alarm(
                self,
                name,
                metric=metric,
                threshold=threshold,
                evaluation_periods=periods,
                comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
            )
            a.add_alarm_action(alarm_action)
            return a

        for label, fn in [("Api", api_fn), ("Ingest", ingest_fn), ("Extract", extract_fn)]:
            alarm(f"{label}Errors", fn.metric_errors(period=five_min, statistic="Sum"), 3)
            alarm(f"{label}Throttles", fn.metric_throttles(period=five_min, statistic="Sum"), 1)
        for label, dlq in [("Ingest", ingest_dlq), ("Extract", extract_dlq)]:
            alarm(
                f"{label}DlqNotEmpty",
                dlq.metric_approximate_number_of_messages_visible(period=five_min, statistic="Maximum"),
                1,
            )
        api_5xx = cw.Metric(
            namespace="AWS/ApiGateway",
            metric_name="5xx",
            dimensions_map={"ApiId": http_api.api_id, "Stage": "$default"},
            period=five_min,
            statistic="Sum",
        )
        alarm("Api5xx", api_5xx, 5)
        alarm(
            "ExtractNearTimeout",
            extract_fn.metric_duration(period=five_min, statistic="p95"),
            WORKER_TIMEOUT.to_milliseconds() * 0.8,
        )

        dashboard_widgets: list[list[cw.IWidget]] = [
            [
                cw.GraphWidget(title="Lambda errors", left=[f.metric_errors() for f in (api_fn, ingest_fn, extract_fn)]),
                cw.GraphWidget(title="Lambda p95 duration", left=[f.metric_duration(statistic="p95") for f in (ingest_fn, extract_fn)]),
            ],
            [
                cw.GraphWidget(title="API 5xx", left=[api_5xx]),
                cw.GraphWidget(
                    title="Dead-letter queues",
                    left=[q.metric_approximate_number_of_messages_visible() for q in (ingest_dlq, extract_dlq)],
                ),
            ],
        ]

        if enable_canary:
            canary = synthetics.Canary(
                self,
                "HealthCanary",
                schedule=synthetics.Schedule.rate(Duration.minutes(10)),
                runtime=synthetics.Runtime.SYNTHETICS_NODEJS_PUPPETEER_9_1,
                test=synthetics.Test.custom(
                    code=synthetics.Code.from_inline(CANARY_CODE), handler="index.handler"
                ),
                environment_variables={"HEALTH_URL": f"{http_api.api_endpoint}/health"},
                success_retention_period=Duration.days(7),
                failure_retention_period=Duration.days(14),
            )
            # Uptime = canary SuccessPercent; alert if two consecutive checks fail.
            uptime = canary.metric_success_percent(period=Duration.minutes(10), statistic="Average")
            down = cw.Alarm(
                self,
                "ApiDown",
                metric=uptime,
                threshold=90,
                evaluation_periods=2,
                comparison_operator=cw.ComparisonOperator.LESS_THAN_THRESHOLD,
                treat_missing_data=cw.TreatMissingData.BREACHING,
            )
            down.add_alarm_action(alarm_action)
            dashboard_widgets.append(
                [
                    cw.SingleValueWidget(
                        title="Uptime (30 days, canary success %)",
                        metrics=[canary.metric_success_percent(period=Duration.days(30), statistic="Average")],
                        set_period_to_time_range=False,
                    )
                ]
            )

        cw.Dashboard(self, "Dashboard", dashboard_name="ResearchAutomationAid", widgets=dashboard_widgets)

        # ---------------- outputs ----------------
        CfnOutput(self, "SiteUrl", value=f"https://{distribution.distribution_domain_name}")
        CfnOutput(self, "ApiUrl", value=http_api.api_endpoint)
        CfnOutput(self, "PapersBucketName", value=papers_bucket.bucket_name)
        CfnOutput(
            self,
            "AccessCodeCommand",
            value=f"aws secretsmanager get-secret-value --secret-id {access_secret.secret_arn} --query SecretString --output text",
        )
