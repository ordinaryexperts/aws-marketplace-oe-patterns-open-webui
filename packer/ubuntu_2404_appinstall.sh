SCRIPT_VERSION=1.12.0
SCRIPT_PREINSTALL=ubuntu_2204_2404_preinstall.sh
SCRIPT_POSTINSTALL=ubuntu_2204_2404_postinstall.sh
OPEN_WEBUI_VERSION=0.14.0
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
# vLLM's built-in default, plus one change: the vllm.entrypoints.utils logger is raised to
# WARNING. At INFO that logger prints every non-default CLI argument at startup
# ("non-default args: {...}"), including the values of --api-key and --hf-token, into
# /var/log/vllm.log, which is shipped to CloudWatch Logs. It logs nothing else at INFO. The
# CloudWatch agent config above also drops that line from vllm.log, in case a future vLLM moves
# it to another logger.
mkdir -p /etc/vllm
cat <<'EOF' > /etc/vllm/logging.json
{
  "version": 1,
  "disable_existing_loggers": false,
  "formatters": {
    "vllm": {
      "class": "vllm.logging_utils.NewLineFormatter",
      "datefmt": "%m-%d %H:%M:%S",
      "format": "%(levelname)s %(asctime)s [%(fileinfo)s:%(lineno)d] %(message)s"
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
    "vllm.entrypoints.utils": {
      "level": "WARNING"
    }
  }
}
EOF
chmod 644 /etc/vllm/logging.json

cat <<'EOF' > /etc/systemd/system/vllm.service
[Unit]
Description=vLLM
After=network.target

[Service]
Type=simple
ExecStart=/root/start-vllm.sh
KillSignal=SIGTERM
KillMode=mixed
Restart=always
RestartSec=3
StandardOutput=append:/var/log/vllm.log
StandardError=append:/var/log/vllm.log
Environment="PATH=/opt/open-webui-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="VLLM_LOGGING_CONFIG_PATH=/etc/vllm/logging.json"
EnvironmentFile=-/root/vllm.env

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
ExecStart=/root/start-open-webui.sh
KillSignal=SIGTERM
KillMode=mixed
Restart=always
RestartSec=3
StandardOutput=append:/var/log/open-webui.log
StandardError=append:/var/log/open-webui.log
Environment="PATH=/opt/open-webui-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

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

# Python virtual environment (using system Python 3.12 from Ubuntu 24.04)
echo "Installing python3-venv package..."
apt-get install -y -qq python3-venv > /dev/null
echo "Setting up Python virtual environment..."
python3 --version  # Should be 3.12.x on Ubuntu 24.04
python3 -m venv /opt/open-webui-venv
echo "Installing Python packages (flashinfer, vllm, huggingface_hub)..."
/opt/open-webui-venv/bin/pip install --quiet --upgrade pip
/opt/open-webui-venv/bin/pip install --quiet huggingface_hub
/opt/open-webui-venv/bin/pip install --quiet flashinfer-python
/opt/open-webui-venv/bin/pip install --quiet vllm==0.20.0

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
        libxmlsec1-dev libffi-dev liblzma-dev ffmpeg > /dev/null

echo "Installing Open WebUI $OPEN_WEBUI_VERSION..."
/opt/open-webui-venv/bin/pip install --quiet open-webui==$OPEN_WEBUI_VERSION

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
