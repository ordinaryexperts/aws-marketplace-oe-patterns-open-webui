import os
import subprocess
from aws_cdk import (
    Aws,
    aws_iam,
    CfnCondition,
    CfnOutput,
    CfnParameter,
    CfnRule,
    Fn,
    Stack,
    Token
)
from constructs import Construct

from oe_patterns_cdk_common.alb import Alb
from oe_patterns_cdk_common.asg import Asg
from oe_patterns_cdk_common.dns import Dns
from oe_patterns_cdk_common.secret import Secret
from oe_patterns_cdk_common.vpc import Vpc

if 'TEMPLATE_VERSION' in os.environ:
    template_version = os.environ['TEMPLATE_VERSION']
else:
    try:
        template_version = subprocess.check_output(["git", "describe", "--always"]).strip().decode('ascii')
    except:
        template_version = "CICD"

AMI_ID="ami-0b8fc7961ed739adf" # ordinary-experts-patterns-open-webui-1.5.0-dev-20270101-1012 (dev AMI)
NEXT_RELEASE_PREFIX="v150"

class OpenWebuiStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.custom_open_webui_config_parameter_arn_param = CfnParameter(
            self,
            "CustomOpenWebuiConfigParameterArn",
            default="",
            description="Optional: ARN of SSM Parameter Store Secure String containing custom config for Open WebUI."
        )

        self.custom_vllm_config_parameter_arn_param = CfnParameter(
            self,
            "CustomVllmConfigParameterArn",
            default="",
            description="Optional: ARN of SSM Parameter Store Secure String containing custom config for VLLM."
        )

        self.hf_token_parameter_arn_param = CfnParameter(
            self,
            "HfTokenParameterArn",
            default="",
            description="Optional: ARN of SSM Parameter Store Secure String containing a Hugging Face access token. Required for private or gated models (e.g. meta-llama/*, google/gemma-*). The token is only exposed to the vLLM process.",
            allowed_pattern=r"^(arn:aws[a-z0-9-]*:ssm:[a-z0-9-]+:\d{12}:parameter/[A-Za-z0-9_.\-/]+)?$",
            constraint_description="Must be empty or an SSM parameter ARN (arn:aws:ssm:<region>:<account>:parameter/<name>), where <name> contains only letters, numbers, and the characters _ . - /."
        )

        self.vllm_api_key_parameter_arn_param = CfnParameter(
            self,
            "VllmApiKeyParameterArn",
            default="",
            description="Optional: ARN of SSM Parameter Store Secure String containing an API key for vLLM. When set, vLLM requires the key and Open WebUI is configured to send it. The key is read at each service start and is never on a command line or in logs.",
            allowed_pattern=r"^(arn:aws[a-z0-9-]*:ssm:[a-z0-9-]+:\d{12}:parameter/[A-Za-z0-9_.\-/]+)?$",
            constraint_description="Must be empty or an SSM parameter ARN (arn:aws:ssm:<region>:<account>:parameter/<name>), where <name> contains only letters, numbers, and the characters _ . - /."
        )

        self.model_param = CfnParameter(
            self,
            "Model",
            default="Qwen/Qwen3-8B",
            allowed_values=[
                "microsoft/phi-4",
                "microsoft/Phi-4-mini-reasoning",
                "nvidia/OpenReasoning-Nemotron-32B",
                "openai/gpt-oss-20b",
                "Qwen/Qwen3-8B",
                "Qwen/Qwen3-Coder-30B-A3B-Instruct",
                "zai-org/GLM-4-9B-0414"
            ],
            description="The LLM to load. These models have been tested with this configuration. To try a different model, see the ModelOverride parameter"
        )

        self.model_override_param = CfnParameter(
            self,
            "ModelOverride",
            default="",
            description="Enter a model name here, in Hugging Face format, i.e. <orgname>/<modelname>, to override the default list. See /var/log/vllm.log (on the instance or in CloudWatch Logs) for troubleshooting new models."
        )

        self.model_override_exists_condition = CfnCondition(
            self,
            "ModelOverrideExists",
            expression=Fn.condition_not(Fn.condition_equals(self.model_override_param.value, ""))
        )

        self.custom_open_webui_config_parameter_arn_condition = CfnCondition(
            self,
            "CustomOpenWebuiConfigParameterArnCondition",
            expression=Fn.condition_not(Fn.condition_equals(self.custom_open_webui_config_parameter_arn_param.value, ""))
        )

        self.custom_vllm_config_parameter_arn_condition = CfnCondition(
            self,
            "CustomVllmConfigParameterArnCondition",
            expression=Fn.condition_not(Fn.condition_equals(self.custom_vllm_config_parameter_arn_param.value, ""))
        )

        self.hf_token_parameter_arn_condition = CfnCondition(
            self,
            "HfTokenParameterArnCondition",
            expression=Fn.condition_not(Fn.condition_equals(self.hf_token_parameter_arn_param.value, ""))
        )

        self.vllm_api_key_parameter_arn_condition = CfnCondition(
            self,
            "VllmApiKeyParameterArnCondition",
            expression=Fn.condition_not(Fn.condition_equals(self.vllm_api_key_parameter_arn_param.value, ""))
        )

        # vpc
        vpc = Vpc(
            self,
            "Vpc"
        )

        dns = Dns(self, "Dns")

        # Secret for WEBUI_SECRET_KEY (no username/password)
        secret = Secret(
            self,
            "Secret",
            generate_string_key="WEBUI_SECRET_KEY",
            secret_string_template="{}",
            password_length=64
        )

        # Admin account password. Open WebUI creates the admin from it at first start
        # (WEBUI_ADMIN_EMAIL / WEBUI_ADMIN_PASSWORD), and only while it has no users.
        admin_secret = Secret(
            self,
            "Admin",
            generate_string_key="password",
            secret_string_template="{}",
            password_length=32
        )
        admin_secret.secret_arn_param.description = (
            "Optional: ARN of an existing Secrets Manager secret for the Open WebUI admin account: JSON with a "
            "\"password\" key and an optional \"email\" key (default admin@<DnsRoute53HostedZoneName>). If not "
            "specified, a secret with a generated password is created. Used only while Open WebUI has no users."
        )

        asg_read_secret_policy = aws_iam.CfnRole.PolicyProperty(
            policy_document=aws_iam.PolicyDocument(
                statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "secretsmanager:DescribeSecret",
                            "secretsmanager:GetSecretValue"
                        ],
                        resources=[secret.secret_arn(), admin_secret.secret_arn()]
                    )
                ]
            ),
            policy_name="AllowReadSecret"
        )

        # Only apply the Open WebUI config policy if the parameter ARN is provided
        asg_read_open_webui_config_policy = Fn.condition_if(
            self.custom_open_webui_config_parameter_arn_condition.logical_id,
            {
                "PolicyDocument": aws_iam.PolicyDocument(statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=["ssm:GetParameter"],
                        resources=[self.custom_open_webui_config_parameter_arn_param.value_as_string])]),
                "PolicyName": "AllowReadOpenWebuiConfigParameter",
            },
            Aws.NO_VALUE,
        )

        # Only apply the vLLM config policy if the parameter ARN is provided
        asg_read_vllm_config_policy = Fn.condition_if(
            self.custom_vllm_config_parameter_arn_condition.logical_id,
            {
                "PolicyDocument": aws_iam.PolicyDocument(statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=["ssm:GetParameter"],
                        resources=[self.custom_vllm_config_parameter_arn_param.value_as_string])]),
                "PolicyName": "AllowReadVllmConfigParameter",
            },
            Aws.NO_VALUE,
        )

        # Only apply the Hugging Face token policy if the parameter ARN is provided
        asg_read_hf_token_policy = Fn.condition_if(
            self.hf_token_parameter_arn_condition.logical_id,
            {
                "PolicyDocument": aws_iam.PolicyDocument(statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=["ssm:GetParameter"],
                        resources=[self.hf_token_parameter_arn_param.value_as_string])]),
                "PolicyName": "AllowReadHfTokenParameter",
            },
            Aws.NO_VALUE,
        )

        # Only apply the vLLM API key policy if the parameter ARN is provided
        asg_read_vllm_api_key_policy = Fn.condition_if(
            self.vllm_api_key_parameter_arn_condition.logical_id,
            {
                "PolicyDocument": aws_iam.PolicyDocument(statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=["ssm:GetParameter"],
                        resources=[self.vllm_api_key_parameter_arn_param.value_as_string])]),
                "PolicyName": "AllowReadVllmApiKeyParameter",
            },
            Aws.NO_VALUE,
        )

        with open("open_webui/user_data.sh") as f:
            user_data = f.read()
        asg = Asg(
            self,
            "Asg",
            additional_iam_role_policies=[
                asg_read_secret_policy,
                asg_read_open_webui_config_policy,
                asg_read_vllm_config_policy,
                asg_read_hf_token_policy,
                asg_read_vllm_api_key_policy
            ],
            allowed_instance_types = [
                "g6.xlarge",
                "g6.2xlarge",
                "g6.4xlarge",
                "g6.8xlarge",
                "g6.16xlarge",
                "g6.24xlarge",
                "g6.48xlarge",
                "g6e.xlarge",
                "g6e.2xlarge",
                "g6e.4xlarge",
                "g6e.8xlarge",
                "g6e.16xlarge",
                "g6e.24xlarge",
                "g6e.48xlarge"
            ],
            ami_id=AMI_ID,
            ami_id_param_name_suffix=NEXT_RELEASE_PREFIX,
            create_and_update_timeout_minutes = 60,  # 1 hour - vLLM model download and load typically takes 10-15 minutes on NVMe
            default_instance_type = "g6.xlarge",
            singleton = True,
            use_data_volume = True,
            user_data_contents = user_data,
            user_data_variables={
                "AdminSecretArn": admin_secret.secret_arn(),
                "CustomOpenWebuiConfigParameterArn": self.custom_open_webui_config_parameter_arn_param.value_as_string,
                "CustomVllmConfigParameterArn": self.custom_vllm_config_parameter_arn_param.value_as_string,
                "HfTokenParameterArn": self.hf_token_parameter_arn_param.value_as_string,
                "HostedZoneName": dns.route_53_hosted_zone_name_param.value_as_string,
                "Hostname": dns.hostname(),
                "ModelName": Token.as_string(
                    Fn.condition_if(
                        self.model_override_exists_condition.logical_id,
                        self.model_override_param.value_as_string,
                        self.model_param.value_as_string
                    )
                ),
                "SecretArn": secret.secret_arn(),
                "VllmApiKeyParameterArn": self.vllm_api_key_parameter_arn_param.value_as_string
            },
            vpc = vpc
        )

        alb = Alb(
            self,
            "Alb",
            asg=asg,
            health_check_path = "/elb-check",
            vpc=vpc
        )
        asg.asg.target_group_arns = [ alb.target_group.ref ]

        dns.add_alb(alb)

        # CloudFormation Rules for fail-fast validation of model/instance compatibility
        # Rule 1: Prevent 14B+ models on instances with < 48GB VRAM (only g6.xlarge with 24GB)
        # Models with >8B parameters require >24GB VRAM and cannot fit on g6.xlarge.
        # Models that fit on g6.xlarge (24GB): Qwen/Qwen3-8B, microsoft/Phi-4-mini-reasoning.
        CfnRule(
            self,
            "ModelRequiresLargerInstance",
            assertions=[
                {
                    "assert": Fn.condition_or(
                        # Allow if NOT using a model that requires >24GB VRAM...
                        Fn.condition_not(
                            Fn.condition_or(
                                Fn.condition_equals(self.model_param.value_as_string, "microsoft/phi-4"),
                                Fn.condition_equals(self.model_param.value_as_string, "nvidia/OpenReasoning-Nemotron-32B"),
                                Fn.condition_equals(self.model_param.value_as_string, "openai/gpt-oss-20b"),
                                Fn.condition_equals(self.model_param.value_as_string, "Qwen/Qwen3-Coder-30B-A3B-Instruct"),
                                Fn.condition_equals(self.model_param.value_as_string, "zai-org/GLM-4-9B-0414")
                            )
                        ),
                        # OR allow if instance is NOT g6.xlarge (g6.xlarge has only 24GB VRAM)
                        Fn.condition_not(
                            Fn.condition_equals(asg.instance_type_param.value_as_string, "g6.xlarge")
                        )
                    ),
                    "assertDescription": "The selected Model requires more than 24GB of GPU VRAM and cannot run on g6.xlarge. Please select a larger instance type: g6.2xlarge, g6.4xlarge, g6.8xlarge, g6.16xlarge, g6e.xlarge, g6e.2xlarge, g6e.4xlarge, g6e.8xlarge, or g6e.16xlarge."
                }
            ]
        )

        CfnOutput(
            self,
            "FirstUseInstructions",
            description="Instructions for getting started",
            value=Fn.sub(
                "Access Open WebUI at https://${Hostname}. "
                "Sign in as admin@${HostedZoneName} (or the email key of the AdminArn secret) with the password from Secrets Manager secret ${AdminSecretArn}. "
                "Sign-up is off: add users in Admin Panel > Users, or enable sign-up in Admin Panel > Settings > General (new users are pending until approved). "
                "API keys: enable them in Admin Panel > Settings > General, sign in again (a key needs a sign-in in the last 5 minutes), then create one in Settings > Account. "
                "A stack created before 1.5.0 keeps its existing admin and does not use this secret. "
                "Troubleshooting: CloudWatch Logs, or /var/log/vllm.log on the instance.",
                {
                    "AdminSecretArn": admin_secret.secret_arn(),
                    "HostedZoneName": dns.route_53_hosted_zone_name_param.value_as_string,
                    "Hostname": dns.hostname(),
                    "InstanceType": asg.instance_type_param.value_as_string,
                    "ModelName": Token.as_string(
                        Fn.condition_if(
                            self.model_override_exists_condition.logical_id,
                            self.model_override_param.value_as_string,
                            self.model_param.value_as_string
                        )
                    )
                }
            )
        )

        CfnOutput(
            self,
            "InstanceRoleArn",
            description="IAM role ARN of the EC2 instance. Use as the trusted principal when granting this deployment read access to another AWS account.",
            value=asg.iam_instance_role.attr_arn
        )

        parameter_groups = [
            {
                "Label": {
                    "default": "Application Config"
                },
                "Parameters": [
                    self.model_param.logical_id,
                    self.model_override_param.logical_id,
                    secret.secret_arn_param.logical_id,
                    admin_secret.secret_arn_param.logical_id
                ]
            },
            {
                "Label": {
                    "default": "Advanced Config"
                },
                "Parameters": [
                    self.custom_open_webui_config_parameter_arn_param.logical_id,
                    self.custom_vllm_config_parameter_arn_param.logical_id,
                    self.hf_token_parameter_arn_param.logical_id,
                    self.vllm_api_key_parameter_arn_param.logical_id
                ]
            }
        ]
        parameter_groups += alb.metadata_parameter_group()
        parameter_groups += asg.metadata_parameter_group()
        parameter_groups += dns.metadata_parameter_group()
        parameter_groups += vpc.metadata_parameter_group()

        # AWS::CloudFormation::Interface
        self.template_options.metadata = {
            "OE::Patterns::TemplateVersion": template_version,
            "AWS::CloudFormation::Interface": {
                "ParameterGroups": parameter_groups,
                "ParameterLabels": {
                    self.model_param.logical_id: {
                        "default": "Model"
                    },
                    self.model_override_param.logical_id: {
                        "default": "Model Override"
                    },
                    secret.secret_arn_param.logical_id: {
                        "default": "Existing Secrets Manager Secret ARN"
                    },
                    admin_secret.secret_arn_param.logical_id: {
                        "default": "Existing Admin Account Secrets Manager Secret ARN"
                    },
                    self.custom_open_webui_config_parameter_arn_param.logical_id: {
                        "default": "Custom Open WebUI Config SSM Parameter ARN"
                    },
                    self.custom_vllm_config_parameter_arn_param.logical_id: {
                        "default": "Custom vLLM Config SSM Parameter ARN"
                    },
                    self.hf_token_parameter_arn_param.logical_id: {
                        "default": "Hugging Face Token SSM Parameter ARN"
                    },
                    self.vllm_api_key_parameter_arn_param.logical_id: {
                        "default": "vLLM API Key SSM Parameter ARN"
                    },
                    **alb.metadata_parameter_labels(),
                    **asg.metadata_parameter_labels(),
                    **dns.metadata_parameter_labels(),
                    **vpc.metadata_parameter_labels()
                }
            }
        }
