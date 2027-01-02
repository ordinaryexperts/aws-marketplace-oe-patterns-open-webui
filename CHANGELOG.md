# Unreleased

Security update: vLLM 0.36.0, and fixed versions of several Open WebUI dependencies.

* Upgrading to vLLM 0.36.0 (from 0.20.0)
  * Fixes every vLLM security advisory published for 0.20.0 through 0.35.x, including a critical OpenAI API authentication bypass (GHSA-94f4-hr76-p5j6, fixed in 0.22.0), a `--root-path` authentication bypass (GHSA-gjxg-fg82-xghr, 0.35.0) and remote code execution through `code_revision` (GHSA-h3rc-6mm3-gc2m, 0.31.0). The 1.4.0 AMI scan listed 27 findings in vLLM 0.20.0; 0.36.0 fixes all of them.
  * Check your custom vLLM args (`CustomVllmConfigParameterArn`) against the vLLM release notes for 0.21 to 0.36. Notable changes: `--log-config-file` was removed (0.35.0; use `VLLM_LOGGING_CONFIG_PATH` or `--logging-config`); the default `--block-size` is 64 instead of 16 (0.34.0); `max_tokens` is now an upper bound rather than a reservation (0.32.0); vLLM's own CORS default changed from `*` to none (0.32.0; Open WebUI calls vLLM from the server, so this pattern is not affected); per-request `mm_processor_kwargs` need `--trust-request-mm-kwargs` (0.31.0). Mamba1/Jamba, DBRX, TeleChat, TeleFLM and Keye-VL models are no longer supported.
  * vLLM 0.34.0 defaults `--gpu-memory-utilization` to 1.0. The pattern still passes 0.95, so memory use is unchanged; vLLM logs a warning about it.
  * The vLLM PyPI wheel is now built with CUDA 13.2. It runs on the AMI's NVIDIA 580 driver (CUDA 13.0) through CUDA minor version compatibility, with PyTorch 2.14's CUDA 13.0 runtime. The driver is unchanged.
* vLLM now has its own Python environment, `/opt/vllm-venv`; Open WebUI stays in `/opt/open-webui-venv`. Open WebUI pins exact versions of packages that vLLM also uses, and with both in one environment pip left one of them with conflicting versions (in 1.4.0, xgrammar required transformers < 5 next to transformers 5.5.4). Each environment now has consistent requirements. If you run vLLM commands on the instance yourself, use `/opt/vllm-venv/bin/vllm`.
* Open WebUI 0.14.3 is unchanged, but the AMI installs newer versions of five packages it pins, to fix vulnerabilities the 1.4.0 AMI scan found: cryptography 48.0.1 -> 51.0.1 (CVE-2026-69247, CVE-2026-69248, CVE-2026-69249), pyarrow 20.0.0 -> 27.0.0 (CVE-2026-25087, CVE-2026-111497), transformers 5.5.4 -> 5.27.1 (CVE-2026-9856, CVE-2026-145808), pypdf 6.21.4 -> 7.4.2 (CVE-2026-150312) and fsspec 2025.3.0 -> 2026.9.0 (CVE-2026-104851, with datasets 4.0.0 -> 5.2.0, which capped fsspec). Document upload (PDF text extraction and embeddings) is tested with these versions. Open WebUI's torch is now pinned to vLLM's torch (2.14.0, CUDA 13.0 runtime).
* Fix: with `Model` set to `openai/gpt-oss-20b`, vLLM did not start, so the stack failed to create. The pattern passed `--tool-call-parser gpt_oss`, a name vLLM has never had; gpt-oss's parser is `openai`. Affected 1.1.0 through 1.4.0.
* vLLM's startup line listing non-default arguments moved to the `vllm.entrypoints.common.startup` logger in vLLM 0.33. `/etc/vllm/logging.json` now turns off that logger, so custom vLLM arg values still never reach `/var/log/vllm.log` or CloudWatch Logs; the CloudWatch agent also still drops the line. The log format now matches vLLM 0.36's default, which adds the process name and PID to each line. If you set your own `VLLM_LOGGING_CONFIG_PATH`, raise `vllm.entrypoints.common.startup` to `WARNING`.
* AMI: Ubuntu 24.04 (with current updates), the NVIDIA 580 driver, CUDA 13.0.2, cuDNN 9.13.0, the static FFmpeg 9.1 build and Open WebUI 0.14.3 are unchanged. The build still removes system pip, the venv module's bundled wheels and the unused collectd libraries, and fails if they return.
* Internal: new integration tests for tool calling with the default parser, vLLM API key enforcement, the key staying out of the process list, the two Python environments, and PDF upload through Open WebUI. `make test-unit` runs the unit tests. docker-compose passes `TEST_STACK_NAME`, `TEST_BASE_URL` and `OPENWEBUI_API_KEY` to the integration tests.
* Bump versioned AMI parameter to `AsgAmiIdv150`. Updating the stack replaces the instance.

Upgrading:

* If you supply your own AMI through `AsgAmiIdv150`, it must be built from this release's packer script: user data starts vLLM from `/opt/vllm-venv`.

# 1.4.0

Security update: Open WebUI 0.14.3, and a new optional vLLM API key parameter.

* Upgrading to Open WebUI 0.14.3 (from 0.14.0)
  * 0.14.1, 0.14.2 and 0.14.3 each include security fixes that upstream strongly recommends applying as soon as possible. Upstream will publish the advisories after CVE assignment.
  * 0.14.1 and 0.14.2 include database schema changes, applied automatically when Open WebUI first starts. Back up the data volume before updating the stack.
  * Browser users must sign in again after the update. Open WebUI now keeps browser tokens in HTTP-only cookies, and admins can no longer copy a JWT from Settings > Profile. Scripts should use an API key.
  * Creating or replacing an API key now requires a sign-in or identity check within the last five minutes (Admin Settings > Authentication > Require reauthentication). Existing API keys keep working.
  * "JWT Expiration" is now "Browser Session Max Age" (default four weeks). `BROWSER_SESSION_MAX_AGE` falls back to `JWT_EXPIRES_IN`, so a `JWT_EXPIRES_IN` in your custom Open WebUI config still applies, and a value saved in Admin Settings takes precedence. A value of 0 or -1 now means `SESSION_MAX_AGE` instead of never expiring.
  * New settings you can put in the custom Open WebUI config: `BROWSER_SESSION_IDLE_TIMEOUT` (sign out after inactivity; off by default), `ACCESS_TOKEN_MAX_AGE` (default 15 minutes) and `ENABLE_BEARER_SESSIONS`.
  * Memories saved in a shared folder now belong to the folder, and everyone who can open the folder sees them. Before updating, delete any folder memories you don't want shared.
  * `ENABLE_ORJSON` is ignored. To use Python's standard JSON parser, set `ENABLE_JITER=false`.
* nginx now tells Open WebUI that requests arrived over HTTPS (`X-Forwarded-Proto`). From 0.14.2 Open WebUI marks its auth cookies Secure and binds browser sessions to a key in the browser only for HTTPS requests. Without this header it saw plain HTTP behind nginx.
* Open WebUI now listens on 127.0.0.1:8080 only, and trusts `X-Forwarded-*` headers only from nginx on the same host. Before, it listened on all interfaces and trusted those headers from any address. The ALB still reaches it through nginx on port 443.
* nginx now adds `X-Content-Type-Options: nosniff` to every response.
* New optional `VllmApiKeyParameterArn` parameter: the ARN of an SSM SecureString holding an API key for vLLM. vLLM then requires the key on `/v1/*`, and Open WebUI is set up to send it. The key is read with the instance role every time `vllm.service` or `open-webui.service` starts, and reaches them only through root-only env files on tmpfs (`/run/oe-patterns`, mode 600). It is never on a command line, in a start script, unit file or user data, or in a log. If the key can't be read, vLLM does not start rather than start without it. See "vLLM API Key" in the README.
* Fix: an `--api-key` in the custom vLLM args (`CustomVllmConfigParameterArn`), the only way to set a vLLM key before this release, was on the vLLM command line, where any local user on the instance could read it with `ps`, and in `/root/start-vllm.sh`. It was not logged (1.3.1 fixed that). Now, at boot, a single `--api-key <key>` is moved out of the custom args into `VLLM_API_KEY` in the root-only `/root/vllm.env`, so the same key keeps working with no change on your side. Several keys after one `--api-key`, or more than one `--api-key`, can't be moved: they stay on the command line, as before, and user data logs a warning. When the key is moved, the remaining custom args are re-quoted, so shell syntax such as `$VAR` in them is no longer expanded.
* `/root/start-open-webui.sh` no longer has the Open WebUI secret key written into it. It reads `WEBUI_SECRET_KEY` from the root-only `/opt/oe/patterns/secrets.json` when the service starts.
* AMI: adds `/usr/local/sbin/oe-vllm-api-key`, and `ExecStartPre=` plus `EnvironmentFile=` lines in `vllm.service` and `open-webui.service`. Ubuntu 24.04 (with current updates), the NVIDIA 580 driver, CUDA 13.0.2 and vLLM 0.20.0 are unchanged.
* AMI: ffmpeg now comes from a static FFmpeg 9.1 release build (LGPL, from BtbN/FFmpeg-Builds, pinned by checksum) in `/usr/local/bin`, instead of Ubuntu's ffmpeg 6.1. Open WebUI uses `ffmpeg` and `ffprobe` to convert audio for speech to text. Ubuntu's ffmpeg and its codec libraries are in the universe archive, where security fixes are published only for Ubuntu Pro, so the 1.3.x AMIs carried unfixed HIGH and CRITICAL CVEs in them.
* AMI: for the same reason the AMI no longer includes the system `pip` and `wheel` packages, the bundled wheels of Python's `venv` module, or collectd's optional MQTT, MongoDB and gRPC libraries. Nothing in the pattern uses them after the AMI is built. If you run `pip` or `python3 -m venv` on the instance yourself, install `python3-pip` or `python3-venv` with apt first.
* aws-marketplace-utilities provisioning scripts 1.12.0 -> 1.16.1 (no change to the Ubuntu scripts).
* oe-patterns-cdk-common 4.9.0 -> 4.12.0. No change to this stack's resources: the 4.10.0 to 4.12.0 changes are in the ElastiCache and SES constructs, which this pattern doesn't use.
* devenv 2.8.7 -> 2.8.9.
* Internal: removed the unused `InstanceSecretName` user data variable. Fixed the integration tests: the health check expected JSON from `/elb-check`, which returns plain text, and the vLLM checks went through the load balancer, where vLLM is not exposed. They now run on the instance, and a new test checks that vLLM is not reachable through the load balancer.
* Bump versioned AMI parameter to `AsgAmiIdv140`. Updating the stack replaces the instance.

Upgrading:

* If you pass `--api-key` in the custom vLLM args, you don't need to do anything: after the update the key works as before but is no longer visible in `ps`. To move to the new parameter, put the same key in an SSM SecureString, set `VllmApiKeyParameterArn` to its ARN, and remove `--api-key` from the custom vLLM config. Keep the key the same so Open WebUI's stored connection still matches (see the next point).
* Open WebUI saves the key for its vLLM connection in its database the first time it starts, and ignores `OPENAI_API_KEY` after that. A new stack created with `VllmApiKeyParameterArn` needs no extra step. If you add a key to an existing stack that had none, or change the key, also enter it in Open WebUI under Admin Panel > Settings > Connections, on the connection to `http://127.0.0.1:8000/v1`. Until then Open WebUI lists no models.
* To rotate a key set with `VllmApiKeyParameterArn`: update the SSM value, run `systemctl restart vllm` on the instance, and update the key in Admin Panel > Settings > Connections. The instance does not need replacing.
* If you supply your own AMI through `AsgAmiIdv140`, it must be built from this release's packer script. An older AMI lacks the helper, and vLLM would start without the key.

# 1.3.1

Security hotfix: custom vLLM arguments were written to CloudWatch Logs.

* What leaked: every release from 1.0.0 through 1.3.0 wrote the full value of the `CustomVllmConfigParameterArn` SSM parameter (the custom vLLM command-line arguments) to logs that the CloudWatch agent ships, in two places:
  * `/var/log/cloud-init-output.log`, via a `Custom vLLM args: ...` line printed by user data. Shipped to the stack's system log group (`<stack>-AsgSystemLogGroup-*`), stream `<instance-id>-/var/log/cloud-init-output.log`.
  * `/var/log/vllm.log`, via vLLM's own `non-default args: {...}` startup line, which repeats on every vLLM restart. Shipped to the stack's app log group (`<stack>-AsgAppLogGroup-*`), stream `<instance-id>-/var/log/vllm.log`. That group keeps logs for 2 years and is retained after the stack is deleted.
  * You are affected only if you set `CustomVllmConfigParameterArn` and put a secret in it, such as `--api-key` or `--hf-token`. The `HfTokenParameterArn` parameter added in 1.3.0 was not affected: that token is never logged. Anyone who can read those log groups could read the values.
* Fixes:
  * User data no longer prints custom vLLM args. It logs only how many words were applied.
  * vLLM now starts with a logging config (`/etc/vllm/logging.json`, via `VLLM_LOGGING_CONFIG_PATH`). It keeps vLLM's default output but turns off the `non-default args` dump (the `vllm.entrypoints.utils` logger at WARNING).
  * The CloudWatch agent config in the AMI also drops any `non-default args:` line from `vllm.log` before shipping it, in case a future vLLM logs it from elsewhere.
  * `/opt/oe/patterns/secrets.json` (the decrypted Open WebUI secret key) is now mode 600 in a mode 700 directory; it was world-readable (644). `/root/start-vllm.sh` and `/root/start-open-webui.sh` are created mode 700 before any secret is written to them.
  * The boot readiness check now polls vLLM's `/health` instead of `/v1/models`. With `--api-key` set, vLLM requires the key on every `/v1` path, so stacks with `--api-key` in custom args never signalled success before.
  * If the custom vLLM config parameter can't be read, user data now logs an error and starts vLLM without custom args.
  * User data was within about 140 bytes of EC2's 16384-byte limit, so a stack with a long name, hostname or SSM parameter ARN could fail with `User data is limited to 16384 bytes`. The static files (the vLLM and Open WebUI systemd units, their logrotate configs, the nginx site and the vLLM logging config) are now part of the AMI. User data now has about 1.7 KB of headroom even with long names. The files' contents are unchanged.
* AMI:
  * aws-marketplace-utilities provisioning scripts 1.7.6 -> 1.12.0: `full-upgrade` installs the current Ubuntu kernel and the superseded kernel is purged, so the AMI no longer ships the source AMI's old kernel and its CVEs.
  * The current linux-aws kernel is 7.0, and NVIDIA's DKMS driver 580.95.05 (bundled with CUDA 13.0.2) does not compile on it. The NVIDIA driver now comes from Ubuntu's archive: driver 580.95.05 -> 580.196.07 (same 580 branch), with Canonical's precompiled, signed kernel modules (`linux-modules-nvidia-580-open-aws`). These track `linux-aws`, so a kernel security update also brings a matching NVIDIA module, with no DKMS compile at boot. NVIDIA's same-named driver packages are pinned out (`/etc/apt/preferences.d/nvidia-driver-from-ubuntu`) so a later `apt upgrade` can't swap in mismatched userspace libraries. Only the CUDA toolkit (13.0.2, unchanged) is installed from NVIDIA's installer.
  * The AMI build now fails if the boot kernel's NVIDIA module isn't from the same driver release as the userspace libraries, or if apt would later change a driver package.
  * Still Ubuntu 24.04, CUDA 13.0.2, cuDNN 9.13.0, vLLM 0.20.0, Open WebUI 0.14.0.
* oe-patterns-cdk-common 4.7.0 -> 4.9.0. The system log group's retention changes from 731 to 90 days. On stack update the retention changes in place, and CloudWatch then deletes events older than 90 days from that group. The app log group, which holds `vllm.log`, stays at 731 days. 4.8.0's ElastiCache helpers and duplicate-policy check don't change this stack.
* Bump versioned AMI parameter to `AsgAmiIdv131`. Updating the stack replaces the instance.
* If you use `--api-key` in custom vLLM args, also set `OPENAI_API_KEY=<same key>` in the Open WebUI config parameter so Open WebUI can reach vLLM. For a Hugging Face token, use `HfTokenParameterArn` rather than `--hf-token`.

Remediation, if you put a secret in custom vLLM args:

1. Rotate the secret. Treat any `--api-key` value as exposed and replace it with a new one. Revoke any Hugging Face token passed with `--hf-token` at https://huggingface.co/settings/tokens, create a new one, and store it in an SSM SecureString referenced by `HfTokenParameterArn`. Update your SSM parameters with the new values.
2. Update the stack to 1.3.1, so the new instance no longer logs the values.
3. Delete the affected log streams from every stack that used the custom vLLM config, including deleted stacks: their log groups are retained. Do this in each region you deployed to. You can keep the current instance's streams, which 1.3.1 wrote.
   * Console: CloudWatch > Logs > Log groups. Open `<stack>-AsgSystemLogGroup-*`, select every stream ending in `-/var/log/cloud-init-output.log`, and choose Delete. Then open `<stack>-AsgAppLogGroup-*` and delete every stream ending in `-/var/log/vllm.log`.
   * CLI (set STACK, REGION and KEEP; KEEP is the current 1.3.1 instance ID, or `none`):

         STACK=my-open-webui-stack REGION=us-east-1 KEEP=i-0123456789abcdef0
         for spec in "AsgSystemLogGroup:/var/log/cloud-init-output.log" "AsgAppLogGroup:/var/log/vllm.log"; do
           group_kind=${spec%%:*}; file=${spec#*:}
           for group in $(aws logs describe-log-groups --region "$REGION" \
               --log-group-name-prefix "$STACK-$group_kind-" \
               --query 'logGroups[].logGroupName' --output text); do
             aws logs describe-log-streams --region "$REGION" --log-group-name "$group" \
               --query "logStreams[?ends_with(logStreamName, '-$file')].logStreamName" --output text \
             | tr '\t' '\n' | grep -v "^$KEEP-" | grep . \
             | while read -r stream; do
                 echo "Deleting $group $stream"
                 aws logs delete-log-stream --region "$REGION" --log-group-name "$group" --log-stream-name "$stream"
               done
           done
         done

   * Deleting a stream is permanent and removes all of its events.
   * If you exported these log groups elsewhere, also delete the copies. That includes S3 exports, subscription filters to Firehose, OpenSearch or Lambda, and a central logging account.

# 1.3.0

* Upgrading to Open WebUI 0.14.0 (from 0.11.0)
  * 0.12.0, 0.13.0 and 0.14.0 each include security fixes that upstream strongly recommends applying as soon as possible
  * 0.13.0 includes database schema changes, applied automatically at startup; back up the data volume before updating the stack
  * The dependency set still resolves together with vLLM 0.20.0 in the shared venv (FastAPI 0.136 -> 0.163; transformers, pydantic and torch unchanged)
* Upgrade oe-patterns-cdk-common 4.5.2 -> 4.7.0 (no change to this stack's resources; this pattern has no Aurora database)
* devenv 2.8.6 -> 2.8.7
* Bump versioned AMI parameter to `AsgAmiIdv130`
* Added optional `HfTokenParameterArn` parameter (SSM SecureString ARN holding a Hugging Face access token) so private or gated models can be loaded. The token is written to a root-only env file read solely by the vLLM systemd unit; it is never logged. The parameter ARN is validated at submit time.
* Added `InstanceRoleArn` stack output (the EC2 instance role), for cross-account trust policies.
* vLLM tool-calling parser: any model name containing `qwen3` (e.g. a fine-tuned `org/my-qwen3-8b` via ModelOverride) now gets the hermes parser, matching `Qwen/*`.
* Custom vLLM config SSM lookup now passes `--region` explicitly, like the Open WebUI config lookup.
* Internal: conditional IAM policies for the SSM config parameters are attached via the Asg construct's `additional_iam_role_policies` instead of positional `Policies.N` overrides (no template change).

# 1.2.0

* Upgrading to Open WebUI 0.11.0 (from 0.10.2)
  * This release includes security and access-control fixes upstream recommends applying to production deployments at your earliest convenience
  * Redesigned interface: narrower conversation columns, refined typography, improved spacing, reorganized settings
  * Sub-agents: models can delegate tasks to background helper agents via new ENABLE_SUBAGENTS configuration
  * Folder pages: dedicated paginated, sortable chat views per folder
  * Chat timers: assistants can schedule prompts to reappear after a delay or at a specific time
  * Enhanced notifications: new webhook destinations with per-event filtering
  * Chat variables: system prompts can declare input fields users fill in per-conversation
  * LDAP group sync: map LDAP groups to Open WebUI groups with automatic synchronization
  * Shared folder collaboration: users with access can use shared folder files/system prompts in conversations
  * Chat previews: hover a sidebar chat for a compact message preview
  * Keyboard customization: most shortcuts are now rebindable with conflict detection
  * Accessibility improvements: keyboard navigation and screen reader support
  * Performance optimizations: fewer database queries, faster knowledge base operations, optimized Redis handling
* No breaking changes or database migrations required; Python runtime requirement unchanged (>=3.11, <3.13)

# 1.1.0

* Upgrading to Open WebUI 0.10.2 (from 0.6.36)
  * Includes Open WebUI 0.9.0 database schema migration (runs automatically on first boot; persistent /data volume preserved)
* Bumped CUDA toolkit and NVIDIA driver:
  * CUDA 12.8.1 -> 13.0.2
  * NVIDIA driver 570.124.06 -> 580.95.05
  * cuDNN 9.8.0 -> 9.13.0 (cudnn-cuda-13 meta-package)
  * Required for vLLM 0.20.0 (PyTorch built against newer CUDA)
* Pinned vLLM to 0.20.0 in packer install (was unpinned)
* Refreshed model dropdown:
  * Added: Qwen/Qwen3-Coder-30B-A3B-Instruct (Apache 2.0, MoE 30B/3B-active, replaces Qwen2.5-Coder-14B/32B)
  * Added: openai/gpt-oss-20b (Apache 2.0, general-purpose)
  * Added: zai-org/GLM-4-9B-0414 (MIT, 9B general-purpose, 32K context; verified loading on g6e.4xlarge). No validated vLLM tool-call parser for the GLM-4-0414 dense series yet, so it uses the default config (tool calling off, 32K max-model-len).
  * Removed: Qwen/Qwen2.5-Coder-14B-Instruct, Qwen/Qwen2.5-Coder-32B-Instruct, nvidia/OpenReasoning-Nemotron-7B, nvidia/OpenReasoning-Nemotron-14B
  * Replaced default: Qwen/Qwen2.5-Coder-7B-Instruct -> Qwen/Qwen3-8B (Qwen3 generation, better tool-calling support, fits g6.xlarge)
* Fixed Open WebUI custom config SSM lookup hanging in systemd context: added explicit --region and timeout 30 wrapper to aws ssm get-parameter call in start-open-webui.sh
* Added model-aware vLLM tool-calling parser defaults so OpenAI-compatible clients (opencode, aider, etc.) work out of the box:
  * Qwen / nvidia OpenReasoning Nemotron -> hermes parser
  * microsoft/Phi-4-mini-reasoning -> phi4_mini_json parser
  * openai/gpt-oss-* -> gpt_oss parser
  * Custom overrides via CustomVllmConfigParameterArn still take precedence
* Added default --max-model-len + --kv-cache-dtype fp8 in start-vllm.sh:
  * 32K context + FP8 KV cache for most models (16K for microsoft/phi-4 - that's its native limit)
  * Required for agentic clients whose tool-definition system prompts exceed 8-12K tokens
  * Fits comfortably on g6.xlarge / g6e.xlarge (24/48 GB VRAM) with FP8 quantization
* Refactored secret handling to use Secret construct's built-in WEBUI_SECRET_KEY generation (removed bespoke check-secrets.py)
* Updated oe-patterns-cdk-common to 4.5.1
* Bumped CloudFormation parameter name AsgAmiIdv101 -> AsgAmiIdv110
* Bumped devenv image to 2.8.6 (Node 22, EOL 2027-04-30)

# 1.0.0

* TaskCat tests
* Installing Open WebUI 0.6.36
* Installing vllm
* Initial development
