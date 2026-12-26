"""The CloudWatch agent config is baked into the AMI by the packer appinstall script."""
import json
import re
from pathlib import Path

APPINSTALL = Path(__file__).resolve().parents[3] / "packer" / "ubuntu_2404_appinstall.sh"


def _agent_config():
    s = APPINSTALL.read_text()
    m = re.search(r"cat <<EOF > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json\n(.*?)\nEOF\n", s, re.S)
    assert m, "CloudWatch agent config heredoc not found"
    # unquoted heredoc: \$ is a literal $
    return json.loads(m.group(1).replace("\\$", "$"))


def _entries():
    return {e["file_path"]: e for e in _agent_config()["logs"]["logs_collected"]["files"]["collect_list"]}


def test_vllm_log_excludes_non_default_args_line():
    vllm = _entries()["/var/log/vllm.log"]
    assert vllm["filters"] == [{"type": "exclude", "expression": "non-default args:"}]
    rx = re.compile(vllm["filters"][0]["expression"])
    dump = ("(APIServer pid=1234) INFO 12-25 10:00:00 [utils.py:233] non-default args: "
            "{'model': 'Qwen/Qwen3-8B', 'api_key': ['CANARY']}")
    assert rx.search(dump)
    assert not rx.search("(APIServer pid=1234) INFO 12-25 10:00:01 [api_server.py:600] Starting vLLM API server 0 on http://0.0.0.0:8000")


def test_only_vllm_log_is_filtered():
    for path, entry in _entries().items():
        if path != "/var/log/vllm.log":
            assert "filters" not in entry, path


def test_shipped_files_unchanged():
    assert set(_entries()) == {
        "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
        "/var/log/dpkg.log", "/var/log/apt/history.log", "/var/log/cloud-init.log",
        "/var/log/cloud-init-output.log", "/var/log/auth.log", "/var/log/syslog",
        "/var/log/amazon/ssm/amazon-ssm-agent.log", "/var/log/amazon/ssm/errors.log",
        "/var/log/nginx/access.log", "/var/log/nginx/error.log",
        "/var/log/open-webui.log", "/var/log/vllm.log",
    }


def test_provisioning_scripts_purge_superseded_kernels():
    # aws-marketplace-utilities 1.12.0 adds the Ubuntu kernel full-upgrade and purge.
    m = re.search(r"^SCRIPT_VERSION=(\d+)\.(\d+)\.(\d+)$", APPINSTALL.read_text(), re.M)
    assert m and tuple(map(int, m.groups())) >= (1, 12, 0)


def test_build_fails_without_nvidia_module_for_boot_kernel():
    s = APPINSTALL.read_text()
    post = s.index('./"$SCRIPT_POSTINSTALL"')
    check = s.index('modinfo -k "$BOOT_KERNEL" nvidia')
    assert post < check
    assert 'dkms autoinstall -k "$BOOT_KERNEL"' in s
