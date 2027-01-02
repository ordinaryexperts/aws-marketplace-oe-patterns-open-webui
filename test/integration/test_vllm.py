"""
vLLM checks that run on the instance over SSM (vLLM is not behind the load balancer):
tool calling with the baked-in parser, API key enforcement, and that the key stays out of
the process list. Commands never print the key: SSM keeps their output.
"""

import json
import shlex

import pytest

# Loads the vLLM API key, if the stack set one, into $VLLM_API_KEY without printing it.
LOAD_KEY = (
    "set -a; "
    "[ -r /root/vllm.env ] && . /root/vllm.env; "
    "[ -r /run/oe-patterns/vllm-api-key.env ] && . /run/oe-patterns/vllm-api-key.env; "
    "set +a; "
)
AUTH = 'if [ -n "$VLLM_API_KEY" ]; then AUTH="Authorization: Bearer $VLLM_API_KEY"; else AUTH="X-No-Auth: 1"; fi; '


def _vllm_url(config, path):
    return f"http://127.0.0.1:{config['application']['vllm_port']}{path}"


@pytest.fixture(scope="module")
def key_configured(run_on_instance):
    out = run_on_instance("[ -s /etc/oe/vllm-api-key-parameter-arn ] && echo yes || echo no")
    return out.strip() == "yes"


class TestVllm:

    def test_vllm_tool_calling(self, run_on_instance, config):
        """The default model answers a tool-choice request with a parsed tool call, so the
        baked-in --tool-call-parser is valid for the installed vLLM."""
        models = json.loads(run_on_instance(
            LOAD_KEY + AUTH +
            f"curl -s --max-time 10 -H \"$AUTH\" {_vllm_url(config, '/v1/models')} | jq -c '[.data[].id]'"
        ))
        payload = {
            "model": models[0],
            "messages": [{"role": "user", "content": "What is the weather in Paris right now? Use the tool."}],
            "tools": [{
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get the current weather for a city",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "required": ["city"],
                    },
                },
            }],
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": 2048,
        }
        out = run_on_instance(
            LOAD_KEY + AUTH +
            f"curl -s --max-time 170 -H \"$AUTH\" -H 'Content-Type: application/json' "
            f"-d {shlex.quote(json.dumps(payload))} {_vllm_url(config, '/v1/chat/completions')} "
            "| jq -c '{finish: .choices[0].finish_reason, calls: [.choices[0].message.tool_calls[]? "
            "| {name: .function.name, arguments: .function.arguments}], error: .error}'",
            timeout=180,
        )
        data = json.loads(out)
        assert data["calls"], f"no tool call returned: {data}"
        assert data["calls"][0]["name"] == "get_weather"
        assert "paris" in json.loads(data["calls"][0]["arguments"]).get("city", "").lower()
        assert data["finish"] == "tool_calls"

    def test_vllm_requires_api_key(self, run_on_instance, config, key_configured):
        """With VllmApiKeyParameterArn set, /v1 answers 401 without the key or with a wrong one,
        200 with it; /health stays open."""
        if not key_configured:
            pytest.skip("stack has no VllmApiKeyParameterArn")
        url = _vllm_url(config, "/v1/models")
        code = "curl -s -o /dev/null -w '%{http_code}' --max-time 10 "
        out = run_on_instance(
            LOAD_KEY +
            f"echo none=$({code} {url}) "
            f"wrong=$({code} -H 'Authorization: Bearer not-the-key' {url}) "
            f"right=$({code} -H \"Authorization: Bearer $VLLM_API_KEY\" {url}) "
            f"health=$({code} {_vllm_url(config, '/health')})"
        )
        codes = dict(kv.split("=") for kv in out.split())
        assert codes == {"none": "401", "wrong": "401", "right": "200", "health": "200"}, codes

    def test_vllm_api_key_not_in_process_list(self, run_on_instance, key_configured):
        """The key is in no process's command line (ps), and no process has --api-key."""
        if not key_configured:
            pytest.skip("stack has no VllmApiKeyParameterArn")
        out = run_on_instance(
            LOAD_KEY +
            'f=$(mktemp); printf "%s\\n" "$VLLM_API_KEY" > "$f"; '
            'with_key=$(grep -lFf "$f" /proc/[0-9]*/cmdline 2>/dev/null | wc -l); rm -f "$f"; '
            "flag=$(ps -eo args= | grep -cE -- '(^| )--api-key([ =]|$)'); "
            'echo "$with_key $flag ${#VLLM_API_KEY}"'
        )
        with_key, flag, key_len = map(int, out.split())
        assert key_len > 0, "vLLM API key env file is empty"
        assert with_key == 0, f"{with_key} processes have the vLLM API key on their command line"
        assert flag == 0, f"{flag} processes have --api-key on their command line"

    def test_vllm_runs_from_its_own_venv(self, run_on_instance):
        """vLLM runs from /opt/vllm-venv, Open WebUI from /opt/open-webui-venv, and the vLLM
        venv has no conflicting requirements."""
        out = run_on_instance(
            "for p in $(pgrep -f 'bin/vllm serve'); do "
            "tr '\\0' ' ' < /proc/$p/cmdline | grep -q '^/opt/vllm-venv/bin/python' && echo vllm_serve=ok && break; done; "
            "for p in $(pgrep -f 'bin/open-webui serve'); do "
            "tr '\\0' ' ' < /proc/$p/cmdline | grep -q '^/opt/open-webui-venv/bin/python' && echo owui_serve=ok && break; done; "
            "/opt/vllm-venv/bin/pip check >/dev/null 2>&1 && echo pip_check=ok; "
            "echo version=$(/opt/vllm-venv/bin/python -c 'import vllm; print(vllm.__version__)' 2>/dev/null)",
            timeout=120,
        )
        kv = dict(line.split("=", 1) for line in out.split())
        assert kv.get("vllm_serve") == "ok", out
        assert kv.get("owui_serve") == "ok", out
        assert kv.get("pip_check") == "ok", out
        assert kv.get("version"), out
