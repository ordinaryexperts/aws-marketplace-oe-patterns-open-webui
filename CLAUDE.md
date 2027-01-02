# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an AWS Marketplace pattern that deploys Open WebUI with vLLM for running LLMs on AWS. The project consists of:

1. **Custom AMI** built with Packer (Ubuntu 24.04 with the NVIDIA 580 driver, CUDA 13.0, cuDNN, vLLM, and Open WebUI pre-installed)
2. **CDK Infrastructure** (Python) that synthesizes to CloudFormation templates
3. **GPU-accelerated inference** using NVIDIA GPUs (g6e instance family)

The infrastructure includes: VPC, Auto Scaling Group (EC2 with GPU), Application Load Balancer, Route53, ACM, and supporting services (IAM, CloudWatch, SSM).

## Upgrade Workflow

For upgrading the upstream Open WebUI / vLLM versions, follow the process in [aws-marketplace-utilities/UPGRADE.md](https://github.com/ordinaryexperts/aws-marketplace-utilities/blob/develop/UPGRADE.md).

## Development Environment

All development is done inside Docker containers via docker-compose to ensure consistency:

- `devenv` service: Main development environment with CDK, AWS CLI, Python, and all required tools
- `ami` service: Packer environment for building custom AMIs

**Never run CDK, Packer, or other build commands directly on the host.** Always use `make` targets which wrap docker-compose.

### Using AWS Profiles

The `~/.aws` directory is mounted into the container, so you can use AWS profiles directly:

```bash
AWS_PROFILE=oe-patterns-dev make deploy
```

Alternatively, you can export the profile:
```bash
export AWS_PROFILE=oe-patterns-dev
make deploy
```

## Common Commands

### Build and Setup
- `make build` - Build the devenv Docker image
- `make rebuild` - Rebuild devenv without cache
- `make bash` - Start an interactive bash session in devenv container

### CDK Operations
- `make synth` - Synthesize CloudFormation template
- `make synth-to-file` - Synthesize template and save to `dist/template.yaml`
- `make diff` - Show differences between deployed stack and current code
- `make deploy` - Deploy the stack to AWS (dev environment with hardcoded parameters)
- `make destroy` - Destroy the deployed stack
- `make cdk-bootstrap` - Bootstrap CDK in the AWS account

### Testing
- `make test-unit` - Run the unit tests (`cdk/tests/unit`: stack, user data, packer script)
- `make lint` - Run linting checks

### AMI Building
- `make ami-ec2-build TEMPLATE_VERSION=<version>` - Build AMI with Packer
- `make ami-ec2-copy AMI_ID=<id>` - Copy AMI to other regions
- `make ami-docker-bash` - Interactive bash session in AMI container

### Cleanup
- `make clean` - Clean up test resources
- `make clean-snapshots-tcat` - Clean up taskcat snapshots
- `make clean-logs-tcat` - Clean up taskcat logs
- `make clean-buckets-tcat` - Clean up taskcat S3 buckets

## Architecture

### CDK Stack Structure

The main CDK stack (`cdk/open_webui/open_webui_stack.py`) is composed using reusable constructs from the `oe-patterns-cdk-common` library. Key components:

1. **Vpc** - Creates VPC or uses existing one via parameters
2. **Dns** - Route53 hosted zone integration (parameter-driven)
3. **Alb** - Application Load Balancer with ACM certificate
4. **Asg** - Auto Scaling Group with custom AMI, configured as singleton (single instance)

### AMI Configuration

The AMI is built via Packer (`packer/ami.json`) using `packer/ubuntu_2204_appinstall.sh`. It pre-installs:
- CUDA 12.8.1 with NVIDIA driver 570.124.06
- cuDNN 9.8.0
- Miniconda with Python 3.11 environment
- vLLM (for GPU-accelerated LLM inference)
- Open WebUI (web interface for LLM interaction)
- nginx as reverse proxy with self-signed SSL
- CloudWatch agent
- AWS Systems Manager agent

The AMI ID is hardcoded in `cdk/open_webui/open_webui_stack.py` as the `AMI_ID` constant and must be updated when building new AMIs.

### User Data

EC2 instances run `cdk/open_webui/user_data.sh` on boot, which:
- Configures CloudWatch Logs
- Generates self-signed SSL certificate for nginx
- Configures nginx to proxy HTTPS traffic to Open WebUI on port 8080
- Creates and starts systemd services for vLLM and Open WebUI
- Retrieves optional custom configuration from SSM Parameter Store
- Waits for services to be ready before signaling CloudFormation success

### Parameter-Driven Design

The stack uses CloudFormation parameters extensively (see `CfnParameter` calls in `open_webui_stack.py`). Key parameters:
- `Model` - The LLM to load from dropdown of tested open-source models:
  - **General purpose**: Qwen/Qwen3-8B (default), microsoft/phi-4 (14B), openai/gpt-oss-20b, zai-org/GLM-4-9B-0414 (9B)
  - **Coding**: Qwen/Qwen3-Coder-30B-A3B-Instruct (MoE 30B/3B-active)
  - **Reasoning models**: microsoft/Phi-4-mini-reasoning (3.8B), nvidia/OpenReasoning-Nemotron-32B
  - Note: g6e.xlarge–16xlarge are all single-GPU (one 48 GB L40S); 32B dense models need a multi-GPU instance plus `--tensor-parallel-size`, which user_data does not yet set
- `ModelOverride` - Custom model name in Hugging Face format to override the dropdown
- `CustomOpenWebuiConfigParameterArn` - Optional SSM Parameter ARN for custom Open WebUI config
- `CustomVllmConfigParameterArn` - Optional SSM Parameter ARN for custom vLLM config
- `HfTokenParameterArn` - Optional SSM SecureString Parameter ARN holding a Hugging Face access token, for private/gated models (e.g. `meta-llama/*`, `google/gemma-*`); read at boot into a root-only env file consumed only by the vLLM systemd unit
- `VllmApiKeyParameterArn` - Optional SSM SecureString Parameter ARN holding a vLLM API key; read by `oe-vllm-api-key` (AMI) as `ExecStartPre` of both units at every start into root-only env files in `/run/oe-patterns`
- `DnsHostname` / `DnsRoute53HostedZoneName` - DNS configuration
- `AlbCertificateArn` - ACM certificate for HTTPS
- `AlbIngressCidr` - IP ranges allowed to access the site
- `AsgInstanceType` - GPU instance type (g6e.xlarge, g6e.2xlarge, etc.)
- `AsgAmiId` - AMI ID to use for EC2 instances
- `AsgReprovisionString` - Forces ASG instance replacement when changed

### Instance Types

This stack is designed for GPU instances in the g6e family:
- g6e.xlarge (24 GB GPU memory)
- g6e.2xlarge (48 GB GPU memory)
- g6e.4xlarge (96 GB GPU memory)
- g6e.8xlarge (192 GB GPU memory)
- g6e.16xlarge (384 GB GPU memory)

The instance type determines which models can be loaded. Larger models require more GPU memory.

## Important Patterns

### Version Management
Template version is determined by:
1. `TEMPLATE_VERSION` environment variable (if set)
2. `git describe` output (in git repos)
3. Falls back to "CICD" in CI environments

### Data Persistence
Open WebUI data is stored on a separate EBS volume (mounted at `/data`) that persists across instance replacements. This is managed by the `Asg` construct with `use_data_volume=True`.

### Service Architecture
Two systemd services run on each instance:
1. **vllm.service** - Runs vLLM server on port 8000, loading the specified model
2. **open-webui.service** - Runs Open WebUI on port 8080, configured to use vLLM as the OpenAI API backend

nginx proxies HTTPS traffic from the ALB to Open WebUI.

### Singleton Pattern
The ASG is configured as a singleton (`singleton=True`), meaning it maintains exactly one instance. This simplifies the architecture but means the service is not highly available during instance replacements.

### Two Python venvs
vLLM is in `/opt/vllm-venv` (`vllm.service` PATH, `start-vllm.sh`) and Open WebUI in `/opt/open-webui-venv`. Open WebUI pins exact versions of packages vLLM also needs (fastapi, transformers, ...), so in one venv pip left one of them broken. The Open WebUI venv's torch is pinned to the vLLM venv's torch (CUDA 13.0 runtime, matching the 580 driver). `OPEN_WEBUI_OVERRIDES` in the packer script installs newer versions of some Open WebUI pins that have fixed CVEs; `pip check` may report only those. Drop an override once Open WebUI's pin reaches it. The vLLM PyPI wheel from 0.35 is built with CUDA 13.2 and runs on torch's 13.0 runtime and the 580 driver through CUDA minor version compatibility; the build loads vLLM's kernels to catch a mismatch.

### Tool-Call Parser Matching
The `case` statement in `user_data.sh` that selects vLLM's `--tool-call-parser` matches `Qwen/*` as well as any model name containing `qwen3` (pattern `*[Qq]wen3*`), so a fine-tuned model like `org/my-qwen3-8b` supplied via `ModelOverride` still gets the `hermes` parser. vLLM refuses to start with an unknown parser name; gpt-oss's parser is `openai` (1.1.0 to 1.4.0 passed `gpt_oss`, which vLLM never had).

### Conditional SSM-Read IAM Policies
The four conditional IAM policies that let the instance role read optional SSM parameters (`CustomOpenWebuiConfigParameterArn`, `CustomVllmConfigParameterArn`, `HfTokenParameterArn`, `VllmApiKeyParameterArn`) are passed into the `Asg` construct via `additional_iam_role_policies` as `Fn.condition_if(...)` (`Fn::If`) entries, rather than applied afterward as positional `Policies.N` property overrides on the synthesized role.

### User Data Size Limit
EC2 rejects user data over 16384 bytes, counted after CloudFormation substitutes the parameters, and the cdk-common Asg prepends its own scripts. Static files (systemd units, logrotate configs, the nginx site with `HOSTNAME_PLACEHOLDER`, `/etc/vllm/logging.json`) belong in the packer script, not `user_data.sh`. `test_rendered_user_data_fits_ec2_limit_with_long_inputs` keeps 1 KB of headroom with long inputs.

### NVIDIA Driver Comes From Ubuntu
The AMI installs the NVIDIA driver from Ubuntu's archive (`linux-modules-nvidia-580-open-aws`, `nvidia-headless-no-dkms-580-open`, `nvidia-utils-580`): precompiled modules that track the `linux-aws` kernel. It installs only `cuda-toolkit-13-0` from NVIDIA's local installer, never the `cuda` metapackage, which pulls NVIDIA's DKMS driver; 580.95.05 doesn't compile on the 7.0 kernel. `/etc/apt/preferences.d/nvidia-driver-from-ubuntu` pins NVIDIA's same-named driver packages to -1. The end of the packer script fails the build if the boot kernel's module version differs from `libnvidia-compute-580`.

### Secrets Never Reach Logs
`cloud-init-output.log`, `/var/log/vllm.log` and the other agent-shipped files go to CloudWatch Logs, so never print secret values in user data (no `set -x`; custom vLLM args are logged only as a word count). vLLM's startup `non-default args: {...}` dump (logger `vllm.entrypoints.common.startup` since vLLM 0.33; it has moved before) is turned off by `/etc/vllm/logging.json` (baked into the AMI; `VLLM_LOGGING_CONFIG_PATH` in `vllm.service`), and the CloudWatch agent config in the packer script also excludes that line from `vllm.log`. Re-check both when bumping vLLM. Secret files (`/opt/oe/patterns/secrets.json`, `/root/vllm.env`, `/run/oe-patterns/*.env`) are root-only, and `/root/start-*.sh` are root-only too.

### vLLM API Key Path
No secret value goes on a command line, into a start script or unit file, or into user data. The vLLM API key (`VllmApiKeyParameterArn`) is fetched by `/usr/local/sbin/oe-vllm-api-key write VAR FILE`, the `ExecStartPre` of `vllm.service` (fails closed) and `open-webui.service` (`-` prefix, non-fatal); user data only writes the ARN to `/etc/oe/vllm-api-key-parameter-arn`. A legacy `--api-key` in custom vLLM args is moved at boot by `oe-vllm-api-key split-args` into `/root/vllm.env`. `vllm.service` loads `/root/vllm.env` then `/run/oe-patterns/vllm-api-key.env`, so the parameter wins. `start-open-webui.sh` reads `WEBUI_SECRET_KEY` from `secrets.json` at start. Open WebUI persists its connection key in its DB at first start (`Config.seed_defaults`), so `OPENAI_API_KEY` only matters on a fresh data volume. For the leak check, pass `--extra-env '/root/vllm.env' --extra-env '/run/oe-patterns/*.env'`.

### nginx and Open WebUI
nginx (AMI, `/etc/nginx/sites-available/openwebui`) terminates the ALB's HTTPS and proxies everything to Open WebUI on `127.0.0.1:8080` (`open-webui serve --host 127.0.0.1`, `FORWARDED_ALLOW_IPS=127.0.0.1`). It must send `X-Forwarded-Proto`: from 0.14.2 Open WebUI marks auth cookies Secure and binds browser sessions only when the request scheme is https. It also adds `X-Content-Type-Options: nosniff`. vLLM (port 8000) is not behind the ALB: `/v1/*` and `/health` through the site are answered by Open WebUI.

### Admin Account at First Boot
The stack's `AdminSecret` (cdk-common `Secret` "Admin": `<stack>/admin/secret`, key `password`; or the `AdminArn` secret, optional `email` key) holds the admin password. User data writes `{email, password}` to the root-only `/opt/oe/patterns/admin.json` (email defaults to `admin@${HostedZoneName}`); `start-open-webui.sh` exports `WEBUI_ADMIN_EMAIL`/`WEBUI_ADMIN_PASSWORD` from it at each start and exits 1 if the password is empty. Open WebUI (`create_admin_user` in `utils/auth.py`, called from `main.py` lifespan) creates the admin only when the DB has no users, then upserts `ui.enable_signup=False`; signup_handler does the same after the first self-registered user. `ENABLE_SIGNUP` is a persistent config default: after the first start the DB value wins. User data fails the launch if `/api/config` still shows `onboarding`. The instance role can only read the secret (no write), so on stacks updated from 1.4.0 the new secret's password is unused. Integration tests that need the admin password run on the instance over SSM (`test/integration/test_admin.py`) and print only status codes; a bad password gets 400 from Open WebUI, not 401.

### Health Checks
- ALB health check: `/elb-check` endpoint (nginx returns plain-text `ok`)
- Integration tests (`test/integration`): the vLLM checks run on the instance over SSM Run Command; `test_vllm_not_exposed_publicly` asserts vLLM's API is not reachable through the ALB. `test_vllm.py` checks tool calling with the default parser, API key enforcement (401 without or with a wrong key) and that the key is in no process command line; `test_documents.py` uploads a PDF through the Open WebUI API (pypdf extraction and embedding). Run all with `make test-integration-all` (`TEST_STACK_NAME`, `TEST_BASE_URL`, `OPENWEBUI_API_KEY`). Authenticated tests need `OPENWEBUI_API_KEY`; API keys are off by default (Admin Settings > General > Enable API Keys), and from 0.14.2 creating one needs a sign-in within the last five minutes.
- Instance readiness: User data script waits for both Open WebUI and vLLM (`/health`, which needs no API key) to respond before signaling success

## Git Workflow

- Main branch: `main`
- Development branch: `feature/initial-dev` (current)

## Dependencies

### Python CDK Dependencies
Defined in `cdk/requirements.txt`:
- `aws-cdk-lib==2.225.0`
- `constructs>=10.0.0,<11.0.0`
- `oe-patterns-cdk-common@4.12.0` (from GitHub, contains reusable constructs)

### Docker Base Image
The devenv service builds from `ordinaryexperts/aws-marketplace-patterns-devenv` (version specified in Dockerfile), which contains CDK, Python, AWS CLI, and other tools.

## Debugging and Troubleshooting

### Finding CloudWatch Log Groups for a Deployment

When troubleshooting a deployment, you need to access the CloudWatch logs for the EC2 instances. The log groups are created as part of the CloudFormation stack.

**Step 1: Get the log groups from CloudFormation**

```bash
export AWS_PROFILE=patterns-dev
STACK_NAME="oe-patterns-open-webui-dylan"  # Or your stack name

# List all log groups in the stack
aws cloudformation describe-stack-resources \
  --stack-name $STACK_NAME \
  --query 'StackResources[?ResourceType==`AWS::Logs::LogGroup`].[LogicalResourceId,PhysicalResourceId]' \
  --output table
```

This will show you two log groups:
- **AsgAppLogGroup** - Application logs (vLLM, Open WebUI, nginx)
- **AsgSystemLogGroup** - System logs (syslog, user data script execution)

**Step 2: Find log streams for a specific instance**

```bash
# Get the instance ID from CloudFormation events or EC2
INSTANCE_ID="i-0123456789abcdef0"  # Replace with your instance ID

# List app log streams for the instance
aws logs describe-log-streams \
  --log-group-name "oe-patterns-open-webui-dylan-AsgAppLogGroup-XXXXX" \
  --log-stream-name-prefix "$INSTANCE_ID" \
  --query 'logStreams[*].logStreamName' \
  --output table
```

**Step 3: View specific logs**

Application log streams follow the pattern: `{instance-id}-{log-file-path}`

Common log streams:
- `{instance-id}-/var/log/vllm.log` - vLLM server logs (model loading, inference)
- `{instance-id}-/var/log/open-webui.log` - Open WebUI application logs
- `{instance-id}-/var/log/nginx/error.log` - nginx errors
- `{instance-id}-/var/log/nginx/access.log` - nginx access logs

```bash
# View vLLM logs (last 100 lines)
aws logs tail "oe-patterns-open-webui-dylan-AsgAppLogGroup-XXXXX" \
  --log-stream-name "$INSTANCE_ID-/var/log/vllm.log" \
  --format short \
  --since 1h

# Follow logs in real-time
aws logs tail "oe-patterns-open-webui-dylan-AsgAppLogGroup-XXXXX" \
  --follow \
  --format short
```

**Common Debugging Scenarios:**

1. **Instance fails to signal CloudFormation** - Check system logs for user data script errors
2. **Model loading failures** - Check `/var/log/vllm.log` for CUDA, VRAM, or model download errors
3. **Open WebUI not accessible** - Check nginx logs and `/var/log/open-webui.log`
4. **No logs appear** - Instance failed before CloudWatch agent started; check EC2 console logs

## Files to Update When Releasing

1. `cdk/open_webui/open_webui_stack.py` - Update `AMI_ID` constant
2. `CHANGELOG.md` - Document changes
3. Git tag with version number
