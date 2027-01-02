"""The admin account is created at first boot from a stack secret, never by the first visitor."""
import json
import re
import shlex
import subprocess
from pathlib import Path

import aws_cdk as core
import aws_cdk.assertions as assertions
import pytest

from open_webui.open_webui_stack import OpenWebuiStack

UD = Path(__file__).resolve().parents[2] / "open_webui" / "user_data.sh"
CANARY = "CANARY-admin-password-not-a-secret"


def _template():
    return assertions.Template.from_stack(OpenWebuiStack(core.App(), "open-webui")).to_json()


def _user_data(t):
    lt = next(r for r in t["Resources"].values() if r["Type"] == "AWS::EC2::LaunchTemplate")
    return lt["Properties"]["LaunchTemplateData"]["UserData"]["Fn::Base64"]["Fn::Sub"]


# --- stack ---

def test_admin_secret_generated_by_the_stack_unless_supplied():
    t = _template()
    secret = t["Resources"]["AdminSecret"]
    assert secret["Type"] == "AWS::SecretsManager::Secret"
    assert secret["Condition"] == "AdminSecretArnNotExistsCondition"
    assert secret["Properties"]["Name"] == {"Fn::Join": ["", [{"Ref": "AWS::StackName"}, "/admin/secret"]]}
    gen = secret["Properties"]["GenerateSecretString"]
    assert gen["GenerateStringKey"] == "password"
    assert gen["SecretStringTemplate"] == "{}"
    assert gen["PasswordLength"] == 32
    # no token in the template: changing a parameter must never regenerate the password
    assert isinstance(gen["SecretStringTemplate"], str)
    assert t["Parameters"]["AdminArn"]["Default"] == ""
    assert '"email"' in t["Parameters"]["AdminArn"]["Description"]


def test_instance_role_reads_both_secrets_and_cannot_write_them():
    t = _template()
    policies = t["Resources"]["AsgInstanceRole"]["Properties"]["Policies"]
    read = next(p for p in policies if p.get("PolicyName") == "AllowReadSecret")
    [statement] = read["PolicyDocument"]["Statement"]
    assert statement["Action"] == ["secretsmanager:DescribeSecret", "secretsmanager:GetSecretValue"]
    assert statement["Resource"] == [
        {"Fn::If": ["SecretSecretArnExistsCondition", {"Ref": "SecretArn"}, {"Ref": "SecretSecret"}]},
        {"Fn::If": ["AdminSecretArnExistsCondition", {"Ref": "AdminArn"}, {"Ref": "AdminSecret"}]},
    ]
    assert "secretsmanager:PutSecretValue" not in json.dumps(policies)
    assert "secretsmanager:UpdateSecret" not in json.dumps(policies)


def test_admin_secret_and_zone_reach_user_data():
    variables = _user_data(_template())[1]
    assert variables["AdminSecretArn"] == {
        "Fn::If": ["AdminSecretArnExistsCondition", {"Ref": "AdminArn"}, {"Ref": "AdminSecret"}]}
    assert variables["HostedZoneName"] == {"Ref": "DnsRoute53HostedZoneName"}


def test_admin_parameter_in_application_group_and_label():
    meta = _template()["Metadata"]["AWS::CloudFormation::Interface"]
    app = next(g for g in meta["ParameterGroups"] if g["Label"]["default"] == "Application Config")
    assert app["Parameters"][-1] == "AdminArn"
    assert meta["ParameterLabels"]["AdminArn"]["default"] == "Existing Admin Account Secrets Manager Secret ARN"


def test_first_use_instructions_describe_the_generated_admin():
    value = _template()["Outputs"]["FirstUseInstructions"]["Value"]["Fn::Sub"]
    text, variables = value
    assert "admin@${HostedZoneName}" in text and "${AdminSecretArn}" in text
    assert "Create admin account at first login" not in text
    assert "sign in again" in text and "5 minutes" in text  # API keys need a recent sign-in
    assert "Enable" in text or "enable" in text
    assert variables["AdminSecretArn"] == {
        "Fn::If": ["AdminSecretArnExistsCondition", {"Ref": "AdminArn"}, {"Ref": "AdminSecret"}]}


# --- user data: reading the secret ---

def _admin_block():
    s = UD.read_text()
    start = s.index("read_secret() {")
    end = s.index("# vLLM API key")
    return s[start:end]


def _run_admin_block(secret_json, tmp_path, fail=False):
    d = tmp_path / "patterns"
    d.mkdir()
    if fail:
        aws = "aws() { echo 'An error occurred (AccessDeniedException)' >&2; return 254; }"
    else:
        # describe-secret -> name; ssm get-parameter -> JSON string of the secret value
        aws = ("aws() { if [ \"$1\" = secretsmanager ]; then echo '{\"Name\": \"s/admin/secret\"}'; "
               f"else printf '%s\\n' {shlex.quote(json.dumps(json.dumps(secret_json)))}; fi; }}")
    block = (_admin_block()
             .replace("/opt/oe/patterns", str(d))
             .replace("${AWS::Region}", "us-east-1")
             .replace("${SecretArn}", "arn:secret")
             .replace("${AdminSecretArn}", "arn:admin")
             .replace("${HostedZoneName}", "example.com"))
    r = subprocess.run(["bash", "-c", aws + "\n" + block], capture_output=True, text=True)
    return d / "admin.json", r


def test_admin_json_is_root_only_with_default_email_and_never_logged(tmp_path):
    f, r = _run_admin_block({"password": CANARY}, tmp_path)
    assert json.loads(f.read_text()) == {"email": "admin@example.com", "password": CANARY}
    assert f.stat().st_mode & 0o777 == 0o600
    assert CANARY not in r.stdout + r.stderr


def test_admin_json_keeps_email_from_a_supplied_secret(tmp_path):
    f, _ = _run_admin_block({"email": "ops@corp.example", "password": CANARY, "username": "x"}, tmp_path)
    assert json.loads(f.read_text()) == {"email": "ops@corp.example", "password": CANARY}


@pytest.mark.parametrize("secret,fail", [({"username": "admin"}, False), (None, True)])
def test_admin_json_has_no_password_when_secret_missing_or_unreadable(tmp_path, secret, fail):
    f, _ = _run_admin_block(secret or {}, tmp_path, fail=fail)
    content = f.read_text()
    assert content == "" or json.loads(content)["password"] == ""


# --- start-open-webui.sh: admin env, fail closed ---

def _start_script_admin_lines():
    s = UD.read_text()
    start = s.index("export WEBUI_ADMIN_EMAIL=")
    end = s.index("export ENABLE_SIGNUP=false")
    # the start script is an unquoted heredoc: \$ becomes $ when user data writes it
    return s[start:end].replace("\\$", "$")


def _run_start_admin(admin_json_text, tmp_path):
    f = tmp_path / "admin.json"
    f.write_text(admin_json_text)
    script = (_start_script_admin_lines().replace("/opt/oe/patterns/admin.json", str(f))
              + '\necho "STARTED email=$WEBUI_ADMIN_EMAIL pw_len=${#WEBUI_ADMIN_PASSWORD}"')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def test_start_script_exports_admin_env_from_file(tmp_path):
    r = _run_start_admin(json.dumps({"email": "admin@example.com", "password": CANARY}), tmp_path)
    assert r.returncode == 0
    assert f"STARTED email=admin@example.com pw_len={len(CANARY)}" in r.stdout
    assert CANARY not in r.stdout + r.stderr


@pytest.mark.parametrize("content", ["", json.dumps({"email": "admin@example.com", "password": ""})])
def test_start_script_refuses_to_start_without_admin_password(tmp_path, content):
    r = _run_start_admin(content, tmp_path)
    assert r.returncode == 1
    assert "STARTED" not in r.stdout
    assert "not starting Open WebUI" in r.stdout


def test_start_script_reads_admin_password_at_start_only():
    s = UD.read_text()
    # read from the root-only file when the service starts, never written into the script
    assert "export WEBUI_ADMIN_PASSWORD=\\$(jq -r .password /opt/oe/patterns/admin.json)" in s
    assert not re.search(r"^[^#\n]*\$WEBUI_ADMIN_PASSWORD", s.replace("\\$WEBUI_ADMIN_PASSWORD", ""), re.M)
    assert "export ENABLE_SIGNUP=false" in s and "ENABLE_SIGNUP=true" not in s
    # before the custom config is applied, so a customer value still wins
    assert s.index("export WEBUI_ADMIN_PASSWORD") < s.index("CustomOpenWebuiConfigParameterArn}\" != \"\" ]]; then\n  echo \"Fetching custom Open WebUI")


# --- boot: never signal success while nobody has an account ---

def _boot_check_block():
    s = UD.read_text()
    return s[s.index("wait_for() {"):s.index('echo "Signaling CloudFormation')]


@pytest.mark.parametrize("config,expected", [
    ('{"name": "Open WebUI", "onboarding": true}', 1),
    ('{"name": "Open WebUI"}', 0),
    ('', 1),
])
def test_boot_check_requires_an_existing_user(config, expected):
    stubs = ("wget() { return 0; }\nsleep() { :; }\nsystemctl() { echo \"systemctl $*\"; }\n"
             f"curl() {{ printf '%s' '{config}'; }}\nsuccess=0\n")
    block = _boot_check_block().replace("${Hostname}", "h.example.com")
    r = subprocess.run(["bash", "-c", stubs + block + '\necho "success=$success"'],
                       capture_output=True, text=True)
    assert f"success={expected}" in r.stdout
    assert ("systemctl stop open-webui.service" in r.stdout) == (expected == 1)
