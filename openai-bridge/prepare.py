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


FAMILY_KEYWORDS_FILE = "/data/xiaoai-plus/keywords/keywords_nihao_liao.txt"
CHILD_GREETING = "Hi! I'm your AI English helper. Let's play!"
TUTOR_SETTINGS = {
    "realtime": {"provider": "openai_bridge", "protocol": "v3"},
    "wakeup": {"say_hello": CHILD_GREETING, "spoken_cues": "off", "keywords_file": FAMILY_KEYWORDS_FILE},
    "memory": {"enabled": "off", "identity_text_log": "off", "child_names": "", "identity_question": ""},
    "audio": {"dump_output_audio_raw": "0"},
    "conversation": {"ordinary_barge_in": "off"},
}


def require_tutor_config(config, profile):
    if profile not in ("child_tutor", "parent_demo"):
        raise ValueError("Unknown tutor pairing profile.")
    rebuild = ("请在 Windows 启动器中为该模式生成新的「你好里奥」配对，"
               "并将对应的配置、CA 和关键词文件更新到音箱。原配对目录可以保留。")
    if config.defaults() or config.get("realtime.openai_bridge", "profile", fallback=None) != profile:
        raise ValueError("音箱配对与当前陪练模式不兼容。" + rebuild)
    for section, pairs in TUTOR_SETTINGS.items():
        for key, value in pairs.items():
            if config.get(section, key, fallback=None) != value:
                raise ValueError(f"陪练音箱配置不兼容（{section}.{key}）。" + rebuild)
    for key in ("server", "server_url", "device_id", "device_secret", "device_secret_file"):
        if config.get("memory", key, fallback=""):
            raise ValueError(f"陪练配置不应包含家庭记忆设置（memory.{key}）。" + rebuild)


def require_child_config(config):
    require_tutor_config(config, "child_tutor")


def default_directory(child_tutor=False, parent_demo=False):
    # New household profiles are written beside pre-wake-word pairings, so a
    # roll-forward cannot overwrite a working set of certificates or settings.
    suffix = "-child-tutor-liao" if child_tutor else "-parent-demo-liao" if parent_demo else ""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "XiaoAI-OpenAI" / ("pairing" + suffix)
    return Path.home() / ".config" / ("xiaoai-openai" + suffix)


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


def make_files(directory, address, template, tutor_profile=None):
    config = configparser.ConfigParser(interpolation=None, strict=False,
                                       inline_comment_prefixes=("#", ";"))
    with template.open(encoding="utf-8-sig") as source:
        config.read_file(source)
    if tutor_profile:
        # The native INI reader does not inherit [DEFAULT]. Do not carry its
        # arbitrary legacy values, which can contain a family alias or token.
        config.defaults().clear()
    for section in ("realtime", "wakeup"):
        if not config.has_section(section):
            config.add_section(section)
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
    if tutor_profile:
        # A base profile can include a real household roster, URL, device
        # credentials and a custom question. Discard this section altogether.
        config.remove_section("memory")
        for section, values in TUTOR_SETTINGS.items():
            if not config.has_section(section):
                config.add_section(section)
            config[section].update(values)
        config["realtime"]["bot_name"] = "AI English helper"
        config["realtime"]["system_role"] = "You are an AI English helper for a young learner. Never ask for personal details."
        config["realtime"]["speaking_style"] = "Use short, friendly sentences and wait for the learner."
        config["realtime.openai_bridge"]["profile"] = tutor_profile
        require_tutor_config(config, tutor_profile)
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
    parser.add_argument("--out", type=Path,
                        help="new private output directory")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--child-tutor", action="store_true",
                          help="create a child English tutor pairing with the household wake phrase")
    profiles.add_argument("--parent-demo", action="store_true",
                          help="create a separate adult-only demonstration pairing with the same wake phrase")
    parser.add_argument("--base-config", type=Path,
                        default=Path(__file__).resolve().parents[1] / "xiaoai-plus/config.ini.example",
                        help="optional existing device config to preserve audio and wake settings")
    args = parser.parse_args()
    local_nets = [ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if not any(args.computer_ip in network for network in local_nets):
        parser.error("choose this computer's private LAN IPv4 address")
    os.umask(0o077)
    tutor_profile = "child_tutor" if args.child_tutor else "parent_demo" if args.parent_demo else None
    target = (args.out or default_directory(child_tutor=args.child_tutor,
                                             parent_demo=args.parent_demo)).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        create_private_directory(target)
    except FileExistsError:
        parser.error("output directory already exists; choose a new --out to create a separate identity")
    try:
        make_files(target, args.computer_ip, args.base_config, tutor_profile=tutor_profile)
    except Exception:
        # This invocation created the directory. Clean only its known outputs.
        for name in ("config.ini", "bridge.token", "bridge.crt", "bridge.key", "openai-bridge-ca.crt"):
            (target / name).unlink(missing_ok=True)
        target.rmdir()
        raise
    print(f"Created bridge credentials and speaker configuration in {target}")


if __name__ == "__main__":
    main()
