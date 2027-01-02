"""The AMI must not ship Ubuntu universe packages whose security fixes are Ubuntu Pro only:
the Marketplace AMI scan blocks on them."""
import re
from pathlib import Path

APPINSTALL = Path(__file__).resolve().parents[3] / "packer" / "ubuntu_2404_appinstall.sh"


def _script():
    # join backslash-continued lines
    return APPINSTALL.read_text().replace("\\\n", " ")


def test_ffmpeg_not_installed_from_apt():
    for line in _script().splitlines():
        if re.search(r"\bapt(-get)?\b.*\binstall\b", line):
            assert not re.search(r"\bffmpeg\b", line), line


def test_static_ffmpeg_and_ffprobe_pinned_by_hash():
    # Open WebUI runs both ffprobe and ffmpeg (routers/audio)
    s = _script()
    assert re.search(r"^FFMPEG_SHA256=[0-9a-f]{64}$", s, re.M)
    assert re.search(r"^FFMPEG_BUILD_TAG=autobuild-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}$", s, re.M)
    assert "sha256sum -c" in s
    assert re.search(r'install -m 755 \S+/bin/ffmpeg" \S+/bin/ffprobe" /usr/local/bin/', s)


def test_build_time_universe_packages_purged_before_postinstall():
    s = _script()
    purge = s.index("purge python3-pip python3-wheel python3-pip-whl")
    assert purge < s.index('./"$SCRIPT_POSTINSTALL"')
    for pkg in ("python3-venv", "python3.12-venv", "libmosquitto1", "libmongoc-1.0-0t64", "libgrpc++1.51t64", "libgrpc29t64"):
        assert pkg in s[purge:purge + 400], pkg
    # vLLM/Triton compile against Python.h at runtime, so python3-dev must survive autoremove
    assert s.index("install python3-dev") < s.index("autoremove --purge")


UD = Path(__file__).resolve().parents[2] / "open_webui" / "user_data.sh"


def _unit(name):
    m = re.search(r"cat <<'EOF' > /etc/systemd/system/" + re.escape(name) + r"\n(.*?)\nEOF\n",
                  APPINSTALL.read_text(), re.S)
    assert m, name
    return m.group(1)


def test_vllm_and_open_webui_have_separate_venvs():
    # Open WebUI's exact pins (fastapi, transformers, ...) conflict with vLLM's requirements
    s = _script()
    assert re.search(r"^VLLM_VERSION=\d+\.\d+\.\d+$", s, re.M)
    assert "/opt/vllm-venv/bin/pip install --quiet vllm==$VLLM_VERSION" in s
    assert "/opt/vllm-venv/bin/pip check" in s
    assert not re.search(r"/opt/open-webui-venv/bin/pip install[^\n]*\bvllm\b", s)
    assert not re.search(r"/opt/vllm-venv/bin/pip install[^\n]*open-webui", s)
    assert 'Environment="PATH=/opt/vllm-venv/bin:' in _unit("vllm.service")
    assert 'Environment="PATH=/opt/open-webui-venv/bin:' in _unit("open-webui.service")
    ud = UD.read_text()
    vllm_start = ud[ud.index("cat <<EOF > /root/start-vllm.sh"):ud.index("systemctl enable vllm.service")]
    assert "source /opt/vllm-venv/bin/activate" in vllm_start
    owui_start = ud[ud.index("cat <<EOF > /root/start-open-webui.sh"):]
    assert "source /opt/open-webui-venv/bin/activate" in owui_start


def test_open_webui_torch_pinned_to_vllm_torch():
    # vLLM's torch uses the CUDA 13.0 runtime that matches the 580 driver
    s = _script()
    assert "TORCH_VERSION=$(/opt/vllm-venv/bin/python" in s
    assert re.search(r'/opt/open-webui-venv/bin/pip install --quiet open-webui==\$OPEN_WEBUI_VERSION "torch==\$TORCH_VERSION"', s)


def test_open_webui_overrides_are_exact_pins_checked_by_pip_check():
    s = _script()
    m = re.search(r'^OPEN_WEBUI_OVERRIDES="([^"]+)"$', s, re.M)
    assert m
    pins = dict(p.split("==") for p in m.group(1).split())
    # releases with the fixes for the 1.4.0 AMI scan REVIEW findings
    minimum = {"cryptography": "50.0.0", "pyarrow": "26.0.1", "transformers": "5.25.0",
               "pypdf": "7.2.0", "fsspec": "2026.6.0"}
    for name, version in minimum.items():
        assert tuple(map(int, pins[name].split("."))) >= tuple(map(int, version.split("."))), name
    assert "pip check" in s[s.index("OPEN_WEBUI_OVERRIDES="):]
