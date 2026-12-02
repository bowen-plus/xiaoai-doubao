"""Interactive launcher for a Windows workstation."""

import configparser
import getpass
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import sys

from prepare import default_directory, require_tutor_config


HERE = Path(__file__).resolve().parent
PRIVATE_NETS = tuple(ipaddress.IPv4Network(cidr) for cidr in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def bundled():
    executable = Path(sys.executable).resolve()
    return (os.environ.get("XIAOAI_BUNDLED") == "1" and executable.name.lower() == "python.exe"
            and executable.parent == (HERE.parent / "runtime").resolve())


def project_python():
    if bundled():
        return Path(sys.executable)
    return HERE / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args, env=None, interpreter=None):
    return subprocess.run([interpreter or project_python(), "-X", "utf8", *args], cwd=HERE, env=env).returncode


def check_requirements(mode):
    if bundled():
        return 0
    files = ["requirements.txt"]
    if mode in ("voice", "child", "test"):
        files.append("requirements-pc.txt")
    if mode in ("bridge", "test"):
        files.append("requirements-pairing.txt")
    switches = [arg for filename in files for arg in ("-r", filename)]
    install_env = os.environ.copy()
    install_env.pop("OPENAI_API_KEY", None)
    install_env.pop("BRIDGE_TOKEN", None)
    if not project_python().exists():
        print("正在建立本项目专用的 Python 环境。", flush=True)
        code = run("-m", "venv", str(HERE / ".venv"), env=install_env, interpreter=sys.executable)
        if code:
            return code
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
    profile = env["XIAOAI_TUTOR_PROFILE"]
    if profile not in ("child_tutor", "parent_demo"):
        raise ValueError("未知的音箱陪练模式。")
    child = profile == "child_tutor"
    override = "XIAOAI_CHILD_PAIRING_DIR" if child else "XIAOAI_PAIRING_DIR"
    directory = Path(env.get(override) or default_directory(child_tutor=child, parent_demo=not child)).resolve()
    if not directory.exists():
        addresses = local_addresses()
        print("在 Windows「设置 → 网络和 Internet → 属性」中查看与音箱同网的 IPv4 地址。")
        if addresses:
            print("这台电脑的候选地址：" + "、".join(addresses))
        host = input("输入电脑的家庭局域网 IPv4 地址：").strip()
        flag = "--child-tutor" if child else "--parent-demo"
        if run("prepare.py", host, "--out", str(directory), flag):
            return None
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    with (directory / "config.ini").open(encoding="utf-8") as handle:
        config.read_file(handle)
    try:
        require_tutor_config(config, profile)
    except ValueError as error:
        # The validator reports only well-known setting names. Never display
        # configparser errors, which can contain lines from a private INI.
        print(error)
        if env.get(override):
            print("请移除 " + override + " 或将它指向新的配对目录。")
        else:
            print("如果此目录已经用于旧配置，可以将 " + override + " 指向新目录后重试。")
        return None
    section = config["realtime.openai_bridge"]
    token = (directory / "bridge.token").read_text(encoding="ascii").strip()
    if section["token"] != token:
        raise ValueError("配对文件中的令牌不一致。请使用同一次生成的文件。")
    print("音箱配对文件：" + str(directory / "config.ini") + " 和 " + str(directory / "openai-bridge-ca.crt"))
    print("请用这套配对配置和含「你好里奥」关键词的应用包更新音箱。中转运行时请保持窗口打开。")
    return dict(env, BRIDGE_HOST=section["host"], BRIDGE_PORT=section["port"],
                BRIDGE_CERT=str(directory / "bridge.crt"), BRIDGE_KEY=str(directory / "bridge.key"),
                BRIDGE_TOKEN=token)


def approve_child_session():
    print("请家长先阅读。在线老师会把孩子的声音和问题发送给 OpenAI，以便回答。"
          "Windows 端不会把录音和对话文字保存成文件。")
    print("向 API 提交 13 岁以下儿童的个人数据前，应先为所用项目启用零数据保留（ZDR）。"
          "请家长核实此项目的实时语音及所用转写服务均已覆盖。"
          "持有 API Key 或自检成功都无法证明已启用 ZDR。")
    print("官方指引：https://developers.openai.com/api/docs/guides/safety-checks/under-18-api-guidance")
    print("若尚未核实，可用选项 6 让孩子离线练习，或选 2 由家长代说。")
    try:
        return input("家长已核实并同意本次使用，请输入「已核实ZDR」；按回车返回：").strip().upper() == "已核实ZDR"
    except EOFError:
        return False


def session_profile(mode):
    if mode == "bridge":
        print("本次音箱使用者：1  仅家长代说试教   2  孩子在家长陪同下直接对话")
        choice = input("请选择，或按回车返回：").strip()
        if choice not in ("1", "2"):
            return None
        child = choice == "2"
    else:
        child = mode == "child"
    if child:
        if approve_child_session():
            return "child_tutor"
        print("已退出在线儿童模式。家长代说可选 2，孩子离线练习可选 6。")
        return None
    print("家长代说试教：请由成年人单独在麦克风前说话，使用虚构或匿名的题目。"
          "例如「小熊有三块积木，再放两块有几块？」请省略孩子姓名、学校等资料。")
    return "parent_demo"


def main(mode):
    menu = mode == "menu"
    actions = {"1": "check", "2": "voice", "3": "bridge", "5": "child", "6": "local"}
    installed = set()
    key = ""
    proxy = os.environ.get("OPENAI_PROXY_URL", "").strip()
    while True:
        if menu:
            print("\n1  检查 OpenAI API 连接\n2  家长代说试教（电脑麦克风）"
                  "\n3  启动小爱音箱家庭中转\n4  修改本次运行的网络设置"
                  "\n5  孩子与在线老师对话（需家长确认）"
                  "\n6  本机离线启蒙练习（孩子可直接用，无需 API，不录音）\n0  退出")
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
            if mode == "local":
                offline_env = os.environ.copy()
                for name in ("OPENAI_API_KEY", "BRIDGE_TOKEN", "XIAOAI_CHILD_ZDR_CONFIRMED"):
                    offline_env.pop(name, None)
                result = run("local_tutor.py", interpreter=sys.executable, env=offline_env)
                if menu:
                    continue
                return result
            profile = None
            if mode in ("child", "voice", "bridge"):
                profile = session_profile(mode)
                if profile is None:
                    if menu:
                        continue
                    return 1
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
                key = os.environ.get("OPENAI_API_KEY", "").strip()
            if not key:
                key = getpass.getpass("输入 OpenAI Platform 的 API Key（隐藏输入，仅本次窗口有效）：").strip()
            if not key:
                print("需要填写 API Key 才能连接。")
                if menu:
                    continue
                return 1
            env = dict(os.environ, OPENAI_API_KEY=key, OPENAI_PROXY_URL=proxy)
            env.pop("XIAOAI_CHILD_ZDR_CONFIRMED", None)
            env.pop("XIAOAI_TUTOR_PROFILE", None)
            if profile:
                env["XIAOAI_TUTOR_PROFILE"] = profile
            if profile == "child_tutor":
                env["XIAOAI_CHILD_ZDR_CONFIRMED"] = "1"
            if mode == "bridge":
                env = speaker_environment(env)
                result = run("bridge.py", env=env) if env else 1
            elif mode in ("voice", "child"):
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
