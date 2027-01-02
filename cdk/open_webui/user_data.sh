#!/bin/bash

# decrypted secrets: root-only
mkdir -p /opt/oe/patterns
chmod 700 /opt/oe/patterns

# read_secret ARN: print the secret's JSON (never log it)
read_secret() {
    aws ssm get-parameter \
        --name "/aws/reference/secretsmanager/$(aws secretsmanager describe-secret --secret-id "$1" --region ${AWS::Region} | jq -r .Name)" \
        --with-decryption \
        --query Parameter.Value \
        --region ${AWS::Region} \
    | jq -r .
}
( umask 077; read_secret "${SecretArn}" > /opt/oe/patterns/secrets.json )
chmod 600 /opt/oe/patterns/secrets.json

# Admin account: Open WebUI creates it from this at start, only while it has no users.
# No password -> start-open-webui.sh refuses to start, so no visitor can claim the first account.
( umask 077; read_secret "${AdminSecretArn}" \
    | jq --arg e "admin@${HostedZoneName}" '{email: (.email // $e), password: (.password // "")}' > /opt/oe/patterns/admin.json )
chmod 600 /opt/oe/patterns/admin.json

# vLLM API key: the units' ExecStartPre reads this SSM parameter at each start (oe-vllm-api-key)
echo "${VllmApiKeyParameterArn}" > /etc/oe/vllm-api-key-parameter-arn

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

# NVMe instance store (nvme1n1; nvme0n1 is root, ephemeral: formatted each boot) for the Hugging Face model cache
mkdir -p /root/.cache
if [ -b /dev/nvme1n1 ]; then
    mkfs.ext4 -F /dev/nvme1n1
    mkdir -p /mnt/instance-store
    mount /dev/nvme1n1 /mnt/instance-store
    mkdir -p /mnt/instance-store/huggingface
    chmod 777 /mnt/instance-store /mnt/instance-store/huggingface
    ln -s /mnt/instance-store/huggingface /root/.cache/huggingface
    echo "Hugging Face cache: /root/.cache/huggingface -> NVMe instance store"
else
    echo "WARNING: no NVMe instance store at /dev/nvme1n1; the model is downloaded to EBS (slower)"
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

# Hugging Face token (gated models) -> root-only env file read only by vllm.service.
# Never echo it, and no `set -x` in this script: it would trace secrets into cloud-init-output.log.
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
# move a custom --api-key to /root/vllm.env, out of ps and start-vllm.sh
if [[ -n "$CUSTOM_VLLM_ARGS" ]] && A=$(/usr/local/sbin/oe-vllm-api-key split-args <<< "$CUSTOM_VLLM_ARGS"); then
    CUSTOM_VLLM_ARGS=$A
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

source /opt/open-webui-venv/bin/activate || { echo "Failed to activate venv '/opt/open-webui-venv'"; exit 1; }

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

source /opt/open-webui-venv/bin/activate || { echo "Failed to activate venv '/opt/open-webui-venv'"; exit 1; }

if ! command -v open-webui &> /dev/null; then
    echo "open-webui not found. Make sure it is installed in the venv."
    exit 1
fi

export DATA_DIR=/data
export WEBUI_SECRET_KEY=\$(jq -r .WEBUI_SECRET_KEY /opt/oe/patterns/secrets.json)
export OPENAI_API_BASE_URL=http://127.0.0.1:8000/v1
# Only while the database has no users (Open WebUI checks), Open WebUI creates this admin
# and turns sign-up off. Without a password, don't start: the first visitor would become admin.
export WEBUI_ADMIN_EMAIL=\$(jq -r .email /opt/oe/patterns/admin.json)
export WEBUI_ADMIN_PASSWORD=\$(jq -r .password /opt/oe/patterns/admin.json)
if [[ -z "\$WEBUI_ADMIN_PASSWORD" ]]; then
  echo "ERROR: no admin password in /opt/oe/patterns/admin.json (AdminSecretArn); not starting Open WebUI"
  exit 1
fi
export ENABLE_SIGNUP=false

# CORS security configuration - restrict to our domain only
export CORS_ALLOW_ORIGIN=https://${Hostname}
export WEBUI_URL=https://${Hostname}
# only nginx, on this host, may set X-Forwarded-*
export FORWARDED_ALLOW_IPS=127.0.0.1

# Fetch and apply custom environment variables from SSM Parameter Store
# --region: IMDS region detection is unreliable under systemd; timeout: SSM can't hang startup
if [[ "${CustomOpenWebuiConfigParameterArn}" != "" ]]; then
  echo "Fetching custom Open WebUI config from ${CustomOpenWebuiConfigParameterArn}..."
  CUSTOM_OPENWEBUI_ENV=\$(timeout 30 aws ssm get-parameter --region ${AWS::Region} --name "${CustomOpenWebuiConfigParameterArn}" --with-decryption --output text --query Parameter.Value)
  rc=\$?
  if [[ \$rc -eq 0 && -n "\$CUSTOM_OPENWEBUI_ENV" ]]; then
    echo "Applying custom Open WebUI configuration..."
    while IFS= read -r line; do
      if [[ -n "\$line" && ! "\$line" =~ ^[[:space:]]*# ]]; then
        # log the name only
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

open-webui serve --host 127.0.0.1
EOF

systemctl enable open-webui.service
systemctl start open-webui.service
success=$?

# this is needed if service isn't publicly available
grep -q "127.0.0.1.*${Hostname}" /etc/hosts || sed -i "/127.0.0.1/s/$/ ${Hostname}/" /etc/hosts

# wait_for URL TRIES: poll every 10 seconds
wait_for() {
    for ((i=1; i<=$2; i++)); do
        if wget --no-check-certificate --timeout=10 --tries=1 -q -O /dev/null "$1"; then
            echo "Reached $1"
            return 0
        fi
        echo "Attempt $i/$2 to reach $1 failed; retrying in 10 seconds"
        sleep 10
    done
    echo "Failed to reach $1 after $2 attempts"
    return 1
}

# Open WebUI up, with an admin (/api/config shows onboarding until a user exists), then vLLM
# (/health needs no API key; model download and load can take 60+ minutes)
if [ $success -eq 0 ] && wait_for "https://${Hostname}" 60; then
    if curl -s --max-time 10 http://127.0.0.1:8080/api/config | jq -e '.onboarding != true' >/dev/null; then
        echo "Open WebUI has an admin account"
        wait_for http://127.0.0.1:8000/health 360 || success=1
    else
        echo "ERROR: Open WebUI has no users (the admin account was not created); stopping it"
        systemctl stop open-webui.service
        success=1
    fi
else
    echo "ERROR: Open WebUI did not start"
    success=1
fi

echo "Signaling CloudFormation with status (success=$success)"
cfn-signal --exit-code $success --stack ${AWS::StackName} --resource Asg --region ${AWS::Region}
