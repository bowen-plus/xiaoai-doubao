# 在 Windows 10 上使用 OpenAI 语音

你可以先在电脑上直接对话。有兼容的小爱音箱后，同一台电脑也能负责把音箱的声音传给 OpenAI，再把回答送回音箱。

## 第一次打开

1. 下载并**全部解压** Windows 版本。打开 `openai-bridge` 文件夹，双击 **Start-Windows.cmd**。[下载 Windows 版 ZIP](https://github.com/bowen-plus/xiaoai-doubao/archive/refs/heads/openai-realtime-windows.zip)
2. 首次需要 **Python 3.10 或更高版本**。如果启动器提示找不到 Python，普通 64 位 Intel 或 AMD 电脑可安装官方 Python 3.13 的 **Windows installer (64-bit)**，然后重新双击启动器。首次安装项目组件需要联网。[Python 官方下载](https://www.python.org/downloads/windows/)
3. 选 **1** 检查 API，按提示在本机输入 OpenAI Platform 项目密钥。窗口会隐藏输入。看到 **OpenAI Realtime OK** 表示该密钥和网络在此刻能建立实时语音会话。自检不打开麦克风，也不要求模型生成回答。
4. 选 **2** 直接对话。第一次按回车开始说话，第二次按回车发送；回答播完后可以接着问。例如，先说「我们用英语聊聊我的工作」，然后说「把你刚才的问题说慢一点」。在等待或录音时按 **Q** 退出。实际对话按 API 用量计费。

如果电脑有多支麦克风、USB 耳机或蓝牙音箱，先在 Windows「设置 → 系统 → 声音」选好默认输入和输出。麦克风无法打开时，检查「设置 → 隐私 → 麦克风 → 允许桌面应用访问麦克风」。[微软麦克风权限说明](https://support.microsoft.com/en-us/windows/turn-on-app-permissions-for-your-microphone-in-windows-94991183-f69d-b4cf-4679-c98ca45f577a)

## 能用 ChatGPT，还要设置代理吗？

**先保留现有设置。** Windows 版默认读取受支持的系统代理和环境变量，没有适用的代理时直接连接。自检成功即可开始对话。网页可以聊天和 API 项目可以实时通话分别验证；API 余额以 OpenAI Platform 的账单为准。[API 账单](https://platform.openai.com/settings/organization/billing/overview)

| 自检结果 | 下一步 |
| --- | --- |
| `OpenAI Realtime OK` | 保持现有网络，选 2 对话 |
| 连接超时，但浏览器能聊天 | 如果代理只供浏览器插件使用，或系统依赖 PAC 自动脚本，选菜单 4，再选 3，填入 Clash 设置里显示的 HTTP 或混合端口数字。程序会自动组成 `http://127.0.0.1:端口`，订阅链接留在 Clash 里 |
| OpenAI 返回 401 | 核对本机输入的 API 项目密钥 |
| OpenAI 返回 403 | 核对 API 项目权限、模型访问和实际使用地区 |
| OpenAI 返回 429 | 查看 API 项目账单、余额及请求频率 |

程序连接 OpenAI 官方 API。OpenAI 公布的支持地区名单未包含中国大陆，从未支持的地区访问可能导致账号停用。网络自检只能判断当前连接和项目配置能否建立会话。[官方支持地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories)

## 将已经配置的小爱音箱接入这台电脑

选 **3** 启动小爱音箱中转。首次按提示选择或填写 **Windows 电脑的家庭局域网 IPv4 地址**，例如 `192.168.1.20`。Windows 网络设置或 `ipconfig` 可查看实际地址。默认配对目录是 `%LOCALAPPDATA%\XiaoAI-OpenAI\pairing`。音箱应用只需要其中的 `config.ini` 和 `openai-bridge-ca.crt`，API Key、TLS 私钥和 Clash 订阅留在电脑上。已有本分支对应应用的音箱可使用新的配对配置连接 Windows 主机。

音箱和电脑需要在可互访的家庭网络内。若 Windows 防火墙提示 Python 接收入站连接，仅允许家庭使用的「专用网络」。中转监听电脑的 TCP 8765 端口。使用音箱时让电脑保持唤醒，中转窗口保持运行。电脑到 OpenAI 使用本机网络，Clash 可以保持关闭「允许局域网连接」。

### 已装豆包版，准备更新音箱应用

原项目验证的设备是小米智能音箱 Pro **OH2P，固件 1.62.2**。旧豆包程序需要换成本分支构建的音箱应用。运行电脑自检和电脑语音均可跳过本节。

若音箱**已安装原项目并具备管理连接**，可在同一台 Windows 电脑的 WSL2 Linux 中构建和更新应用。下面的操作需要 WSL 中可用的 Git、Make、Python 3、OpenSSH 客户端和支持 Linux 容器的 Docker。建议在 Linux 主目录检出本分支，保留脚本的 LF 换行。

```bash
cd ~
git -c core.autocrlf=false clone -b openai-realtime-windows https://github.com/bowen-plus/xiaoai-doubao.git
cd xiaoai-doubao
make -C xiaoai-plus/toolchain build-sherpa-static
make -C xiaoai-plus/toolchain compile
test -s xiaoai-plus/build-armv7/xiaoai_plus_speaker && bash xiaoai-plus/toolchain/package-release.sh
```

在 WSL 中把配对所需的两个文件复制到 Linux 私有目录。先把第一行替换为菜单 3 显示的实际 Windows 配对目录；若重新配对，请重新复制。

```bash
pairing=$(wslpath 'C:\Users\你的用户名\AppData\Local\XiaoAI-OpenAI\pairing')
pairdir="$HOME/.config/xiaoai-bridge-update"
install -d -m 700 "$pairdir"
install -m 600 "$pairing/config.ini" "$pairing/openai-bridge-ca.crt" "$pairdir/"
```

从仓库根目录检查准备好的应用包。把音箱 IP、**先前已经授权的管理私钥**和**先前已核对的 SSH 主机记录**换成自己的值。应用包名沿用原仓库命名。

```bash
speaker_ip=192.168.1.30
package=dist/xiaoai-doubao-oh2p-v0.1.0.tar.gz
package_sha=$(sha256sum "$package" | cut -d ' ' -f1)
args=(--host "$speaker_ip" --key "$HOME/.ssh/xiaoai_doubao_rsa" --known-hosts "$HOME/.ssh/known_hosts"
      --package "$package" --package-sha "$package_sha"
      --openai-bridge-config "$pairdir/config.ini" --bridge-ca "$pairdir/openai-bridge-ca.crt")
bash setup/09-install.sh "${args[@]}" --check-only
```

上述命令对音箱做只读检查。确认结果后，手动把最后的 `--check-only` 改成 `--execute` 才会更新应用。保持 Windows 上的菜单 3 运行，再用原来的「豆包豆包」唤醒词试两轮对话。若准备给儿童使用，请先阅读 OpenAI 的未成年人数据要求，特别是处理 13 岁以下儿童个人数据前的零数据保留要求。[OpenAI 未成年人 API 指引](https://developers.openai.com/api/docs/guides/safety-checks/under-18-api-guidance)
