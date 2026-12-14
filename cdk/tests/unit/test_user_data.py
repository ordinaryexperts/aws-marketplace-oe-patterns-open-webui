import re, subprocess
from pathlib import Path

UD = Path(__file__).resolve().parents[2] / "open_webui" / "user_data.sh"


def _hf_token_block():
    s = UD.read_text()
    start = s.index("rm -f /root/vllm.env")
    end = s.index("# Tool-calling parser")
    return s[start:end]


def _run_hf_token_block(arn, aws_fn, tmp_path):
    env_file = tmp_path / "vllm.env"
    block = _hf_token_block()
    block = block.replace("/root/vllm.env", str(env_file))
    block = block.replace("${HfTokenParameterArn}", arn)
    block = block.replace("${AWS::Region}", "us-east-1")
    script = aws_fn + "\n" + block
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    return env_file, r


def test_hf_token_block_writes_root_only_env_file_without_leaking(tmp_path):
    env_file, r = _run_hf_token_block(
        "arn:aws:ssm:us-east-1:123456789012:parameter/x",
        "aws() { printf 'hf_SECRET_TOKEN\\n'; }",
        tmp_path,
    )
    assert env_file.read_text() == "HF_TOKEN=hf_SECRET_TOKEN\n"
    assert env_file.stat().st_mode & 0o777 == 0o600
    assert "hf_SECRET_TOKEN" not in r.stdout + r.stderr


def test_hf_token_block_reports_fetch_failure(tmp_path):
    env_file, r = _run_hf_token_block(
        "arn:aws:ssm:us-east-1:123456789012:parameter/x",
        "aws() { echo 'An error occurred (AccessDeniedException)' >&2; return 1; }",
        tmp_path,
    )
    assert not env_file.exists()
    assert "ERROR: could not read a Hugging Face token" in r.stdout


def test_hf_token_block_skipped_when_arn_empty(tmp_path):
    env_file, r = _run_hf_token_block(
        "",
        "aws() { printf 'hf_SECRET_TOKEN\\n'; }",
        tmp_path,
    )
    assert not env_file.exists()
    assert "Fetching" not in r.stdout


def test_tool_parser_case_matches_expected_models():
    s = UD.read_text()
    m = re.search(r'case "\$\{ModelName\}" in.*?\nesac', s, re.S)
    assert m, "tool-call parser case block not found"
    case_block = m.group(0)

    hermes_models = [
        "Qwen/Qwen3-8B",
        "ordinaryexperts/oe-support-qwen3-8b",
        "unsloth/Qwen3-8B-unsloth-bnb-4bit",
    ]
    non_hermes_models = [
        "meta-llama/Llama-3.1-8B-Instruct",
        "microsoft/phi-4",
        "zai-org/GLM-4-9B-0414",
    ]

    for model in hermes_models:
        script = case_block.replace("${ModelName}", model) + '\necho "$TOOL_CALL_ARGS"'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
        assert "hermes" in r.stdout, f"expected hermes parser for {model}, got: {r.stdout!r}"

    for model in non_hermes_models:
        script = case_block.replace("${ModelName}", model) + '\necho "$TOOL_CALL_ARGS"'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
        assert "hermes" not in r.stdout, f"expected no hermes parser for {model}, got: {r.stdout!r}"


def test_user_data_is_valid_bash_after_substitution():
    s = UD.read_text()
    # replace CFN ${Name} / ${AWS::X} placeholders with dummies so bash -n can parse
    s = re.sub(r"\$\{[A-Za-z][A-Za-z0-9:]*\}", "DUMMY", s)
    subprocess.run(["bash", "-n"], input=s, text=True, check=True)


def test_environment_file_only_in_vllm_unit():
    s = UD.read_text()
    before, after = s.split("/etc/systemd/system/open-webui.service")
    assert "EnvironmentFile=-/root/vllm.env" in before
    assert "EnvironmentFile=-/root/vllm.env" not in after
