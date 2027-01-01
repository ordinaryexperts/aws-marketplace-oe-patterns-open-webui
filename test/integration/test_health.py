"""
Health and basic connectivity tests for Open WebUI and vLLM.
These tests validate infrastructure and basic application health.
"""

import pytest
import requests
import json


class TestOpenWebUIHealth:
    """Level 1: Infrastructure and basic health tests."""

    def test_https_accessible(self, base_url):
        """Test that Open WebUI is accessible over HTTPS."""
        response = requests.get(base_url, timeout=30, allow_redirects=True)
        assert response.status_code == 200, \
            f"Failed to access Open WebUI at {base_url}"
        assert response.url.startswith("https://"), \
            "Open WebUI should be accessible via HTTPS"

    def test_health_endpoint(self, base_url, config):
        """The ALB health check path: nginx answers it with plain-text 'ok'."""
        health_url = f"{base_url}{config['application']['health_endpoint']}"
        response = requests.get(health_url, timeout=10)

        assert response.status_code == 200, \
            f"Health check failed with status {response.status_code}"
        assert response.text.strip() == config['application']['health_expected_response'], \
            f"Health check returned unexpected body: {response.text[:100]!r}"

    def test_open_webui_health_endpoint(self, base_url, config):
        """Open WebUI's own /health, proxied by nginx, returns {"status": true}."""
        url = f"{base_url}{config['application']['open_webui_health_endpoint']}"
        response = requests.get(url, timeout=10)

        assert response.status_code == 200, \
            f"Open WebUI health check failed with status {response.status_code}"
        assert response.json() == {"status": True}, \
            f"Open WebUI health returned: {response.text[:200]!r}"

    def test_vllm_health_endpoint(self, run_on_instance, config):
        """vLLM listens only on the instance, so check its /health there (no API key needed)."""
        port = config['application']['vllm_port']
        path = config['application']['vllm_health_endpoint']
        out = run_on_instance(
            f"curl -s -o /dev/null -w '%{{http_code}}' --max-time 10 http://127.0.0.1:{port}{path}"
        )
        assert out.strip() == "200", f"vLLM health on the instance returned {out.strip()!r}"

    def test_vllm_models_endpoint(self, run_on_instance, config):
        """vLLM on the instance lists the model. Uses the vLLM API key from the root-only env
        files if the stack set one; only the model list is returned, never the key."""
        port = config['application']['vllm_port']
        path = config['application']['vllm_models_endpoint']
        out = run_on_instance(
            "set -a; "
            "[ -r /root/vllm.env ] && . /root/vllm.env; "
            "[ -r /run/oe-patterns/vllm-api-key.env ] && . /run/oe-patterns/vllm-api-key.env; "
            "set +a; "
            "if [ -n \"$VLLM_API_KEY\" ]; then AUTH=\"Authorization: Bearer $VLLM_API_KEY\"; else AUTH=\"X-No-Auth: 1\"; fi; "
            f"curl -s --max-time 10 -H \"$AUTH\" http://127.0.0.1:{port}{path} "
            "| jq -c '{data: [.data[] | {id, object}]}'"
        )
        data = json.loads(out)
        assert "data" in data, "Models response missing 'data' field"
        assert len(data["data"]) > 0, "No models loaded in vLLM"
        model = data["data"][0]
        assert "id" in model, "Model missing 'id' field"
        assert "object" in model, "Model missing 'object' field"

    def test_vllm_not_exposed_publicly(self, base_url, config):
        """vLLM's OpenAI API must not be reachable through the load balancer: it would bypass
        Open WebUI's authentication. Its paths fall through to the Open WebUI app instead."""
        url = f"{base_url}{config['application']['vllm_models_endpoint']}"
        response = requests.get(url, timeout=10)
        try:
            data = response.json()
        except ValueError:
            data = None
        assert not (isinstance(data, dict) and isinstance(data.get("data"), list)), \
            "vLLM's /v1/models is reachable through the load balancer"

    def test_response_time(self, base_url, config):
        """Test that Open WebUI responds within acceptable time."""
        import time

        health_url = f"{base_url}{config['application']['health_endpoint']}"
        start = time.time()
        response = requests.get(health_url, timeout=30)
        elapsed = time.time() - start

        assert response.status_code == 200, \
            "Health check failed"
        assert elapsed < 5.0, \
            f"Response time {elapsed:.2f}s exceeds 5 seconds"

    def test_ssl_certificate(self, base_url):
        """Verify SSL certificate is valid."""
        import ssl
        import socket
        from urllib.parse import urlparse

        parsed = urlparse(base_url)
        hostname = parsed.hostname
        port = parsed.port or 443

        context = ssl.create_default_context()
        try:
            with socket.create_connection((hostname, port), timeout=10) as sock:
                with context.wrap_socket(sock, server_hostname=hostname) as ssock:
                    cert = ssock.getpeercert()
                    assert cert is not None, "No SSL certificate found"

                    # Certificate is valid if we get here without exception
        except ssl.SSLError as e:
            pytest.fail(f"SSL certificate validation failed: {e}")

    def test_security_headers(self, base_url):
        """nginx adds X-Content-Type-Options: nosniff to every proxied response."""
        response = requests.get(base_url, timeout=10)
        headers = response.headers

        assert headers.get("X-Content-Type-Options") == "nosniff", \
            f"X-Content-Type-Options is {headers.get('X-Content-Type-Options')!r}, expected 'nosniff'"


class TestOpenWebUIInfrastructure:
    """Level 2: AWS infrastructure tests."""

    def test_cloudformation_stack_exists(self, cloudformation_client, stack_name):
        """Verify CloudFormation stack exists and is in good state."""
        response = cloudformation_client.describe_stacks(StackName=stack_name)

        assert len(response["Stacks"]) == 1, \
            f"Expected 1 stack, found {len(response['Stacks'])}"

        stack = response["Stacks"][0]
        assert stack["StackStatus"] in ["CREATE_COMPLETE", "UPDATE_COMPLETE"], \
            f"Stack is in unexpected state: {stack['StackStatus']}"

    def test_stack_outputs(self, stack_outputs):
        """Verify CloudFormation stack has required outputs."""
        required_outputs = [
            "DnsSiteUrlOutput",
            "VpcIdOutput",
        ]

        for output in required_outputs:
            assert output in stack_outputs, \
                f"Required output '{output}' missing from stack"
            assert stack_outputs[output], \
                f"Output '{output}' is empty"

    def test_ec2_instance_running(self, instance_id, ec2_client):
        """Verify EC2 instance is running."""
        response = ec2_client.describe_instances(InstanceIds=[instance_id])

        assert len(response["Reservations"]) > 0, \
            f"No reservations found for instance {instance_id}"

        instance = response["Reservations"][0]["Instances"][0]
        assert instance["State"]["Name"] == "running", \
            f"Instance is not running: {instance['State']['Name']}"

    def test_instance_has_gpu(self, instance_id, ec2_client):
        """Verify the instance type has an NVIDIA GPU (the stack allows g6 and g6e)."""
        response = ec2_client.describe_instances(InstanceIds=[instance_id])
        instance_type = response["Reservations"][0]["Instances"][0]["InstanceType"]

        info = ec2_client.describe_instance_types(InstanceTypes=[instance_type])
        gpus = info["InstanceTypes"][0].get("GpuInfo", {}).get("Gpus", [])
        assert any(g.get("Manufacturer") == "NVIDIA" for g in gpus), \
            f"Instance type {instance_type} has no NVIDIA GPU"

    def test_instance_has_data_volume(self, instance_id, ec2_client):
        """Verify instance has data volume attached."""
        response = ec2_client.describe_instances(InstanceIds=[instance_id])
        instance = response["Reservations"][0]["Instances"][0]

        block_devices = instance.get("BlockDeviceMappings", [])
        # Should have root volume + data volume
        assert len(block_devices) >= 2, \
            f"Expected at least 2 volumes (root + data), found {len(block_devices)}"
