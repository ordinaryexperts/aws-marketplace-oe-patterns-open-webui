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


def test_build_fails_without_matching_nvidia_module_for_boot_kernel():
    s = APPINSTALL.read_text()
    post = s.index('./"$SCRIPT_POSTINSTALL"')
    check = s.index('modinfo -k "$BOOT_KERNEL" -F version nvidia')
    assert post < check
    # module and userspace driver must be the same release
    assert "libnvidia-compute-580" in s[check:]
    assert "nvidia-dkms" in s[check:]  # fails if a DKMS driver crept back in


# --- NVIDIA driver: Ubuntu's precompiled modules, never NVIDIA's DKMS packages ---
# NVIDIA's 580.95.05 DKMS source (bundled with CUDA 13.0.2) does not compile on the 7.0
# linux-aws kernel that the 1.12.0 provisioning scripts' full-upgrade installs.

def _pin_file():
    s = APPINSTALL.read_text()
    m = re.search(r"cat <<'EOF' > /etc/apt/preferences.d/nvidia-driver-from-ubuntu\n(.*?)\nEOF\n", s, re.S)
    assert m, "driver pin file heredoc not found"
    return m.group(1)


def test_driver_packages_pinned_away_from_nvidia_repos():
    stanzas = [dict(re.findall(r"^([\w-]+): (.*)$", st, re.M)) for st in _pin_file().split("\n\n")]
    pins = {st["Pin"] for st in stanzas}
    assert pins == {"release l=NVIDIA CUDA", 'origin ""'}
    for st in stanzas:
        assert st["Pin-Priority"] == "-1"
        globs = st["Package"].split()
        for g in ("nvidia-*", "libnvidia-*", "linux-modules-nvidia-*"):
            assert g in globs


def test_driver_from_ubuntu_installed_before_cuda_repo_and_toolkit_only():
    s = APPINSTALL.read_text()
    pin = s.index("/etc/apt/preferences.d/nvidia-driver-from-ubuntu")
    driver = s.index("linux-modules-nvidia-580-open-aws nvidia-headless-no-dkms-580-open nvidia-utils-580")
    cuda_repo = s.index("dpkg -i cuda-repo-ubuntu2404")
    toolkit = s.index("install cuda-toolkit-13-0")
    assert pin < driver < cuda_repo < toolkit
    # the `cuda` metapackage pulls NVIDIA's DKMS driver; only the toolkit is installed
    assert not re.search(r"apt-get[^\n]* install cuda\b(?!-)", s)
