import re, subprocess
from pathlib import Path

import pytest

UD = Path(__file__).resolve().parents[2] / "open_webui" / "user_data.sh"
# Static files (systemd units, logrotate, vLLM logging config) are baked into the AMI.
APPINSTALL = Path(__file__).resolve().parents[3] / "packer" / "ubuntu_2404_appinstall.sh"


def _ami_file(path):
    m = re.search(r"cat <<'EOF' > " + re.escape(path) + r"\n(.*?)\nEOF\n", APPINSTALL.read_text(), re.S)
    assert m, f"{path} heredoc not found in the packer script"
    return m.group(1)


def _hf_token_block():
    s = UD.read_text()
    start = s.index("rm -f /root/vllm.env")
    end = s.index("# Default tool-call parser")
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


# Names registered in vLLM 0.36.0 vllm/tool_parsers/__init__.py. vLLM refuses to start with an
# unknown --tool-call-parser; gpt-oss's parser is "openai" (there has never been a "gpt_oss").
VLLM_TOOL_PARSERS = {"hermes", "phi4_mini_json", "openai"}


@pytest.mark.parametrize("model,parser", [
    ("Qwen/Qwen3-8B", "hermes"),
    ("Qwen/Qwen3-Coder-30B-A3B-Instruct", "hermes"),
    ("nvidia/OpenReasoning-Nemotron-32B", "hermes"),
    ("microsoft/Phi-4-mini-reasoning", "phi4_mini_json"),
    ("openai/gpt-oss-20b", "openai"),
])
def test_tool_parser_per_dropdown_model(model, parser):
    m = re.search(r'case "\$\{ModelName\}" in.*?\nesac', UD.read_text(), re.S)
    script = m.group(0).replace("${ModelName}", model) + '\necho "$TOOL_CALL_ARGS"'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert r.stdout.split() == ["--enable-auto-tool-choice", "--tool-call-parser", parser]
    assert parser in VLLM_TOOL_PARSERS


def test_user_data_is_valid_bash_after_substitution():
    s = UD.read_text()
    # replace CFN ${Name} / ${AWS::X} placeholders with dummies so bash -n can parse
    s = re.sub(r"\$\{[A-Za-z][A-Za-z0-9:]*\}", "DUMMY", s)
    subprocess.run(["bash", "-n"], input=s, text=True, check=True)


def test_unit_environment_files():
    # vLLM: HF token and a moved custom --api-key (boot), then the VllmApiKeyParameterArn key
    # (each start), which wins because it is loaded last. Open WebUI only gets the API key.
    vllm = [l for l in _ami_file("/etc/systemd/system/vllm.service").splitlines() if l.startswith("EnvironmentFile")]
    assert vllm == ["EnvironmentFile=-/root/vllm.env", "EnvironmentFile=-/run/oe-patterns/vllm-api-key.env"]
    owui = [l for l in _ami_file("/etc/systemd/system/open-webui.service").splitlines() if l.startswith("EnvironmentFile")]
    assert owui == ["EnvironmentFile=-/run/oe-patterns/open-webui-api-key.env"]


def test_static_files_live_in_the_ami_not_user_data():
    # User data is capped at 16384 bytes by EC2; keep static content in the AMI.
    s = UD.read_text()
    for path in ("/etc/systemd/system/", "/etc/logrotate.d/", "/etc/vllm/"):
        assert path not in s, path
    for path in ("/etc/systemd/system/vllm.service", "/etc/systemd/system/open-webui.service",
                 "/etc/logrotate.d/vllm", "/etc/logrotate.d/open-webui", "/etc/vllm/logging.json"):
        _ami_file(path)
    for unit in ("vllm.service", "open-webui.service"):
        assert f"systemctl enable {unit}" in s and f"systemctl start {unit}" in s


def test_nginx_site_in_ami_with_hostname_filled_by_user_data():
    site = _ami_file("/etc/nginx/sites-available/openwebui")
    assert "server_name HOSTNAME_PLACEHOLDER;" in site
    assert "proxy_set_header Host $host;" in site  # quoted heredoc: no \$ escapes
    s = UD.read_text()
    assert "server {" not in s
    assert "sed -i 's|HOSTNAME_PLACEHOLDER|${Hostname}|' /etc/nginx/sites-available/openwebui" in s


# --- 1.3.1: custom vLLM args and other secrets must never reach logs ---

CANARY = "CANARY-unit-test-not-a-secret"


def _block(start_marker, end_marker):
    s = UD.read_text()
    start = s.index(start_marker)
    end = s.index(end_marker, start)
    return s[start:end]


def _custom_vllm_args_block():
    return _block("CUSTOM_VLLM_ARGS=\"\"", "# Hugging Face token")


def _run_custom_vllm_args_block(arn, aws_fn, tmp_path):
    """Run the custom-args block with a stubbed aws CLI. Returns (applied args, process)."""
    args_out = tmp_path / "args"
    block = _custom_vllm_args_block()
    block = block.replace("${CustomVllmConfigParameterArn}", arn)
    block = block.replace("${AWS::Region}", "us-east-1")
    script = aws_fn + "\n" + block + f'\nprintf "%s" "$CUSTOM_VLLM_ARGS" > {args_out}'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    return args_out.read_text(), r


def test_custom_vllm_args_are_applied_but_never_logged(tmp_path):
    args = f"--api-key {CANARY} --max-num-seqs 4"
    applied, r = _run_custom_vllm_args_block(
        "arn:aws:ssm:us-east-1:123456789012:parameter/x",
        f"aws() {{ printf '%s\\n' '{args}'; }}",
        tmp_path,
    )
    assert r.returncode == 0, r.stderr
    assert applied == args
    assert CANARY not in r.stdout + r.stderr
    assert "Custom vLLM args applied: 4 words (values are not logged)" in r.stdout


def test_custom_vllm_args_fetch_failure_starts_without_args(tmp_path):
    applied, r = _run_custom_vllm_args_block(
        "arn:aws:ssm:us-east-1:123456789012:parameter/x",
        "aws() { echo 'An error occurred (AccessDeniedException)' >&2; return 254; }",
        tmp_path,
    )
    assert applied == ""
    assert "ERROR: could not read custom vLLM config" in r.stdout


def test_no_echo_of_custom_vllm_args_values():
    # Only the word count may be printed; never the variable itself.
    for line in UD.read_text().splitlines():
        if re.search(r"\b(echo|printf)\b", line) and "CUSTOM_VLLM_ARGS" in line:
            assert "wc -w <<< \"$CUSTOM_VLLM_ARGS\"" in line, line


def test_no_xtrace_in_user_data():
    assert not re.search(r"^\s*set\s+-[a-z]*x", UD.read_text(), re.M)


def _vllm_logging_config():
    import json
    return json.loads(_ami_file("/etc/vllm/logging.json"))


def test_vllm_service_uses_logging_config():
    unit = _ami_file("/etc/systemd/system/vllm.service")
    assert 'Environment="VLLM_LOGGING_CONFIG_PATH=/etc/vllm/logging.json"' in unit


def test_vllm_logging_config_matches_vllm_default_except_arg_dump():
    cfg = _vllm_logging_config()
    assert cfg["version"] == 1 and cfg["disable_existing_loggers"] is False
    # vLLM 0.36.0 DEFAULT_LOGGING_CONFIG (vllm/logger.py), non-color variant, empty prefix
    assert cfg["formatters"]["vllm"] == {
        "()": "vllm.logging_utils.NewLineFormatter",
        "datefmt": "%m-%d %H:%M:%S",
        "format": "(%(vllm_process_name)s pid=%(process)d) %(levelname)s %(asctime)s "
                  "[%(fileinfo)s:%(lineno)d] %(message)s",
        "log_level": "INFO",
    }
    assert cfg["handlers"]["vllm"]["stream"] == "ext://sys.stdout"
    assert cfg["loggers"]["vllm"] == {"handlers": ["vllm"], "level": "INFO", "propagate": False}
    # vllm.entrypoints.common.startup logs "non-default args" (log_non_default_args) in 0.36.0
    assert cfg["loggers"]["vllm.entrypoints.common.startup"]["level"] == "WARNING"


STARTUP_LOGGER = "vllm.entrypoints.common.startup"


def test_vllm_logging_config_drops_non_default_args_line_only():
    import io, logging, logging.config
    cfg = _vllm_logging_config()
    # NewLineFormatter is only importable inside the vLLM venv; swap in a plain formatter.
    cfg["formatters"]["vllm"] = {"format": "%(name)s %(message)s"}
    buf = io.StringIO()
    cfg["handlers"]["vllm"]["stream"] = buf
    logging.config.dictConfig(cfg)
    try:
        logging.getLogger(STARTUP_LOGGER).info("non-default args: %s", {"api_key": [CANARY]})
        logging.getLogger(STARTUP_LOGGER).warning("utils warning still shown")
        logging.getLogger("vllm.entrypoints.openai.api_server").info("vLLM API server version 0.36.0")
        out = buf.getvalue()
        assert CANARY not in out and "non-default args" not in out
        assert "utils warning still shown" in out
        assert "vLLM API server version 0.36.0" in out
    finally:
        for name in ("vllm", STARTUP_LOGGER):
            lg = logging.getLogger(name)
            lg.handlers.clear(); lg.setLevel(logging.NOTSET); lg.propagate = True


def test_secrets_json_is_root_only(tmp_path):
    block = _block("mkdir -p /opt/oe/patterns", "# vLLM API key")
    d = tmp_path / "patterns"
    block = block.replace("/opt/oe/patterns", str(d))
    block = block.replace("${SecretArn}", "arn:x").replace("${AWS::Region}", "us-east-1")
    fake = ("aws() { if [[ $1 == secretsmanager ]]; then echo '{\"Name\":\"n\"}';"
            " else echo '\"{\\\"WEBUI_SECRET_KEY\\\":\\\"k\\\"}\"'; fi; }\n")
    r = subprocess.run(["bash", "-c", "umask 022\n" + fake + block], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (d / "secrets.json").stat().st_mode & 0o777 == 0o600
    assert d.stat().st_mode & 0o777 == 0o700
    assert "WEBUI_SECRET_KEY" in (d / "secrets.json").read_text()


def test_start_scripts_created_root_only_before_secrets_written():
    s = UD.read_text()
    for path in ("/root/start-vllm.sh", "/root/start-open-webui.sh"):
        create = s.index(f"install -m 700 /dev/null {path}")
        write = s.index(f"cat <<EOF > {path}")
        assert create < write, path


def test_vllm_readiness_uses_unauthenticated_health_endpoint():
    s = UD.read_text()
    assert "wait_for http://127.0.0.1:8000/health 360" in s
    assert "8000/v1/models" not in s
