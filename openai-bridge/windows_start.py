"""Interactive launcher for a Windows workstation."""

import configparser
import getpass
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import sys

from prepare import default_directory


HERE = Path(__file__).resolve().parent
PRIVATE_NETS = tuple(ipaddress.IPv4Network(cidr) for cidr in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def run(*args, env=None):
    return subprocess.run([sys.executable, "-X", "utf8", *args], cwd=HERE, env=env).returncode


def check_requirements(mode):
    files = ["requirements.txt"]
    if mode in ("voice", "test"):
        files.append("requirements-pc.txt")
    if mode in ("bridge", "test"):
        files.append("requirements-pairing.txt")
    switches = [arg for filename in files for arg in ("-r", filename)]
    install_env = os.environ.copy()
    install_env.pop("OPENAI_API_KEY", None)
    install_env.pop("BRIDGE_TOKEN", None)
    return run("-m", "pip", "--disable-pip-version-check", "install",
               "--only-binary=:all:", *switches, env=install_env)


def choose_network(previous):
    print("1  使用 Windows 当前网络设置   2  直连   3  使用 Clash 的本机端口")
    choice = input("选择连接方式，按回车保留原设置：").strip()
    if choice == "1":
        return "system"
    if choice == "2":
        return "direct"
    if choice == "3":
        port = input("输入 Clash 中显示的 HTTP 或混合端口：").strip()
        if port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535:
            return "http://127.0.0.1:" + port
        print("端口应为 1 到 65535 之间的数字。")
    return previous


def local_addresses():
    try:
        records = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    hosts = {entry[4][0] for entry in records}
    return sorted(host for host in hosts if any(ipaddress.IPv4Address(host) in net for net in PRIVATE_NETS))


def speaker_environment(env):
    directory = Path(os.environ.get("XIAOAI_PAIRING_DIR") or default_directory()).resolve()
    if not directory.exists():
        addresses = local_addresses()
        print("在 Windows「设置 → 网络和 Internet → 属性」中查看与音箱同网的 IPv4 地址。")
        if addresses:
            print("这台电脑的候选地址：" + "、".join(addresses))
        host = input("输入电脑的家庭局域网 IPv4 地址：").strip()
        if run("prepare.py", host, "--out", str(directory)):
            return None
    print("音箱配对文件：" + str(directory / "config.ini") + " 和 " + str(directory / "openai-bridge-ca.crt"))
    print("请只将这两个文件用于已安装兼容应用的音箱。中转运行时请保持窗口打开。")
    config = configparser.ConfigParser(interpolation=None)
    with (directory / "config.ini").open(encoding="utf-8") as handle:
        config.read_file(handle)
    section = config["realtime.openai_bridge"]
    token = (directory / "bridge.token").read_text(encoding="ascii").strip()
    if section["token"] != token:
        raise ValueError("配对文件中的令牌不一致。请使用同一次生成的文件。")
    return dict(env, BRIDGE_HOST=section["host"], BRIDGE_PORT=section["port"],
                BRIDGE_CERT=str(directory / "bridge.crt"), BRIDGE_KEY=str(directory / "bridge.key"),
                BRIDGE_TOKEN=token)


def main(mode):
    menu = mode == "menu"
    actions = {"1": "check", "2": "voice", "3": "bridge"}
    installed = set()
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    proxy = os.environ.get("OPENAI_PROXY_URL", "").strip()
    while True:
        if menu:
            print("\n1  检查 OpenAI API 连接\n2  用电脑的麦克风和扬声器对话"
                  "\n3  启动小爱音箱家庭中转\n4  修改本次运行的网络设置\n0  退出")
            choice = input("请选择：").strip()
            if choice == "0":
                return 0
            if choice == "4":
                proxy = choose_network(proxy)
                continue
            if choice not in actions:
                print("请输入菜单中的数字。")
                continue
            mode = actions[choice]
        try:
            if mode not in installed:
                result = check_requirements(mode)
                if result:
                    print("依赖安装失败。请检查电脑能否访问 Python 包索引和当前 Python 版本。")
                    if not menu:
                        return result
                    continue
                installed.add(mode)
            if mode == "test":
                result = run("-c", "import sounddevice; print(sounddevice.get_portaudio_version()[1])")
                return result or run("-m", "unittest", "discover", "-s", str(HERE))
            if not key:
                key = getpass.getpass("输入 OpenAI Platform 的 API Key（隐藏输入，仅本次窗口有效）：").strip()
            if not key:
                print("需要填写 API Key 才能连接。")
                if menu:
                    continue
                return 1
            env = dict(os.environ, OPENAI_API_KEY=key, OPENAI_PROXY_URL=proxy)
            if mode == "bridge":
                env = speaker_environment(env)
                result = run("bridge.py", env=env) if env else 1
            elif mode == "voice":
                result = run("pc_voice.py", env=env)
            elif mode == "check":
                result = run("bridge.py", "--check-upstream", env=env)
            else:
                raise ValueError("未知的启动选项")
            if result and menu and not os.environ.get("OPENAI_API_KEY"):
                key = ""
        except KeyboardInterrupt:
            print("\n已停止。")
            result = 130
        except (OSError, ValueError, KeyError, configparser.Error) as exc:
            # Config parser errors may include the private line that failed.
            print("启动失败（" + type(exc).__name__ + "）。请检查配对文件、网络和声音设备。")
            result = 1
        if not menu:
            return result


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1].lower() if len(sys.argv) > 1 else "menu"))
    except (EOFError, KeyboardInterrupt):
        print("\n已退出。")
