#!/bin/bash

# decrypted secrets: root-only
mkdir -p /opt/oe/patterns
chmod 700 /opt/oe/patterns

SECRET_NAME=$(aws secretsmanager describe-secret --secret-id ${SecretArn} --region ${AWS::Region} | jq -r .Name)
(
    umask 077
    aws ssm get-parameter \
        --name "/aws/reference/secretsmanager/$SECRET_NAME" \
        --with-decryption \
        --query Parameter.Value \
        --region ${AWS::Region} \
    | jq -r . > /opt/oe/patterns/secrets.json
)
chmod 600 /opt/oe/patterns/secrets.json

WEBUI_SECRET_KEY=$(cat /opt/oe/patterns/secrets.json | jq -r .WEBUI_SECRET_KEY)

# nginx
openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
  -keyout /etc/ssl/private/nginx-selfsigned.key \
  -out /etc/ssl/certs/nginx-selfsigned.crt \
  -subj '/CN=localhost'

sed -i 's|HOSTNAME_PLACEHOLDER|${Hostname}|' /etc/nginx/sites-available/openwebui

rm /etc/nginx/sites-enabled/default
ln -s /etc/nginx/sites-available/openwebui /etc/nginx/sites-enabled/openwebui
service nginx stop
service nginx start

# NVMe instance store (nvme1n1; nvme0n1 is root) for the Hugging Face model cache
echo "Setting up NVMe instance store for model caching..."
NVME_DEVICE="/dev/nvme1n1"

if [ -b "$NVME_DEVICE" ]; then
    echo "Found NVMe instance store: $NVME_DEVICE"

    # Format the device (this is ephemeral storage, safe to format on each boot)
    mkfs.ext4 -F "$NVME_DEVICE"

    # Create mount point and mount
    mkdir -p /mnt/instance-store
    mount "$NVME_DEVICE" /mnt/instance-store
    chmod 777 /mnt/instance-store

    # Create Hugging Face cache directory on instance store
    mkdir -p /mnt/instance-store/huggingface
    chmod 777 /mnt/instance-store/huggingface

    # Create symlink from default cache location to instance store
    # This ensures all Hugging Face downloads go directly to NVMe
    mkdir -p /root/.cache
    ln -s /mnt/instance-store/huggingface /root/.cache/huggingface

    echo "NVMe instance store configured at /mnt/instance-store"
    echo "Hugging Face cache will use: /root/.cache/huggingface -> /mnt/instance-store/huggingface"
else
    echo "WARNING: No NVMe instance store found at $NVME_DEVICE"
    echo "Model will be downloaded to EBS (slower performance)"
    mkdir -p /root/.cache/huggingface
fi

# VLLM

# custom vllm config: extra CLI args from SSM. They can hold secrets and this output is
# shipped to CloudWatch Logs, so log only the word count, never the values.
CUSTOM_VLLM_ARGS=""
if [[ "${CustomVllmConfigParameterArn}" != "" ]]; then
    echo "Fetching custom vLLM config from ${CustomVllmConfigParameterArn}..."
    if CUSTOM_VLLM_ARGS=$(aws ssm get-parameter --region ${AWS::Region} --name "${CustomVllmConfigParameterArn}" --with-decryption --output text --query Parameter.Value); then
        echo "Custom vLLM args applied: $(wc -w <<< "$CUSTOM_VLLM_ARGS") words (values are not logged)"
    else
        CUSTOM_VLLM_ARGS=""
        echo "ERROR: could not read custom vLLM config from ${CustomVllmConfigParameterArn}; starting vLLM without custom args"
    fi
fi

# Hugging Face token (private or gated models). Fetched from SSM at boot and written to a
# root-only env file that only the vllm systemd unit reads. Never echoed to logs.
# Do not enable `set -x` anywhere in this script: it would trace the token into cloud-init-output.log.
rm -f /root/vllm.env
if [[ "${HfTokenParameterArn}" != "" ]]; then
    echo "Fetching Hugging Face token from ${HfTokenParameterArn}..."
    if HF_TOKEN_VALUE=$(aws ssm get-parameter --region ${AWS::Region} --name "${HfTokenParameterArn}" --with-decryption --output text --query Parameter.Value) \
       && [[ -n "$HF_TOKEN_VALUE" ]]; then
        ( umask 077; printf 'HF_TOKEN=%s\n' "$HF_TOKEN_VALUE" > /root/vllm.env )
        echo "Hugging Face token configured for vLLM"
    else
        echo "ERROR: could not read a Hugging Face token from ${HfTokenParameterArn} (the parameter must exist in ${AWS::Region}; a SecureString encrypted with a customer-managed KMS key needs kms:Decrypt on the instance role)"
    fi
    unset HF_TOKEN_VALUE
fi

# Default tool-call parser per model family (README: Built-in vLLM defaults). No parser for
# microsoft/phi-4 or GLM-4-0414. Custom vLLM args are appended last, so they override these.
case "${ModelName}" in
    Qwen/*|*[Qq]wen3*|nvidia/OpenReasoning-Nemotron-*)
        TOOL_CALL_ARGS="--enable-auto-tool-choice --tool-call-parser hermes"
        ;;
    microsoft/Phi-4-mini-*)
        TOOL_CALL_ARGS="--enable-auto-tool-choice --tool-call-parser phi4_mini_json"
        ;;
    openai/gpt-oss-*)
        TOOL_CALL_ARGS="--enable-auto-tool-choice --tool-call-parser gpt_oss"
        ;;
    *)
        TOOL_CALL_ARGS=""
        ;;
esac
echo "Default tool-call args for ${ModelName}: $TOOL_CALL_ARGS"

# Context length + fp8 KV cache (agentic clients send 10-15K-token prompts); phi-4 maxes at 16K.
case "${ModelName}" in
    microsoft/phi-4)
        DEFAULT_MAX_MODEL_LEN_ARGS="--max-model-len 16384 --kv-cache-dtype fp8"
        ;;
    *)
        DEFAULT_MAX_MODEL_LEN_ARGS="--max-model-len 32768 --kv-cache-dtype fp8"
        ;;
esac
echo "Default max-model-len args for ${ModelName}: $DEFAULT_MAX_MODEL_LEN_ARGS"

install -m 700 /dev/null /root/start-vllm.sh
cat <<EOF > /root/start-vllm.sh
#!/bin/bash

# Activate the Python virtual environment
source /opt/open-webui-venv/bin/activate || { echo "Failed to activate venv '/opt/open-webui-venv'"; exit 1; }

# Ensure vllm is installed
if ! command -v vllm &> /dev/null; then
    echo "vllm not found. Make sure it is installed in the venv."
    exit 1
fi

# First start downloads the model to /root/.cache/huggingface (NVMe), then loads it.
vllm serve ${ModelName} --gpu-memory-utilization 0.95 $TOOL_CALL_ARGS $DEFAULT_MAX_MODEL_LEN_ARGS $CUSTOM_VLLM_ARGS
EOF

systemctl enable vllm.service
systemctl start vllm.service

# Open WebUI

install -m 700 /dev/null /root/start-open-webui.sh
cat <<EOF > /root/start-open-webui.sh
#!/bin/bash

# Activate the Python virtual environment
source /opt/open-webui-venv/bin/activate || { echo "Failed to activate venv '/opt/open-webui-venv'"; exit 1; }

# Ensure open-webui is installed
if ! command -v open-webui &> /dev/null; then
    echo "open-webui not found. Make sure it is installed in the venv."
    exit 1
fi

# Set up environment variables
export DATA_DIR=/data
export WEBUI_SECRET_KEY=$WEBUI_SECRET_KEY
export OPENAI_API_BASE_URL=http://127.0.0.1:8000/v1
export ENABLE_SIGNUP=true

# CORS security configuration - restrict to our domain only
export CORS_ALLOW_ORIGIN=https://${Hostname}
export WEBUI_URL=https://${Hostname}

# Fetch and apply custom environment variables from SSM Parameter Store
# Note: --region is required because systemd context does not auto-detect region from IMDS reliably.
# Wrapping in `timeout 30` so a slow IMDS or transient SSM error cannot hang service startup indefinitely.
if [[ "${CustomOpenWebuiConfigParameterArn}" != "" ]]; then
  echo "Fetching custom Open WebUI config from ${CustomOpenWebuiConfigParameterArn}..."
  CUSTOM_OPENWEBUI_ENV=\$(timeout 30 aws ssm get-parameter --region ${AWS::Region} --name "${CustomOpenWebuiConfigParameterArn}" --with-decryption --output text --query Parameter.Value)
  rc=\$?
  if [[ \$rc -eq 0 && -n "\$CUSTOM_OPENWEBUI_ENV" ]]; then
    echo "Applying custom Open WebUI configuration..."
    while IFS= read -r line; do
      # Skip empty lines and comments
      if [[ -n "\$line" && ! "\$line" =~ ^[[:space:]]*# ]]; then
        # Extract variable name for logging (before = sign)
        var_name=\$(echo "\$line" | cut -d'=' -f1)
        echo "  Setting environment variable: \$var_name"
        export "\$line"
      fi
    done <<< "\$CUSTOM_OPENWEBUI_ENV"
    echo "Custom Open WebUI configuration applied successfully"
  else
    echo "No custom Open WebUI config applied (rc=\$rc)"
  fi
else
  echo "No custom Open WebUI config parameter ARN provided"
fi

# Start Open WebUI
open-webui serve
EOF

systemctl enable open-webui.service
systemctl start open-webui.service
success=$?

HOST_ENTRY="${Hostname}"
# this is needed if service isn't publicly available
if ! grep -q "127.0.0.1.*$HOST_ENTRY" /etc/hosts; then
    sed -i "/127.0.0.1/s/$/ $HOST_ENTRY/" /etc/hosts
fi

URL="https://${Hostname}"
TIMEOUT=10
MAX_RETRIES=60

# Only attempt wget if the service start was successful
if [ $success -eq 0 ]; then
    for ((i=1; i<=MAX_RETRIES; i++)); do
        wget --no-check-certificate --timeout=$TIMEOUT --tries=1 --spider "$URL" >/dev/null 2>&1
        if [ $? -eq 0 ]; then
            echo "Successfully reached $URL"
            success=0  # Indicate success
            break
        fi
        echo "Attempt $i/$MAX_RETRIES to reach $URL failed...retrying in $TIMEOUT seconds..."
        sleep $TIMEOUT
    done

    if [ $i -gt $MAX_RETRIES ]; then
        echo "Failed to reach $URL after $MAX_RETRIES attempts."
        success=1  # Indicate failure
    fi
else
    echo "Service failed to start. Skipping URL checks."
    success=1  # Indicate failure
fi

# Wait for vLLM before signaling CloudFormation. /health needs no API key (/v1/* does).
echo "Waiting for vLLM model loading to complete (this may take 60+ minutes)..."
URL="http://127.0.0.1:8000/health"
TIMEOUT=10
MAX_RETRIES=360

# Only attempt wget if the Open WebUI service start was successful
if [ $success -eq 0 ]; then
    for ((i=1; i<=MAX_RETRIES; i++)); do
        wget --no-check-certificate --timeout=$TIMEOUT --tries=1 "$URL" >/dev/null 2>&1
        if [ $? -eq 0 ]; then
            echo "Successfully reached $URL - vLLM is ready!"
            success=0  # Indicate success
            break
        fi
        echo "Attempt $i/$MAX_RETRIES to reach $URL failed...retrying in $TIMEOUT seconds..."
        sleep $TIMEOUT
    done

    if [ $i -gt $MAX_RETRIES ]; then
        echo "Failed to reach $URL after $MAX_RETRIES attempts - vLLM failed to load"
        success=1  # Indicate failure
    fi
else
    echo "Skipping vLLM checks since Open WebUI failed to start."
    success=1  # Indicate failure
fi

# Signal CloudFormation after vLLM is ready
echo "Signaling CloudFormation with status (success=$success)"
cfn-signal --exit-code $success --stack ${AWS::StackName} --resource Asg --region ${AWS::Region}
