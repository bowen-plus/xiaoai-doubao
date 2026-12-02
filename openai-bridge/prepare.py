"""Create the private configuration for one speaker and its computer bridge."""

import argparse
import configparser
import ipaddress
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile


def default_directory():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "XiaoAI-OpenAI" / "pairing"
    return Path.home() / ".config" / "xiaoai-openai"


def create_private_directory(target):
    if os.name != "nt":
        target.mkdir(mode=0o700)
        return

    # On Windows before Python 3.13, mkdir(0700) silently ignores the mode.
    # Create the directory with its final protected NTFS ACL in one operation.
    import ctypes
    from ctypes import wintypes

    system = Path(os.environ["SystemRoot"]) / "System32"
    identity = subprocess.check_output([system / "whoami.exe", "/user", "/fo", "csv", "/nh"])
    sid = re.search(rb'"(S-1-[0-9-]+)"\s*$', identity, re.IGNORECASE)
    if not sid:
        raise RuntimeError("Could not determine the current Windows account SID.")
    descriptor = "D:P(A;OICI;FA;;;" + sid[1].decode("ascii") + ")(A;OICI;FA;;;SY)"
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    # NTFS and ReFS preserve DACLs. FAT-formatted media do not.
    volume = ctypes.create_unicode_buffer(32768)
    get_volume = kernel.GetVolumePathNameW
    get_volume.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    get_volume.restype = wintypes.BOOL
    if not get_volume(str(target.parent), volume, len(volume)):
        raise ctypes.WinError(ctypes.get_last_error())
    flags = wintypes.DWORD()
    info = kernel.GetVolumeInformationW
    dword_ptr = ctypes.POINTER(wintypes.DWORD)
    info.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, dword_ptr, dword_ptr, dword_ptr,
                     wintypes.LPWSTR, wintypes.DWORD]
    info.restype = wintypes.BOOL
    if not info(volume.value, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    if not flags.value & 0x00000008:  # FILE_PERSISTENT_ACLS
        raise ValueError("Choose a Windows volume with file permissions, such as NTFS.")

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", wintypes.LPVOID),
                    ("inherit_handle", wintypes.BOOL)]

    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID),
                        ctypes.POINTER(wintypes.DWORD)]
    convert.restype = wintypes.BOOL
    create = kernel.CreateDirectoryW
    create.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    create.restype = wintypes.BOOL
    free = kernel.LocalFree
    free.argtypes = [wintypes.LPVOID]
    free.restype = wintypes.LPVOID
    pointer = wintypes.LPVOID()
    if not convert(descriptor, 1, ctypes.byref(pointer), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), pointer, False)
        if not create(str(target), ctypes.byref(attrs)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        free(pointer)


def create_windows_certificates(directory, address):
    # The wheel contains its OpenSSL bindings. No openssl.exe, certificate-store
    # import or elevated privileges are needed on a stock Windows 10 machine.
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "XiaoAI local bridge CA")])
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(address))])

    def builder(subject, private_key, days, is_ca):
        return (x509.CertificateBuilder()
                .subject_name(subject).issuer_name(ca_name).public_key(private_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=days))
                .add_extension(x509.BasicConstraints(ca=is_ca, path_length=0 if is_ca else None),
                               critical=True)
                .add_extension(x509.KeyUsage(digital_signature=not is_ca, content_commitment=False,
                                             key_encipherment=not is_ca, data_encipherment=False,
                                             key_agreement=False, key_cert_sign=is_ca, crl_sign=is_ca,
                                             encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(private_key.public_key()),
                               critical=False))

    ca = builder(ca_name, ca_key, 730, True).sign(ca_key, hashes.SHA256())
    cert = (builder(name, key, 365, False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                           critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address), x509.DNSName(str(address))]),
                           critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (directory / "openai-bridge-ca.crt").write_bytes(ca.public_bytes(pem))
    (directory / "bridge.crt").write_bytes(cert.public_bytes(pem))
    (directory / "bridge.key").write_bytes(key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def make_files(directory, address, template):
    config = configparser.ConfigParser(interpolation=None, strict=False,
                                       inline_comment_prefixes=("#", ";"))
    with template.open(encoding="utf-8-sig") as source:
        config.read_file(source)
    token = secrets.token_hex(32)
    for name in ("api_key", "app_id", "access_token", "secret_key"):
        config.remove_option("realtime", name)
    config["realtime"].update({
        "provider": "openai_bridge", "protocol": "v3", "bot_name": "AI 助手",
        "system_role": "你是音箱里的 AI 语音助手。用对方使用的语言回答，除非对方指定其他语言。",
        "speaking_style": "回答简短自然，适合听。用户想练英语时，先回应内容，再自然示范更地道的说法。",
    })
    config["realtime.openai_bridge"] = {
        "host": str(address), "port": "8765", "token": token,
        "ca_file": "/data/xiaoai-plus/assets/openai-bridge-ca.crt",
    }
    config["wakeup"]["say_hello"] = "你好，我是 AI 语音助手。"
    with (directory / "config.ini").open("w", encoding="utf-8", newline="\n") as output:
        config.write(output)
    (directory / "bridge.token").write_text(token + "\n", encoding="ascii")
    if os.name == "nt":
        create_windows_certificates(directory, address)
        return
    ca_name = "openai-bridge-ca.crt"
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        tmp = Path(scratch)
        conf = tmp / "openssl.cnf"
        # IXWebSocket v11.4.5 uses the DNS verification API for numeric hosts.
        conf.write_text(f"""[req]
distinguished_name = subject
prompt = no
[subject]
CN = XiaoAI local bridge CA
[ca_ext]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[server_ext]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
subjectAltName = IP:{address},DNS:{address}
""", encoding="ascii")

        def openssl(*arguments):
            subprocess.run(["openssl", *arguments], check=True, cwd=directory,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        ca_key = tmp / "ca.key"
        req = tmp / "bridge.csr"
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-days", "730", "-keyout", ca_key, "-out", ca_name,
                "-config", conf, "-extensions", "ca_ext")
        openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-subj", f"/CN={address}", "-keyout", "bridge.key", "-out", req,
                "-config", conf)
        openssl("x509", "-req", "-in", req, "-CA", ca_name, "-CAkey", ca_key,
                "-set_serial", str(secrets.randbits(127) + 1), "-days", "365",
                "-sha256", "-extfile", conf, "-extensions", "server_ext", "-out", "bridge.crt")
        openssl("verify", "-CAfile", ca_name, "-purpose", "sslserver", "bridge.crt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("computer_ip", type=ipaddress.IPv4Address, help="computer's Wi-Fi or Ethernet IPv4")
    parser.add_argument("--out", type=Path, default=default_directory(),
                        help="new private output directory")
    parser.add_argument("--base-config", type=Path,
                        default=Path(__file__).resolve().parents[1] / "xiaoai-plus/config.ini.example",
                        help="optional existing device config to preserve audio and wake settings")
    args = parser.parse_args()
    local_nets = [ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if not any(args.computer_ip in network for network in local_nets):
        parser.error("choose this computer's private LAN IPv4 address")
    os.umask(0o077)
    target = args.out.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        create_private_directory(target)
    except FileExistsError:
        parser.error("output directory already exists; choose a new --out to create a separate identity")
    try:
        make_files(target, args.computer_ip, args.base_config)
    except Exception:
        # This invocation created the directory. Clean only its known outputs.
        for name in ("config.ini", "bridge.token", "bridge.crt", "bridge.key", "openai-bridge-ca.crt"):
            (target / name).unlink(missing_ok=True)
        target.rmdir()
        raise
    print(f"Created bridge credentials and speaker configuration in {target}")


if __name__ == "__main__":
    main()
