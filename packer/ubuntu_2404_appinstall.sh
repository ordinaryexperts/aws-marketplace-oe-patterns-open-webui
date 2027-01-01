SCRIPT_VERSION=1.16.1
SCRIPT_PREINSTALL=ubuntu_2204_2404_preinstall.sh
SCRIPT_POSTINSTALL=ubuntu_2204_2404_postinstall.sh
OPEN_WEBUI_VERSION=0.14.3
VLLM_VERSION=0.36.0
PYTHON_VERSION=3.12

# preinstall steps
echo "Downloading preinstall script (version $SCRIPT_VERSION)..."
curl -sS -O "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_PREINSTALL"
if [ ! -f "$SCRIPT_PREINSTALL" ]; then
    echo "ERROR: Failed to download preinstall script"
    exit 1
fi
echo "Downloaded $SCRIPT_PREINSTALL successfully"
chmod +x $SCRIPT_PREINSTALL
echo "Executing preinstall script..."
./$SCRIPT_PREINSTALL
PREINSTALL_EXIT_CODE=$?
if [ $PREINSTALL_EXIT_CODE -ne 0 ]; then
    echo "ERROR: Preinstall script exited with code $PREINSTALL_EXIT_CODE"
    exit 1
fi
echo "Preinstall script completed successfully"

# Verify CloudWatch agent was installed by preinstall
echo "Verifying CloudWatch agent installation..."
if [ -f /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent ]; then
    echo "CloudWatch agent binary found at /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent"
    /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent -version
else
    echo "ERROR: CloudWatch agent binary NOT found - preinstall may have failed"
    echo "Checking if collectd was installed..."
    if dpkg -l | grep -q collectd; then
        echo "collectd is installed"
    else
        echo "ERROR: collectd is also missing"
    fi
    exit 1
fi

rm $SCRIPT_PREINSTALL

# aws cloudwatch - configure after preinstall has installed the agent
echo "Configuring CloudWatch agent..."
mkdir -p /opt/aws/amazon-cloudwatch-agent/etc
cat <<EOF > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
{
  "agent": {
    "metrics_collection_interval": 60,
    "run_as_user": "root",
    "logfile": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log"
  },
  "metrics": {
    "metrics_collected": {
      "collectd": {
        "metrics_aggregation_interval": 60
      },
      "disk": {
        "measurement": ["used_percent"],
        "metrics_collection_interval": 60,
        "resources": ["*"]
      },
      "mem": {
        "measurement": ["mem_used_percent"],
        "metrics_collection_interval": 60
      }
    },
    "append_dimensions": {
      "ImageId": "\${aws:ImageId}",
      "InstanceId": "\${aws:InstanceId}",
      "InstanceType": "\${aws:InstanceType}",
      "AutoScalingGroupName": "\${aws:AutoScalingGroupName}"
    }
  },
  "logs": {
    "logs_collected": {
      "files": {
        "collect_list": [
          {
            "file_path": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/dpkg.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/dpkg.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/apt/history.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/apt/history.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init-output.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init-output.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/auth.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/auth.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/syslog",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/syslog",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/amazon-ssm-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/amazon-ssm-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/errors.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/errors.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/nginx/access.log",
            "log_group_name": "ASG_APP_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/nginx/access.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/nginx/error.log",
            "log_group_name": "ASG_APP_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/nginx/error.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/open-webui.log",
            "log_group_name": "ASG_APP_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/open-webui.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/vllm.log",
            "log_group_name": "ASG_APP_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/vllm.log",
            "timezone": "UTC",
            "filters": [
              {
                "type": "exclude",
                "expression": "non-default args:"
              }
            ]
          }
        ]
      }
    },
    "log_stream_name": "{instance_id}"
  }
}
EOF

# Static service files. user data writes the start scripts they run, then enables and starts
# the services. Kept here, not in user data, which EC2 caps at 16384 bytes.
# vLLM logging config (VLLM_LOGGING_CONFIG_PATH in vllm.service). Same handler and format as
# vLLM's built-in default (vllm/logger.py DEFAULT_LOGGING_CONFIG, 0.36.0), plus one change: the
# logger that prints every non-default CLI argument at startup ("non-default args: {...}") is
# raised to WARNING. That line goes to /var/log/vllm.log, which is shipped to CloudWatch Logs;
# vLLM redacts only api_key and hf_token in it, and custom args can hold other secrets. The logger
# is vllm.entrypoints.common.startup from vLLM 0.33 (vllm.entrypoints.utils up to 0.22), and it
# logs nothing else at INFO. Re-check the name when bumping vLLM. The CloudWatch agent config
# above also drops that line from vllm.log, in case vLLM moves it to another logger again.
mkdir -p /etc/vllm
cat <<'EOF' > /etc/vllm/logging.json
{
  "version": 1,
  "disable_existing_loggers": false,
  "formatters": {
    "vllm": {
      "()": "vllm.logging_utils.NewLineFormatter",
      "datefmt": "%m-%d %H:%M:%S",
      "format": "(%(vllm_process_name)s pid=%(process)d) %(levelname)s %(asctime)s [%(fileinfo)s:%(lineno)d] %(message)s",
      "log_level": "INFO"
    }
  },
  "handlers": {
    "vllm": {
      "class": "logging.StreamHandler",
      "formatter": "vllm",
      "level": "INFO",
      "stream": "ext://sys.stdout"
    }
  },
  "loggers": {
    "vllm": {
      "handlers": ["vllm"],
      "level": "INFO",
      "propagate": false
    },
    "vllm.entrypoints.common.startup": {
      "level": "WARNING"
    }
  }
}
EOF
chmod 644 /etc/vllm/logging.json

# vLLM API key helper. Keeps the key out of the process list, the start scripts, the unit files,
# user data and logs: it reaches vLLM (VLLM_API_KEY) and Open WebUI (OPENAI_API_KEY) only through
# root-only env files that the units load with EnvironmentFile=.
#   write VAR FILE  ExecStartPre of vllm.service and open-webui.service. Reads the SSM SecureString
#                   named in /etc/oe/vllm-api-key-parameter-arn (VllmApiKeyParameterArn, written by
#                   user data) with the instance role at every service start, and writes VAR=<key>
#                   to FILE (600, in a 700 directory on tmpfs). No ARN: removes FILE.
#   split-args      Boot time. Moves one --api-key in the custom vLLM args (stdin) to VLLM_API_KEY
#                   in /root/vllm.env (600) and prints the remaining args. Args it can't move
#                   safely are printed unchanged.
# Never prints a key value; messages carry only paths, ARNs and counts.
mkdir -p /etc/oe
cat <<'EOF' > /usr/local/sbin/oe-vllm-api-key
#!/usr/bin/python3
import os
import re
import shlex
import subprocess
import sys

ARN_FILE = "/etc/oe/vllm-api-key-parameter-arn"
VLLM_ENV = "/root/vllm.env"
ARN_RE = re.compile(r"arn:aws[a-z0-9-]*:ssm:([a-z0-9-]+):\d{12}:parameter/[A-Za-z0-9_./-]+")
PLAIN = re.compile(r"[A-Za-z0-9._~+/=:@%-]+")


def log(msg):
    print(f"oe-vllm-api-key: {msg}", file=sys.stderr, flush=True)


def env_line(var, value):
    # systemd EnvironmentFile= syntax; quote anything beyond plain token characters
    if PLAIN.fullmatch(value):
        return f"{var}={value}\n"
    return '%s="%s"\n' % (var, value.replace("\\", "\\\\").replace('"', '\\"'))


def usable(key):
    return bool(key) and key.isprintable() and key == key.strip()


def configured_arn():
    try:
        with open(ARN_FILE) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write(var, path):
    arn = configured_arn()
    if not arn:
        remove(path)
        return 0
    m = ARN_RE.fullmatch(arn)
    if not m:
        remove(path)
        log(f"ERROR: {ARN_FILE} does not hold an SSM parameter ARN")
        return 1
    try:
        r = subprocess.run(
            ["aws", "ssm", "get-parameter", "--region", m.group(1), "--name", arn,
             "--with-decryption", "--query", "Parameter.Value", "--output", "text"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        r = None
        err = type(e).__name__
    else:
        err = r.stderr.strip()
    key = r.stdout.rstrip("\n") if r is not None and r.returncode == 0 else ""
    if not usable(key):
        remove(path)
        log(f"ERROR: could not read a vLLM API key from {arn} ({err or 'empty or not one line'}). "
            "The parameter must exist in that region; a SecureString encrypted with a "
            "customer-managed KMS key needs kms:Decrypt on the instance role.")
        return 1
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    os.chmod(os.path.dirname(path), 0o700)
    tmp = path + ".tmp"
    remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(env_line(var, key))
    os.replace(tmp, path)
    log(f"{var} set from {arn}")
    return 0


def split_args(args):
    """(args to keep, the key or None, reason it was left)."""
    try:
        toks = shlex.split(args)
    except ValueError:
        return args, None, "the args have unbalanced quotes"
    keys, rest, flags, i = [], [], 0, 0
    while i < len(toks):
        name, eq, value = toks[i].partition("=")
        i += 1
        if name not in ("--api-key", "--api_key"):
            rest.append(toks[i - 1])
            continue
        flags += 1
        if eq:
            keys.append(value)
        while not eq and i < len(toks) and not toks[i].startswith("-"):
            keys.append(toks[i])
            i += 1
    if flags == 0:
        return args, None, None
    if flags != 1 or len(keys) != 1 or not usable(keys[0]):
        return args, None, f"found {flags} --api-key options with {len(keys)} values; only a single key can move"
    return shlex.join(rest), keys[0], None


def split_args_cmd():
    args = sys.stdin.read().rstrip("\n")
    kept, key, reason = split_args(args)
    if key is not None:
        fd = os.open(VLLM_ENV, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(env_line("VLLM_API_KEY", key))
        log(f"moved --api-key from the custom vLLM args to VLLM_API_KEY in {VLLM_ENV}")
        if configured_arn():
            log("VllmApiKeyParameterArn is set and takes precedence over that --api-key")
    elif reason:
        log(f"WARNING: --api-key left on the vLLM command line, visible in ps: {reason}. "
            "Use VllmApiKeyParameterArn instead.")
    sys.stdout.write(kept)
    return 0


def main(argv):
    os.umask(0o077)
    if len(argv) == 3 and argv[0] == "write":
        return write(argv[1], argv[2])
    if argv == ["split-args"]:
        return split_args_cmd()
    log("usage: oe-vllm-api-key write VAR FILE | split-args")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
EOF
chmod 755 /usr/local/sbin/oe-vllm-api-key

cat <<'EOF' > /etc/systemd/system/vllm.service
[Unit]
Description=vLLM
After=network.target

[Service]
Type=simple
ExecStartPre=/usr/local/sbin/oe-vllm-api-key write VLLM_API_KEY /run/oe-patterns/vllm-api-key.env
ExecStart=/root/start-vllm.sh
KillSignal=SIGTERM
KillMode=mixed
Restart=always
RestartSec=3
StandardOutput=append:/var/log/vllm.log
StandardError=append:/var/log/vllm.log
Environment="PATH=/opt/vllm-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="VLLM_LOGGING_CONFIG_PATH=/etc/vllm/logging.json"
EnvironmentFile=-/root/vllm.env
EnvironmentFile=-/run/oe-patterns/vllm-api-key.env

[Install]
WantedBy=multi-user.target
EOF

cat <<'EOF' > /etc/logrotate.d/vllm
/var/log/vllm.log {
    daily
    rotate 7
    copytruncate
    compress
    missingok
    notifempty
}
EOF

cat <<'EOF' > /etc/systemd/system/open-webui.service
[Unit]
Description=Open WebUI
After=network.target

[Service]
Type=simple
ExecStartPre=-/usr/local/sbin/oe-vllm-api-key write OPENAI_API_KEY /run/oe-patterns/open-webui-api-key.env
ExecStart=/root/start-open-webui.sh
KillSignal=SIGTERM
KillMode=mixed
Restart=always
RestartSec=3
StandardOutput=append:/var/log/open-webui.log
StandardError=append:/var/log/open-webui.log
Environment="PATH=/opt/open-webui-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EnvironmentFile=-/run/oe-patterns/open-webui-api-key.env

[Install]
WantedBy=multi-user.target
EOF

cat <<'EOF' > /etc/logrotate.d/open-webui
/var/log/open-webui.log {
    daily
    rotate 7
    copytruncate
    compress
    missingok
    notifempty
}
EOF


# rust
echo "Installing Rust..."
apt-get install -y -qq rustc cargo > /dev/null

# nvtop (GPU monitoring tool)
echo "Installing nvtop..."
apt-get install -y -qq nvtop > /dev/null

# NVIDIA driver, from Ubuntu's archive (restricted). linux-modules-nvidia-580-open-aws holds
# precompiled, signed modules for the linux-aws kernel ABI and moves in step with linux-aws, so the
# driver matches the kernel at build time and after kernel security updates on the instance.
# NVIDIA's own driver packages (which the `cuda` metapackage pulls) build the module with DKMS, and
# 580.95.05, the driver bundled with CUDA 13.0.2, does not compile on the 7.0 kernel that the
# preinstall's full-upgrade installs.
# NVIDIA's repos carry driver packages with the same names, and their pin file below gives
# "NVIDIA CUDA" priority 600, so apt would install or upgrade to NVIDIA's userspace and leave it
# mismatched with Ubuntu's kernel module. Pin them out; the CUDA toolkit has no driver dependencies.
# The local installer repos below have an empty origin.
cat <<'EOF' > /etc/apt/preferences.d/nvidia-driver-from-ubuntu
Package: nvidia-* libnvidia-* linux-modules-nvidia-* linux-objects-nvidia-* linux-signatures-nvidia-*
Pin: release l=NVIDIA CUDA
Pin-Priority: -1

Package: nvidia-* libnvidia-* linux-modules-nvidia-* linux-objects-nvidia-* linux-signatures-nvidia-*
Pin: origin ""
Pin-Priority: -1
EOF
echo "Installing NVIDIA driver 580 (Ubuntu precompiled kernel modules)..."
apt-get update -qq
apt-get -y install linux-modules-nvidia-580-open-aws nvidia-headless-no-dkms-580-open nvidia-utils-580 > /dev/null \
    || { echo "ERROR: NVIDIA driver install failed"; exit 1; }

# CUDA toolkit (the driver is installed above)
echo "Downloading CUDA repository configuration..."
wget -q https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/cuda-ubuntu2404.pin
mv cuda-ubuntu2404.pin /etc/apt/preferences.d/cuda-repository-pin-600

echo "Downloading CUDA 13.0.2 installer (this may take a few minutes)..."
wget -q https://developer.download.nvidia.com/compute/cuda/13.0.2/local_installers/cuda-repo-ubuntu2404-13-0-local_13.0.2-580.95.05-1_amd64.deb
echo "CUDA installer downloaded successfully"
echo "Installing CUDA repository package..."
dpkg -i cuda-repo-ubuntu2404-13-0-local_13.0.2-580.95.05-1_amd64.deb
cp /var/cuda-repo-ubuntu2404-13-0-local/cuda-*-keyring.gpg /usr/share/keyrings/
apt-get update -qq

echo "Installing CUDA toolkit (this will take several minutes)..."
apt-get -y install cuda-toolkit-13-0 > /dev/null || { echo "ERROR: CUDA toolkit install failed"; exit 1; }

# cuDNN
echo "Downloading cuDNN 9.13.0 installer (this may take a few minutes)..."
wget -q https://developer.download.nvidia.com/compute/cudnn/9.13.0/local_installers/cudnn-local-repo-ubuntu2404-9.13.0_1.0-1_amd64.deb
echo "cuDNN installer downloaded successfully"
echo "Installing cuDNN repository package..."
dpkg -i cudnn-local-repo-ubuntu2404-9.13.0_1.0-1_amd64.deb
cp /var/cudnn-local-repo-ubuntu2404-9.13.0/cudnn-*-keyring.gpg /usr/share/keyrings/
apt-get update -qq
echo "Installing cuDNN..."
apt-get -y install cudnn cudnn-cuda-13 > /dev/null

# Python virtual environments (system Python 3.12 from Ubuntu 24.04). vLLM and Open WebUI each
# get their own: Open WebUI pins exact versions of shared packages (fastapi, transformers, ...)
# that conflict with vLLM's requirements, and in one venv whichever installed last won.
echo "Installing python3-venv package..."
apt-get install -y -qq python3-venv > /dev/null
python3 --version  # Should be 3.12.x on Ubuntu 24.04
echo "Installing vLLM $VLLM_VERSION in /opt/vllm-venv..."
python3 -m venv /opt/vllm-venv
/opt/vllm-venv/bin/pip install --quiet --upgrade pip
/opt/vllm-venv/bin/pip install --quiet vllm==$VLLM_VERSION || { echo "ERROR: vLLM install failed"; exit 1; }
/opt/vllm-venv/bin/pip check || { echo "ERROR: vLLM venv has conflicting requirements"; exit 1; }
# The vllm CLI (even --version) needs a GPU it can see, and the driver built above is for the
# new kernel, not the one this build runs on: check the installed version instead.
[ "$(/opt/vllm-venv/bin/python -c 'import importlib.metadata as m; print(m.version("vllm"))')" = "$VLLM_VERSION" ] \
    || { echo "ERROR: vLLM $VLLM_VERSION is not installed"; exit 1; }
# The PyPI wheel is built with CUDA 13.2 and runs on torch's CUDA 13.0 runtime and the 580 driver
# (CUDA minor version compatibility). Load its core kernels so a missing runtime symbol fails here.
/opt/vllm-venv/bin/python - <<'PY' || { echo "ERROR: vLLM CUDA kernels do not load"; exit 1; }
import importlib, importlib.util, torch
names = [n for n in ("_C", "_C_stable_libtorch", "_moe_C", "_moe_C_stable_libtorch", "cumem_allocator")
         if importlib.util.find_spec("vllm." + n)]
assert names, "no vLLM CUDA kernel modules found"
for n in names:
    importlib.import_module("vllm." + n)
print(f"torch {torch.__version__} (CUDA {torch.version.cuda}); vLLM kernels load: {' '.join(names)}")
PY

# NOTE: Model pre-downloading has been removed from AMI build
# Models will be downloaded directly to NVMe instance store on first boot
# This approach is faster overall:
#   - AMI builds are faster (~20 minutes saved)
#   - AMI size is smaller
#   - Model downloads directly to high-speed NVMe storage (~5-10 min download + 3 min load)
#   - vs old approach: EBS pre-download in AMI + 55 min copy to NVMe + 3 min load
# See user_data.sh for NVMe setup and automatic model downloading

# open-webui deps
echo "Installing Open WebUI dependencies..."
apt-get -y -qq install build-essential libssl-dev zlib1g-dev \
        libbz2-dev libreadline-dev libsqlite3-dev curl git \
        libncursesw5-dev xz-utils tk-dev libxml2-dev \
        libxmlsec1-dev libffi-dev liblzma-dev > /dev/null

# ffmpeg: Open WebUI runs `ffprobe` and `ffmpeg` to check and convert audio for speech to text.
# Ubuntu's ffmpeg 6.1 and its codec libraries are in universe, where security fixes ship only with
# Ubuntu Pro, so the AMI scan blocks on them. Install a static FFmpeg release build (LGPL, links
# only glibc) from BtbN/FFmpeg-Builds instead, pinned by sha256. BtbN keeps month-end autobuilds;
# pin one of those and bump it with Open WebUI.
FFMPEG_BUILD_TAG=autobuild-2026-12-31-12-43
FFMPEG_BUILD=ffmpeg-n9.1-70-g8012bd6348-linux64-lgpl-9.1
FFMPEG_SHA256=e5352dc8a9e09b6e5e5adba8b656b1e96ccfab76bfb95d978a476eb55faa17e1
echo "Installing static FFmpeg $FFMPEG_BUILD..."
FFMPEG_TMP=$(mktemp -d)
curl -sSfL -o "$FFMPEG_TMP/ffmpeg.tar.xz" "https://github.com/BtbN/FFmpeg-Builds/releases/download/$FFMPEG_BUILD_TAG/$FFMPEG_BUILD.tar.xz" \
    && echo "$FFMPEG_SHA256  $FFMPEG_TMP/ffmpeg.tar.xz" | sha256sum -c --quiet \
    && tar -xJf "$FFMPEG_TMP/ffmpeg.tar.xz" -C "$FFMPEG_TMP" \
    && install -m 755 "$FFMPEG_TMP/$FFMPEG_BUILD/bin/ffmpeg" "$FFMPEG_TMP/$FFMPEG_BUILD/bin/ffprobe" /usr/local/bin/ \
    && install -D -m 644 "$FFMPEG_TMP/$FFMPEG_BUILD/LICENSE.txt" /usr/local/share/doc/ffmpeg/LICENSE.txt \
    && /usr/local/bin/ffmpeg -nostdin -v error -f lavfi -i sine=d=1 -c:a aac -f mp4 "$FFMPEG_TMP/t.m4a" \
    && /usr/local/bin/ffprobe -v error -show_streams -of json "$FFMPEG_TMP/t.m4a" | grep -q '"codec_tag_string": "mp4a"' \
    && /usr/local/bin/ffmpeg -nostdin -v error -i "$FFMPEG_TMP/t.m4a" -vn -ar 16000 -ac 1 -b:a 32k -f mp3 "$FFMPEG_TMP/t.mp3" \
    || { echo "ERROR: static FFmpeg install failed"; exit 1; }
rm -rf "$FFMPEG_TMP"
echo "ffmpeg: $(/usr/local/bin/ffmpeg -hide_banner -version | head -1)"

# Open WebUI. torch is pinned to vLLM's version, whose CUDA runtime (13.0) matches the 580
# driver; left alone, pip picks the newest torch, built for a newer CUDA than the driver.
TORCH_VERSION=$(/opt/vllm-venv/bin/python -c 'import importlib.metadata as m; print(m.version("torch"))')
echo "Installing Open WebUI $OPEN_WEBUI_VERSION (torch $TORCH_VERSION) in /opt/open-webui-venv..."
python3 -m venv /opt/open-webui-venv
/opt/open-webui-venv/bin/pip install --quiet --upgrade pip
/opt/open-webui-venv/bin/pip install --quiet open-webui==$OPEN_WEBUI_VERSION "torch==$TORCH_VERSION" \
    || { echo "ERROR: Open WebUI install failed"; exit 1; }
# Open WebUI pins exact versions. These replace pinned versions that have fixed CVEs (AMI scan
# REVIEW findings); datasets 4.0.0 caps fsspec below the fixed release. Drop an entry once
# Open WebUI's own pin reaches it. pip check may then report only these packages.
OPEN_WEBUI_OVERRIDES="cryptography==51.0.1 pyarrow==27.0.0 transformers==5.27.1 pypdf==7.4.2 datasets==5.2.0 fsspec==2026.9.0"
/opt/open-webui-venv/bin/pip install --quiet $OPEN_WEBUI_OVERRIDES "torch==$TORCH_VERSION" 2>&1 \
    | grep -v -e "dependency resolver does not currently take into account" -e "^open-webui $OPEN_WEBUI_VERSION requires "
[ "${PIPESTATUS[0]}" -eq 0 ] || { echo "ERROR: Open WebUI package overrides failed"; exit 1; }
OVERRIDE_NAMES=$(for o in $OPEN_WEBUI_OVERRIDES; do echo "${o%%==*}"; done | paste -sd'|')
PIP_CHECK=$(/opt/open-webui-venv/bin/pip check 2>&1)
UNEXPECTED=$(grep -v -E "^open-webui $OPEN_WEBUI_VERSION has requirement ($OVERRIDE_NAMES)==" <<< "$PIP_CHECK" | grep -v '^No broken requirements found')
if [ -n "$UNEXPECTED" ]; then
    echo "ERROR: Open WebUI venv has conflicting requirements:"; echo "$UNEXPECTED"; exit 1
fi
/opt/open-webui-venv/bin/python -c 'import open_webui, pypdf, transformers, sentence_transformers, datasets' \
    || { echo "ERROR: Open WebUI venv imports failed"; exit 1; }

# nginx
echo "Installing nginx..."
apt-get install -y -qq nginx > /dev/null
# Site config; user data fills in the hostname, creates the self-signed cert and enables the site.
cat <<'EOF' > /etc/nginx/sites-available/openwebui
server {
    listen 443 ssl http2;
    server_name HOSTNAME_PLACEHOLDER;

    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!MEDIUM:!LOW:!aNULL:!NULL:!SHA;
    ssl_prefer_server_ciphers on;
    ssl_session_cache shared:SSL:10m;
    ssl_session_tickets off;

    ssl_certificate     /etc/ssl/certs/nginx-selfsigned.crt;
    ssl_certificate_key /etc/ssl/private/nginx-selfsigned.key;

    location /elb-check {
        access_log off;
        return 200 'ok';
        add_header Content-Type text/plain;
    }

    # Proxy to 127.0.0.1:8080
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        # Open WebUI 0.14.2+ uses the scheme for Secure cookies and browser session binding
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_hide_header X-Content-Type-Options;
        add_header X-Content-Type-Options nosniff always;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
EOF

# Verify AWS CLI is installed and accessible
if ! command -v aws &> /dev/null; then
    echo "AWS CLI not found in PATH, installing..."
    cd /tmp
    curl -sS https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o awscliv2.zip
    unzip -q -o awscliv2.zip
    ./aws/install --update > /dev/null
    cd -
fi
echo "AWS CLI version: $(aws --version)"

# Verify CFN tools are installed
if ! command -v cfn-signal &> /dev/null; then
    echo "CFN tools not found, installing..."
    pip install --quiet --break-system-packages https://s3.amazonaws.com/cloudformation-examples/aws-cfn-bootstrap-py3-latest.tar.gz
fi
echo "CFN tools installed: $(which cfn-signal)"

# Build-time tools from universe whose security fixes ship only with Ubuntu Pro, so the AMI scan
# blocks on them, and nothing uses them at runtime: system pip and wheel (cfn-bootstrap is already
# installed; the venv has its own pip from PyPI), the venv module's bundled wheels (the venv
# exists), and collectd's optional mqtt/mongodb/grpc libraries (those plugins aren't used; apt's
# autoremove keeps libgrpc29t64, so it is named).
# python3-dev stays: vLLM and Triton compile against Python.h at runtime.
export DEBIAN_FRONTEND=noninteractive
apt-get -y -qq install python3-dev > /dev/null || { echo "ERROR: python3-dev install failed"; exit 1; }
apt-get -y -qq purge python3-pip python3-wheel python3-pip-whl python3-setuptools-whl \
    python3-venv python3.12-venv libmosquitto1 libmongoc-1.0-0t64 libbson-1.0-0t64 'libgrpc++1.51t64' libgrpc29t64 > /dev/null \
    || { echo "ERROR: purging unused universe packages failed"; exit 1; }
apt-get -y -qq autoremove --purge > /dev/null
for p in ffmpeg libavcodec60 python3-pip python3-wheel python3-pip-whl libmosquitto1 libmongoc-1.0-0t64 'libgrpc++1.51t64' libgrpc29t64; do
    if dpkg-query -W -f='${db:Status-Abbrev}' "$p" 2>/dev/null | grep -q '^ii'; then
        echo "ERROR: $p is still installed"; exit 1
    fi
done
for f in /usr/include/python3.12/Python.h /opt/open-webui-venv/bin/pip /opt/vllm-venv/bin/vllm /usr/local/bin/cfn-signal; do
    [ -e "$f" ] || { echo "ERROR: $f is missing after the purge"; exit 1; }
done

# post install steps
echo "Downloading postinstall script..."
curl -sS -O "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_POSTINSTALL"
chmod +x "$SCRIPT_POSTINSTALL"
./"$SCRIPT_POSTINSTALL"
POSTINSTALL_EXIT_CODE=$?
rm $SCRIPT_POSTINSTALL
if [ $POSTINSTALL_EXIT_CODE -ne 0 ]; then
    echo "ERROR: Postinstall script exited with code $POSTINSTALL_EXIT_CODE"
    exit 1
fi

# The postinstall purges every kernel except the newest linux-image-*-aws, which is the one the
# AMI boots. Fail the build unless that kernel has an nvidia module from the same driver release as
# the userspace libraries (a mismatch makes nvidia-smi and CUDA fail at boot), the driver is the
# precompiled one rather than DKMS, and a later apt upgrade would not swap any driver package.
BOOT_KERNEL=$(dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' 'linux-image-[0-9]*-aws' 2>/dev/null \
    | awk '$1=="ii" {print $2}' | sed -E 's/^linux-image-//' | sort -V | tail -1)
if [ -z "$BOOT_KERNEL" ]; then
    echo "ERROR: no installed linux-image-*-aws kernel found"
    exit 1
fi
MODULE_VERSION=$(modinfo -k "$BOOT_KERNEL" -F version nvidia 2>/dev/null)
USERSPACE_VERSION=$(dpkg-query -W -f='${Version}' libnvidia-compute-580 2>/dev/null | sed 's/-.*//')
echo "AMI boot kernel: $BOOT_KERNEL; nvidia module: ${MODULE_VERSION:-none}; libnvidia-compute-580: ${USERSPACE_VERSION:-none}"
if [ -z "$MODULE_VERSION" ] || [ "$MODULE_VERSION" != "$USERSPACE_VERSION" ]; then
    echo "ERROR: nvidia kernel module for $BOOT_KERNEL does not match the userspace driver"
    exit 1
fi
if dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' 'nvidia-dkms-*' 2>/dev/null | grep -q '^ii'; then
    echo "ERROR: a DKMS NVIDIA driver is installed; expected Ubuntu's precompiled modules"
    exit 1
fi
if apt-get -s dist-upgrade | grep -E '^(Inst|Remv) ((lib)?nvidia-|linux-modules-nvidia-)'; then
    echo "ERROR: apt would change NVIDIA driver packages after the build"
    exit 1
fi
ls /boot/vmlinuz-*
