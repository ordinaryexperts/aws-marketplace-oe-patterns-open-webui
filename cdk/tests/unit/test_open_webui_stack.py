import aws_cdk as core
import aws_cdk.assertions as assertions
from aws_cdk.assertions import Match

from open_webui.open_webui_stack import OpenWebuiStack


def synth():
    app = core.App()
    stack = OpenWebuiStack(app, "open-webui")
    return assertions.Template.from_stack(stack)


def test_existing_custom_vllm_parameter_and_condition():
    t = synth()
    t.has_parameter("CustomVllmConfigParameterArn", {"Default": ""})
    t.has_condition("CustomVllmConfigParameterArnCondition", {
        "Fn::Not": [{"Fn::Equals": [{"Ref": "CustomVllmConfigParameterArn"}, ""]}]
    })


def test_instance_role_has_conditional_vllm_policy():
    t = synth()
    t.has_resource_properties("AWS::IAM::Role", Match.object_like({
        "Policies": Match.array_with([
            {"Fn::If": ["CustomVllmConfigParameterArnCondition",
                        Match.object_like({"PolicyName": "AllowReadVllmConfigParameter"}),
                        {"Ref": "AWS::NoValue"}]}
        ])
    }))


def test_hf_token_parameter_and_condition():
    t = synth()
    t.has_parameter("HfTokenParameterArn", {"Default": "", "Type": "String"})
    t.has_condition("HfTokenParameterArnCondition", {
        "Fn::Not": [{"Fn::Equals": [{"Ref": "HfTokenParameterArn"}, ""]}]
    })


def test_instance_role_has_conditional_hf_token_policy():
    t = synth()
    t.has_resource_properties("AWS::IAM::Role", Match.object_like({
        "Policies": Match.array_with([
            {"Fn::If": ["HfTokenParameterArnCondition",
                        {"PolicyDocument": {"Statement": [{"Action": "ssm:GetParameter",
                                                           "Effect": "Allow",
                                                           "Resource": {"Ref": "HfTokenParameterArn"}}],
                                            "Version": "2012-10-17"},
                         "PolicyName": "AllowReadHfTokenParameter"},
                        {"Ref": "AWS::NoValue"}]}
        ])
    }))


def test_hf_token_arn_reaches_user_data():
    t = synth()
    lt = t.find_resources("AWS::EC2::LaunchTemplate")
    assert len(lt) == 1
    user_data = next(iter(lt.values()))["Properties"]["LaunchTemplateData"]["UserData"]
    assert user_data["Fn::Base64"]["Fn::Sub"][1]["HfTokenParameterArn"] == {"Ref": "HfTokenParameterArn"}


def test_hf_token_parameter_in_advanced_config_group_and_label():
    t = synth()
    meta = t.to_json()["Metadata"]["AWS::CloudFormation::Interface"]
    advanced = next(g for g in meta["ParameterGroups"] if g["Label"]["default"] == "Advanced Config")
    assert "HfTokenParameterArn" in advanced["Parameters"]
    assert meta["ParameterLabels"]["HfTokenParameterArn"]["default"] == "Hugging Face Token SSM Parameter ARN"


def test_hf_token_parameter_has_allowed_pattern():
    t = synth()
    t.has_parameter("HfTokenParameterArn", {
        "AllowedPattern": r"^(arn:aws[a-z0-9-]*:ssm:[a-z0-9-]+:\d{12}:parameter/[A-Za-z0-9_.\-/]+)?$",
        "ConstraintDescription": "Must be empty or an SSM parameter ARN (arn:aws:ssm:<region>:<account>:parameter/<name>), where <name> contains only letters, numbers, and the characters _ . - /."
    })


def test_instance_role_policy_order():
    role = synth().to_json()["Resources"]["AsgInstanceRole"]["Properties"]["Policies"]
    names = [p["Fn::If"][1]["PolicyName"] if "Fn::If" in p else p["PolicyName"] for p in role]
    assert names == ["AllowStreamMetricsToCloudWatch", "AllowDescribeAutoScaling",
                     "AllowStreamLogsToCloudWatch", "AllowAttachVolume", "AllowReadSecret",
                     "AllowReadOpenWebuiConfigParameter", "AllowReadVllmConfigParameter",
                     "AllowReadHfTokenParameter", "AllowReadVllmApiKeyParameter"]


def test_instance_role_arn_output():
    t = synth()
    t.has_output("InstanceRoleArn", {"Value": {"Fn::GetAtt": ["AsgInstanceRole", "Arn"]}})


def test_lambda_runtimes_are_supported():
    t = synth().to_json()
    runtimes = {r["Properties"]["Runtime"] for r in t["Resources"].values() if r["Type"] == "AWS::Lambda::Function"}
    assert runtimes and "python3.10" not in runtimes


def test_versioned_ami_parameter():
    t = synth().to_json()
    assert "AsgAmiIdv140" in t["Parameters"]
    assert "AsgAmiIdv131" not in t["Parameters"]


def test_log_group_retention():
    # cdk-common 4.9.0: system log group (cloud-init, syslog) 90 days; app log group (vllm.log) 731 days
    res = synth().to_json()["Resources"]
    assert res["AsgSystemLogGroup"]["Properties"]["RetentionInDays"] == 90
    assert res["AsgAppLogGroup"]["Properties"]["RetentionInDays"] == 731


def test_rendered_user_data_fits_ec2_limit_with_long_inputs():
    """EC2 rejects user data over 16384 bytes (raw, before base64). 1.3.0 was within
    139 bytes of it for the dev stack; render with long but realistic values and keep
    a margin, so customers with long stack names, hostnames or ARNs can deploy."""
    import re
    t = synth().to_json()
    lt = next(r for r in t["Resources"].values() if r["Type"] == "AWS::EC2::LaunchTemplate")
    body = lt["Properties"]["LaunchTemplateData"]["UserData"]["Fn::Base64"]["Fn::Sub"][0]
    arn = "arn:aws:ssm:ap-southeast-2:123456789012:parameter/" + "p" * 70
    long_values = {
        "AWS::Region": "ap-southeast-2", "AWS::StackName": "s" * 64,
        "CustomOpenWebuiConfigParameterArn": arn, "CustomVllmConfigParameterArn": arn,
        "HfTokenParameterArn": arn, "VllmApiKeyParameterArn": arn, "Hostname": "h" * 80, "HostedZoneName": "z" * 60,
        "ModelName": "m" * 80, "SecretArn": "arn:aws:secretsmanager:ap-southeast-2:123456789012:secret:" + "x" * 90,
        "AdminSecretArn": "arn:aws:secretsmanager:ap-southeast-2:123456789012:secret:" + "a" * 90,
        "AsgAppLogGroup": "g" * 100, "AsgSystemLogGroup": "g" * 100,
    }
    rendered = re.sub(r"\$\{([^}!]+)\}", lambda m: long_values.get(m.group(1), "v" * 64), body)
    size = len(rendered.encode())
    assert size <= 16384 - 1024, f"rendered user data is {size} bytes"


# --- 1.4.0: VllmApiKeyParameterArn ---

def test_vllm_api_key_parameter_and_condition():
    t = synth()
    t.has_parameter("VllmApiKeyParameterArn", {
        "Default": "",
        "AllowedPattern": r"^(arn:aws[a-z0-9-]*:ssm:[a-z0-9-]+:\d{12}:parameter/[A-Za-z0-9_.\-/]+)?$",
    })
    t.has_condition("VllmApiKeyParameterArnCondition", {
        "Fn::Not": [{"Fn::Equals": [{"Ref": "VllmApiKeyParameterArn"}, ""]}]
    })


def test_instance_role_has_conditional_vllm_api_key_policy():
    role = synth().to_json()["Resources"]["AsgInstanceRole"]["Properties"]["Policies"]
    policy = next(p for p in role if "Fn::If" in p and p["Fn::If"][0] == "VllmApiKeyParameterArnCondition")
    assert policy["Fn::If"][2] == {"Ref": "AWS::NoValue"}
    doc = policy["Fn::If"][1]
    assert doc["PolicyName"] == "AllowReadVllmApiKeyParameter"
    assert doc["PolicyDocument"]["Statement"] == [{
        "Action": "ssm:GetParameter", "Effect": "Allow", "Resource": {"Ref": "VllmApiKeyParameterArn"}
    }]


def test_vllm_api_key_arn_reaches_user_data():
    lt = synth().find_resources("AWS::EC2::LaunchTemplate")
    user_data = next(iter(lt.values()))["Properties"]["LaunchTemplateData"]["UserData"]
    assert user_data["Fn::Base64"]["Fn::Sub"][1]["VllmApiKeyParameterArn"] == {"Ref": "VllmApiKeyParameterArn"}


def test_vllm_api_key_parameter_in_advanced_config_group_and_label():
    meta = synth().to_json()["Metadata"]["AWS::CloudFormation::Interface"]
    advanced = next(g for g in meta["ParameterGroups"] if g["Label"]["default"] == "Advanced Config")
    assert advanced["Parameters"][-1] == "VllmApiKeyParameterArn"
    assert meta["ParameterLabels"]["VllmApiKeyParameterArn"]["default"] == "vLLM API Key SSM Parameter ARN"
