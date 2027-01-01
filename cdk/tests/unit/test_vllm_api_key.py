"""1.4.0: the vLLM API key never reaches ps, start scripts, unit files, user data or logs.

The key comes from VllmApiKeyParameterArn (read by the units' ExecStartPre at every start) or,
for stacks that still pass --api-key in the custom vLLM args, is moved out of those args at boot.
Either way it reaches vLLM and Open WebUI only through root-only env files.
"""
import os
import re
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

UD = Path(__file__).resolve().parents[2] / "open_webui" / "user_data.sh"
APPINSTALL = Path(__file__).resolve().parents[3] / "packer" / "ubuntu_2404_appinstall.sh"
HELPER_PATH = "/usr/local/sbin/oe-vllm-api-key"
CANARY = "CANARY-vllm-key-not-a-secret"


def _ami_file(path):
    m = re.search(r"cat <<'EOF' > " + re.escape(path) + r"\n(.*?)\nEOF\n", APPINSTALL.read_text(), re.S)
    assert m, f"{path} heredoc not found in the packer script"
    return m.group(1)


class Box:
    """The helper installed in a temp dir, with a stub aws CLI on PATH."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.arn_file = tmp_path / "etc" / "vllm-api-key-parameter-arn"
        self.vllm_env = tmp_path / "root" / "vllm.env"
        self.aws_log = tmp_path / "aws.log"
        self.arn_file.parent.mkdir()
        self.vllm_env.parent.mkdir()
        src = _ami_file(HELPER_PATH)
        src = src.replace('"/etc/oe/vllm-api-key-parameter-arn"', repr(str(self.arn_file)))
        src = src.replace('"/root/vllm.env"', repr(str(self.vllm_env)))
        self.helper = tmp_path / "oe-vllm-api-key"
        self.helper.write_text(src)
        self.helper.chmod(0o755)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.aws(stdout=CANARY)

    def aws(self, stdout="", rc=0, stderr=""):
        script = self.bin / "aws"
        script.write_text(
            "#!/bin/bash\n"
            f'printf "%s\\n" "$*" >> {shlex.quote(str(self.aws_log))}\n'
            f"printf '%s\\n' {shlex.quote(stdout)}\n"
            f"printf '%s\\n' {shlex.quote(stderr)} >&2\n"
            f"exit {rc}\n")
        script.chmod(0o755)

    def run(self, *args, stdin=""):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run(["python3", str(self.helper), *args], input=stdin,
                              capture_output=True, text=True, env=env)

    def aws_calls(self):
        return self.aws_log.read_text().splitlines() if self.aws_log.exists() else []


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


# --- write: ExecStartPre, VllmApiKeyParameterArn ---

ARN = "arn:aws:ssm:us-west-2:123456789012:parameter/oe/vllm-api-key"


def test_write_reads_parameter_into_root_only_env_file(box):
    box.arn_file.write_text(ARN + "\n")
    out = box.tmp / "run" / "oe-patterns" / "vllm-api-key.env"
    r = box.run("write", "VLLM_API_KEY", str(out))
    assert r.returncode == 0, r.stderr
    assert out.read_text() == f"VLLM_API_KEY={CANARY}\n"
    assert _mode(out) == 0o600 and _mode(out.parent) == 0o700
    assert CANARY not in r.stdout + r.stderr
    assert box.aws_calls() == [
        f"ssm get-parameter --region us-west-2 --name {ARN} --with-decryption --query Parameter.Value --output text"]


def test_write_without_parameter_removes_env_file_and_calls_nothing(box):
    out = box.tmp / "open-webui-api-key.env"
    out.write_text("OPENAI_API_KEY=stale\n")
    for arn_file_content in (None, "\n"):
        if arn_file_content is not None:
            box.arn_file.write_text(arn_file_content)
        r = box.run("write", "OPENAI_API_KEY", str(out))
        assert r.returncode == 0, r.stderr
        assert not out.exists()
    assert box.aws_calls() == []


def test_write_fails_closed_when_parameter_unreadable(box):
    box.arn_file.write_text(ARN)
    out = box.tmp / "vllm-api-key.env"
    out.write_text(f"VLLM_API_KEY={CANARY}\n")
    box.aws(rc=254, stderr="An error occurred (AccessDeniedException) when calling the GetParameter operation")
    r = box.run("write", "VLLM_API_KEY", str(out))
    assert r.returncode == 1
    assert not out.exists()
    assert f"ERROR: could not read a vLLM API key from {ARN}" in r.stderr
    assert "AccessDeniedException" in r.stderr
    assert CANARY not in r.stdout + r.stderr


@pytest.mark.parametrize("value", ["", "two\nlines", " padded"])
def test_write_rejects_empty_or_unusable_values(box, value):
    box.arn_file.write_text(ARN)
    box.aws(stdout=value)
    out = box.tmp / "k.env"
    r = box.run("write", "VLLM_API_KEY", str(out))
    assert r.returncode == 1 and not out.exists()
    assert "ERROR" in r.stderr


def test_write_rejects_a_non_arn(box):
    box.arn_file.write_text("my-parameter-name")
    r = box.run("write", "VLLM_API_KEY", str(box.tmp / "k.env"))
    assert r.returncode == 1 and box.aws_calls() == []


def test_write_quotes_special_characters_for_systemd(box):
    box.arn_file.write_text(ARN)
    box.aws(stdout='k"e\\y$1 #x')
    out = box.tmp / "k.env"
    assert box.run("write", "VLLM_API_KEY", str(out)).returncode == 0
    assert out.read_text() == 'VLLM_API_KEY="k\\"e\\\\y$1 #x"\n'


# --- split-args: --api-key left in CustomVllmConfigParameterArn by existing stacks ---

@pytest.mark.parametrize("args,kept", [
    (f"--api-key {CANARY} --max-num-seqs 4", "--max-num-seqs 4"),
    (f"--max-num-seqs 4 --api-key={CANARY}", "--max-num-seqs 4"),
    (f"--api_key {CANARY}", ""),
    (f"--api-key '{CANARY}' --enable-prefix-caching", "--enable-prefix-caching"),
])
def test_split_args_moves_single_key_to_vllm_env(box, args, kept):
    box.vllm_env.write_text("HF_TOKEN=hf_x\n")
    box.vllm_env.chmod(0o600)
    r = box.run("split-args", stdin=args + "\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout == kept
    assert box.vllm_env.read_text() == f"HF_TOKEN=hf_x\nVLLM_API_KEY={CANARY}\n"
    assert _mode(box.vllm_env) == 0o600
    assert CANARY not in r.stderr
    assert "moved --api-key from the custom vLLM args" in r.stderr
    assert "takes precedence" not in r.stderr


def test_split_args_creates_root_only_env_file(box):
    r = box.run("split-args", stdin=f"--api-key {CANARY}\n")
    assert r.returncode == 0 and r.stdout == ""
    assert _mode(box.vllm_env) == 0o600


def test_split_args_keeps_quoted_args_meaning_for_bash(box):
    args = f"""--override-generation-config '{{"temperature": 0.6}}' --api-key {CANARY} --served-model-name "my model" """
    r = box.run("split-args", stdin=args)
    assert r.returncode == 0, r.stderr
    # start-vllm.sh parses the args with bash, so compare what bash makes of them
    words = subprocess.run(["bash", "-c", f'printf "%s\\n" {r.stdout}'], capture_output=True, text=True,
                           check=True).stdout.splitlines()
    assert words == ["--override-generation-config", '{"temperature": 0.6}', "--served-model-name", "my model"]


@pytest.mark.parametrize("args", [
    "--max-num-seqs 4  --enable-prefix-caching",
    "--chat-template /tmp/api-key.jinja",
    "",
])
def test_split_args_without_api_key_is_unchanged(box, args):
    r = box.run("split-args", stdin=args + "\n")
    assert r.returncode == 0 and r.stdout == args and r.stderr == ""
    assert not box.vllm_env.exists()


@pytest.mark.parametrize("args", [
    f"--api-key {CANARY} second-key",
    f"--api-key {CANARY} --api-key other",
    f"--api-key {CANARY} --chat-template 'unbalanced",
    "--max-num-seqs 4 --api-key",
])
def test_split_args_leaves_what_it_cannot_move(box, args):
    r = box.run("split-args", stdin=args + "\n")
    assert r.returncode == 0
    assert r.stdout == args
    assert not box.vllm_env.exists()
    assert "WARNING: --api-key left on the vLLM command line" in r.stderr
    assert CANARY not in r.stderr


def test_split_args_notes_parameter_precedence(box):
    box.arn_file.write_text(ARN)
    r = box.run("split-args", stdin=f"--api-key {CANARY}\n")
    assert "VllmApiKeyParameterArn is set and takes precedence" in r.stderr
    assert box.aws_calls() == []


# --- AMI units ---

def test_units_read_the_key_at_every_start():
    vllm = _ami_file("/etc/systemd/system/vllm.service")
    owui = _ami_file("/etc/systemd/system/open-webui.service")
    # vLLM fails closed: no "-" prefix, so an unreadable key stops vLLM instead of starting it open
    assert ("ExecStartPre=/usr/local/sbin/oe-vllm-api-key write VLLM_API_KEY "
            "/run/oe-patterns/vllm-api-key.env") in vllm.splitlines()
    # Open WebUI starts anyway (its UI and other connections still work)
    assert ("ExecStartPre=-/usr/local/sbin/oe-vllm-api-key write OPENAI_API_KEY "
            "/run/oe-patterns/open-webui-api-key.env") in owui.splitlines()
    for unit in (vllm, owui):
        assert "API_KEY=" not in unit and "--api-key" not in unit


def test_helper_installed_root_owned_executable():
    s = APPINSTALL.read_text()
    assert f"chmod 755 {HELPER_PATH}" in s
    assert "mkdir -p /etc/oe" in s
    assert _ami_file(HELPER_PATH).startswith("#!/usr/bin/python3\n")


# --- user data ---

def _ud_block(start, end):
    s = UD.read_text()
    i = s.index(start)
    return s[i:s.index(end, i)]


def test_user_data_writes_only_the_parameter_arn():
    s = UD.read_text()
    assert 'echo "${VllmApiKeyParameterArn}" > /etc/oe/vllm-api-key-parameter-arn' in s
    assert s.index("/etc/oe/vllm-api-key-parameter-arn") < s.index("systemctl start vllm.service")
    assert "VLLM_API_KEY" not in s and "OPENAI_API_KEY" not in s


def test_custom_api_key_moved_before_start_script_is_written(tmp_path):
    box = Box(tmp_path)
    start_vllm = tmp_path / "start-vllm.sh"
    block = _ud_block("# move a custom --api-key", "systemctl enable vllm.service")
    block = block.replace(HELPER_PATH, str(box.helper)).replace("/root/start-vllm.sh", str(start_vllm))
    block = block.replace("${ModelName}", "Qwen/Qwen3-8B")
    script = f"CUSTOM_VLLM_ARGS='--api-key {CANARY} --max-num-seqs 4'\n" + block
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rendered = start_vllm.read_text()
    assert CANARY not in rendered and "--api-key" not in rendered
    assert re.search(r"^vllm serve Qwen/Qwen3-8B --gpu-memory-utilization 0.95 .*--tool-call-parser hermes "
                     r"--max-model-len 32768 --kv-cache-dtype fp8 --max-num-seqs 4$", rendered, re.M)
    assert box.vllm_env.read_text() == f"VLLM_API_KEY={CANARY}\n"
    assert CANARY not in r.stdout + r.stderr


def test_custom_args_kept_if_helper_unavailable(tmp_path):
    # e.g. an older AMI without the helper: the args must not be lost
    block = _ud_block("# move a custom --api-key", "# Default tool-call parser")
    block = block.replace(HELPER_PATH, str(tmp_path / "missing"))
    script = "CUSTOM_VLLM_ARGS='--max-num-seqs 4'\n" + block + '\nprintf "%s" "$CUSTOM_VLLM_ARGS"'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert r.stdout == "--max-num-seqs 4"


def test_start_scripts_hold_no_secret_values():
    s = UD.read_text()
    # WEBUI_SECRET_KEY is read from the root-only secrets.json when the service starts,
    # not written into the start script at boot
    assert "export WEBUI_SECRET_KEY=\\$(jq -r .WEBUI_SECRET_KEY /opt/oe/patterns/secrets.json)" in s
    assert "$WEBUI_SECRET_KEY" not in s
    assert not re.search(r"^WEBUI_SECRET_KEY=", s, re.M)
