"""Create the private configuration for one speaker and its Mac bridge."""

import argparse
import configparser
import ipaddress
import os
from pathlib import Path
import secrets
import subprocess
import tempfile


def make_files(directory, address, template):
    config = configparser.ConfigParser(interpolation=None, strict=False,
                                       inline_comment_prefixes=("#", ";"))
    with template.open(encoding="utf-8") as source:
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
    with (directory / "config.ini").open("w", encoding="utf-8") as output:
        config.write(output)
    (directory / "bridge.token").write_text(token + "\n", encoding="ascii")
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
    parser.add_argument("mac_ip", type=ipaddress.IPv4Address, help="Mac Wi-Fi or Ethernet IPv4")
    parser.add_argument("--out", type=Path, default=Path.home() / ".config" / "xiaoai-openai",
                        help="new private output directory")
    parser.add_argument("--base-config", type=Path,
                        default=Path(__file__).resolve().parents[1] / "xiaoai-plus/config.ini.example",
                        help="optional existing device config to preserve audio and wake settings")
    args = parser.parse_args()
    local_nets = [ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if not any(args.mac_ip in network for network in local_nets):
        parser.error("choose the Mac's private LAN IPv4 address")
    os.umask(0o077)
    target = args.out.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        parser.error("output directory already exists; choose a new --out to create a separate identity")
    try:
        make_files(target, args.mac_ip, args.base_config)
    except Exception:
        # This invocation created the directory. Clean only its known outputs.
        for name in ("config.ini", "bridge.token", "bridge.crt", "bridge.key", "openai-bridge-ca.crt"):
            (target / name).unlink(missing_ok=True)
        target.rmdir()
        raise
    print(f"Created Mac credentials and speaker configuration in {target}")


if __name__ == "__main__":
    main()
