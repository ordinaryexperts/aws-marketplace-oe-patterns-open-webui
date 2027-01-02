"""
The admin account is created at first boot from the stack's admin secret, and sign-up is off
afterwards, so the first visitor can't claim the site. For a stack created from 1.5.0 or later:
a stack updated from an older release keeps the admin it had, and the secret-based login
below does not apply to it.

The admin password never leaves the instance: the checks that need it run there over SSM,
read the secret with the instance role, and print only HTTP status codes, roles and counts.
"""

import secrets
import shlex

import pytest
import requests


@pytest.fixture(scope="session")
def admin_secret_arn(cloudformation_client, stack_name):
    params = {p["ParameterKey"]: p.get("ParameterValue", "")
              for p in cloudformation_client.describe_stacks(StackName=stack_name)["Stacks"][0]["Parameters"]}
    if params.get("AdminArn"):
        return params["AdminArn"]
    res = cloudformation_client.describe_stack_resource(StackName=stack_name, LogicalResourceId="AdminSecret")
    return res["StackResourceDetail"]["PhysicalResourceId"]


@pytest.fixture(scope="session")
def hosted_zone(cloudformation_client, stack_name):
    stack = cloudformation_client.describe_stacks(StackName=stack_name)["Stacks"][0]
    return next(p["ParameterValue"] for p in stack["Parameters"] if p["ParameterKey"] == "DnsRoute53HostedZoneName")


@pytest.fixture(scope="session")
def admin_on_instance(run_on_instance, admin_secret_arn, hosted_zone, aws_region):
    """Run bash on the instance with `signin SUFFIX` (signs in as the admin from the secret, with
    SUFFIX appended to the password; prints the HTTP status, response in $W/r) and
    `api METHOD PATH [curl args]` (calls Open WebUI as the admin). Secrets stay in a root-only
    temp dir: never on a command line, never printed."""
    prelude = f"""
set -o pipefail; umask 077; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
aws secretsmanager get-secret-value --region {aws_region} --secret-id {shlex.quote(admin_secret_arn)} \\
    --query SecretString --output text > "$W/s" || {{ echo READ_FAILED; exit 0; }}
signin() {{
  jq --arg d {shlex.quote('admin@' + hosted_zone)} --arg s "$1" '{{email: (.email // $d), password: (.password + $s)}}' "$W/s" \\
  | curl -s -o "$W/r" -w '%{{http_code}}' -H 'Content-Type: application/json' --data-binary @- \\
      http://127.0.0.1:8080/api/v1/auths/signin
}}
api() {{
  if [ ! -s "$W/h" ]; then
    [ "$(signin '')" = 200 ] || {{ echo ADMIN_SIGNIN_FAILED; exit 0; }}
    printf 'Authorization: Bearer %s\\n' "$(jq -r .token "$W/r")" > "$W/h"
  fi
  local m=$1 p=$2; shift 2
  curl -s -X "$m" -H @"$W/h" -H 'Content-Type: application/json' "$@" "http://127.0.0.1:8080$p"
}}
"""

    def run(body):
        # SSM runs commands with sh (dash on Ubuntu); this needs bash
        return run_on_instance("bash <<'OE_ADMIN_CHECK'\n" + prelude + body + "\nOE_ADMIN_CHECK").strip()

    return run


def _public_config(base_url):
    r = requests.get(f"{base_url}/api/config", timeout=10)
    assert r.status_code == 200
    return r.json()


def _signup(base_url):
    email = f"signup-test-{secrets.token_hex(4)}@example.com"
    r = requests.post(f"{base_url}/api/v1/auths/signup", timeout=30, json={
        "name": "Sign-up Test", "email": email, "password": secrets.token_urlsafe(24)})
    return email, r


class TestAdminAccount:

    def test_admin_exists_at_boot(self, base_url):
        """A fresh stack has a user before anyone visits: no onboarding (create-admin) screen."""
        config = _public_config(base_url)
        assert "onboarding" not in config, "Open WebUI has no users: the first visitor would become admin"

    def test_exactly_one_admin(self, admin_on_instance):
        out = admin_on_instance("api GET /api/v1/users/all | jq '[.users[] | select(.role == \"admin\")] | length'")
        assert out == "1", f"admin count: {out!r}"

    def test_admin_login_with_secret_password(self, admin_on_instance):
        assert admin_on_instance("echo \"$(signin '') $(jq -r .role \"$W/r\")\"") == "200 admin"

    def test_admin_login_with_wrong_password_fails(self, admin_on_instance):
        # Open WebUI 0.14.3 answers a bad password with 400 (INVALID_CRED), not 401
        out = admin_on_instance("echo \"$(signin -wrong) $(jq -r 'has(\"token\")' \"$W/r\")\"")
        assert out == "400 false", out


class TestSignupPolicy:

    def test_signup_is_off(self, base_url):
        assert _public_config(base_url)["features"]["enable_signup"] is False

    def test_first_signup_is_refused(self, base_url, admin_on_instance):
        """The first visitor can't sign up at all, let alone become admin."""
        email, r = _signup(base_url)
        assert r.status_code == 403, f"sign-up returned {r.status_code}: {r.text[:200]}"
        out = admin_on_instance(
            f"api GET /api/v1/users/all | jq --arg e {shlex.quote(email)} '[.users[] | select(.email == $e)] | length'")
        assert out == "0"

    def test_signup_enabled_by_admin_gives_pending_user(self, base_url, admin_on_instance):
        """After the admin turns sign-up on, new users are pending until approved, never admin."""
        toggle = ("api GET /api/v1/auths/admin/config > \"$W/c\"; "
                  "jq '.ENABLE_SIGNUP = {v}' \"$W/c\" | api POST /api/v1/auths/admin/config --data-binary @- "
                  "| jq -r .ENABLE_SIGNUP")
        assert admin_on_instance(toggle.format(v="true")) == "true"
        user_id = None
        try:
            assert _public_config(base_url)["features"]["enable_signup"] is True
            email, r = _signup(base_url)
            assert r.status_code == 200, f"sign-up returned {r.status_code}: {r.text[:200]}"
            body = r.json()
            user_id = body["id"]
            assert body["role"] == "pending"
            out = admin_on_instance("api GET /api/v1/users/all | jq '[.users[] | select(.role == \"admin\")] | length'")
            assert out == "1"
        finally:
            cleanup = toggle.format(v="false")
            if user_id:
                cleanup = f"api DELETE /api/v1/users/{shlex.quote(user_id)} >/dev/null; " + cleanup
            assert admin_on_instance(cleanup) == "false"
        assert _public_config(base_url)["features"]["enable_signup"] is False
