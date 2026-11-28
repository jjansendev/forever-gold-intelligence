"""Windows update verification (GI-026): checksum always; with a configured signer, the Authenticode
signature must be Valid and by exactly that certificate (fails closed). Unsigned builds keep working
while no signer is configured."""
import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("goldintel_win_sig", ROOT / "windows" / "goldintel_win.py")
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)

DATA = b"MZ fake installer"
INFO = {"installer_url": "u/exe", "sha256_url": "u/sha", "installer_name": "GoldIntel-Setup-9.9.9.exe"}
THUMB = "AB" * 20


def fetch(url, data=DATA):
    return (hashlib.sha256(data).hexdigest() + "  GoldIntel-Setup-9.9.9.exe").encode() if url == "u/sha" else data


@pytest.fixture(autouse=True)
def no_signer(monkeypatch):
    monkeypatch.delenv("GOLDINTEL_UPDATE_SIGNER", raising=False)
    monkeypatch.setattr(win, "SIGNER_THUMBPRINT", "")


def test_unsigned_still_installs_while_no_signer_is_configured(tmp_path):
    called = []
    out = win.download_verified(INFO, tmp_path, fetch, check_signature=lambda p: called.append(p) or {})
    assert out.read_bytes() == DATA and called == []            # no signature check without a signer


def test_checksum_mismatch_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        win.download_verified(INFO, tmp_path, lambda u: fetch(u) if u == "u/sha" else b"tampered")
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("sig, ok", [
    ({"status": "Valid", "thumbprint": THUMB}, True),
    ({"status": "Valid", "thumbprint": "CD" * 20}, False),        # someone else's certificate
    ({"status": "NotSigned", "thumbprint": ""}, False),
    ({"status": "HashMismatch", "thumbprint": THUMB}, False),     # modified after signing
    ({}, False),                                                  # PowerShell failed: fail closed
])
def test_configured_signer_fails_closed(tmp_path, monkeypatch, sig, ok):
    monkeypatch.setattr(win, "SIGNER_THUMBPRINT", "ab:" + "AB" * 18 + ":ab")    # separators/case ignored
    if ok:
        assert win.download_verified(INFO, tmp_path, fetch, check_signature=lambda p: sig).is_file()
    else:
        with pytest.raises(RuntimeError, match="not installing"):
            win.download_verified(INFO, tmp_path, fetch, check_signature=lambda p: sig)
        assert not (tmp_path / INFO["installer_name"]).exists()   # the rejected file is deleted


def test_env_override_and_powershell_parsing(tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDINTEL_UPDATE_SIGNER", THUMB.lower())
    assert win.expected_signers() == {THUMB}
    monkeypatch.setenv("GOLDINTEL_UPDATE_SIGNER", f"{THUMB}, {'CD' * 20}")      # old and new certificate
    assert win.expected_signers() == {THUMB, "CD" * 20}

    class R:
        stdout = '{"status":"Valid","thumbprint":"%s"}' % THUMB.lower()
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return R()
    f = tmp_path / "x.exe"
    assert win.authenticode(f, run=run) == {"status": "Valid", "thumbprint": THUMB}
    assert seen["env"]["GI_FILE"] == str(f) and str(f) not in " ".join(seen["cmd"])   # path not in the script

    class Bad:
        stdout = "garbage"
    assert win.authenticode(f, run=lambda c, **k: Bad())["status"] == "Unknown"
