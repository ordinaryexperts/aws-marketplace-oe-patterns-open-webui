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
