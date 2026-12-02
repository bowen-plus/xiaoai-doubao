# Windows 10 家庭学习助手

**家庭里的用法**是让 Windows 10 电脑在后台保持中转运行，孩子对着小爱音箱喊 **“你好里奥”**。音箱在本地识别唤醒词，随后通过家庭 Wi-Fi 把声音发给电脑，由电脑建立 OpenAI 实时家教会话。回答从音箱播出，多轮对话期间无需重复喊唤醒词，也不需要按电脑键盘。等回答播完后说“再见”，或保持安静直到空闲计时结束，音箱回到等待唤醒。电脑可以关闭 ChatGPT 网页，但要保持开机、唤醒且中转窗口运行。

首版按原项目的**小米智能音箱 Pro（OH2P），固件 1.62.2**开发。拿到音箱后先在米家核对型号和固件。音箱尚未到手时，可以用家长的语音模拟一轮试教，或直接让孩子用数字键做本机练习。

## 第一次打开

下载 Windows x64 便携包后**全部解压**，双击最外层的 **Start-Windows.cmd**。便携包包含 Python 和语音组件，无需另装 Python。也可以下载源码，打开 `openai-bridge` 文件夹里的同名启动器。源码版需要本机有 Python 3.10 或以上版本，首次获取云端语音所需组件时需要联网。[便携包构建与下载](https://github.com/bowen-plus/xiaoai-doubao/actions/workflows/windows-openai-bridge.yml?query=branch%3Aopenai-realtime-windows) · [源码 ZIP](https://github.com/bowen-plus/xiaoai-doubao/archive/refs/heads/openai-realtime-windows.zip)

| 想做什么 | 选择 |
| --- | --- |
| 让孩子今天就开始练 | **6 · 本机离线练习**。选英语、数学或阅读，用数字键选答案。答错会得到提示。电脑只保存各类题目的练习进度，不开启麦克风，也不需要 API Key |
| 看现有网络能否用 OpenAI | **1 · 检查 API**。在本机窗口输入项目 Key；看到 `OpenAI Realtime OK` 表示能建立会话。自检不采集或生成语音 |
| 由家长演示云端家教 | **2 · 家长试教**。家长可以说「请用三块积木教加法，一次问一个问题」。孩子先听，麦克风关闭后再和家长练习，不提供孩子的真实语音或个人信息 |
| 孩子直接和云端家教说话 | **5 · 儿童直接对话**。家长先核对下述数据设置，再陪孩子使用。英语、数学、阅读均可在本次对话中按表现调整难度 |
| **喊“你好里奥”开始上课** | **3 · 家庭中转**。电脑保留此窗口，已安装配套应用和本次配对文件的音箱负责收音与播音，详见下文 |

在电脑云端语音模式，按回车开始说，第二次按回车发送，听完再继续。在等待或录音时按 **Q** 退出。打开 ChatGPT 网页并非前提，实际语音用量走 API 项目的账单。

**关于孩子的语音。** 孩子直接对话时，声音会发往 OpenAI。官方指引要求，在使用 API 处理 13 岁以下儿童个人数据前，先实施零数据保留（ZDR）。ZDR 需要 OpenAI 事先批准，并在所用组织或项目上启用。启动菜单里的家长确认只记录本次使用选择，无法开通或核验服务端的数据设置。尚未确认时，孩子可直接用第 6 项；第 2 项只由家长使用麦克风。[未成年人 API 指引](https://developers.openai.com/api/docs/guides/safety-checks/under-18-api-guidance) · [API 数据控制](https://developers.openai.com/api/docs/guides/your-data)

如果电脑有多支麦克风、USB 耳机或蓝牙音箱，先在 Windows「设置 → 系统 → 声音」选好默认输入和输出。麦克风无法打开时，检查「设置 → 隐私 → 麦克风 → 允许桌面应用访问麦克风」。[微软麦克风权限说明](https://support.microsoft.com/en-us/windows/turn-on-app-permissions-for-your-microphone-in-windows-94991183-f69d-b4cf-4679-c98ca45f577a)

## 能用 ChatGPT，还要设置代理吗？

**先保留现有设置。** Windows 版默认读取受支持的系统代理和环境变量，没有适用的代理时直接连接。自检成功即可开始对话。网页可以聊天和 API 项目可以实时通话分别验证；API 余额以 OpenAI Platform 的账单为准。[API 账单](https://platform.openai.com/settings/organization/billing/overview)

| 自检结果 | 下一步 |
| --- | --- |
| `OpenAI Realtime OK` | 保持现有网络，选 2 由家长试教 |
| 连接超时，但浏览器能聊天 | 如果代理只供浏览器插件使用，或系统依赖 PAC 自动脚本，选菜单 4，再选 3，填入 Clash 设置里显示的 HTTP 或混合端口数字。程序会自动组成 `http://127.0.0.1:端口`，订阅链接留在 Clash 里 |
| OpenAI 返回 401 | 核对本机输入的 API 项目密钥 |
| OpenAI 返回 403 | 核对 API 项目权限、模型访问和实际使用地区 |
| OpenAI 返回 429 | 查看 API 项目账单、余额及请求频率 |

程序连接 OpenAI 官方 API。OpenAI 公布的支持地区名单未包含中国大陆，从未支持的地区访问可能导致账号停用。网络自检只能判断当前连接和项目配置能否建立会话。[官方支持地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories)

## 将已经配置的小爱音箱接入这台电脑

选 **3** 启动小爱音箱中转，再选择家长示范或儿童直接对话。首次按提示填写 **Windows 电脑的家庭局域网 IPv4 地址**，例如 `192.168.1.20`。Windows 网络设置或 `ipconfig` 可查看实际地址。家长示范使用 `%LOCALAPPDATA%\XiaoAI-OpenAI\pairing-parent-demo-liao`，儿童模式使用单独的 `pairing-child-tutor-liao` 目录。请以启动器显示的实际路径为准。家庭家教配置关闭家庭记忆、身份登记及原始音频调试保存。音箱端要安装配套的应用及唤醒词文件，并使用对应目录里的 `config.ini` 和 `openai-bridge-ca.crt`。API Key、TLS 私钥和 Clash 订阅留在电脑上。

音箱和电脑需要在可互访的家庭网络内。若 Windows 防火墙提示 Python 接收入站连接，仅允许家庭使用的「专用网络」。中转监听电脑的 TCP 8765 端口。使用音箱时让电脑保持唤醒，中转窗口保持运行。电脑到 OpenAI 使用本机网络，Clash 可以保持关闭「允许局域网连接」。

### 已装豆包版，准备更新音箱应用

原项目验证的设备是小米智能音箱 Pro **OH2P，固件 1.62.2**。旧豆包程序需要换成本分支构建的音箱应用。运行电脑自检和电脑语音均可跳过本节。

**Windows 原生更新。** 若音箱已安装原项目并具备受信任的管理连接，可从成功的构建中下载 `XiaoAI-Tutor-OH2P`，解压得到 `xiaoai-tutor-oh2p.tar.gz` 和 `SHA256SUMS.txt`。请同时解压同一分支的源码 ZIP 和电脑便携包，在 PowerShell 中进入源码根目录，按实际情况修改下面的路径。需要 Windows 自带或已经安装的 OpenSSH 客户端，以及原有的管理私钥和已核对的主机指纹记录。[音箱应用构建与下载](https://github.com/bowen-plus/xiaoai-doubao/actions/workflows/oh2p-tutor-app.yml) · [源码 ZIP](https://github.com/bowen-plus/xiaoai-doubao/archive/refs/heads/openai-realtime-windows.zip)

```powershell
$python = 'C:\XiaoAI-PC\runtime\python.exe'
$appDir = 'C:\XiaoAI-OH2P'
$pair = Join-Path $env:LOCALAPPDATA 'XiaoAI-OpenAI\pairing-parent-demo-liao'
$digest = ((Get-Content (Join-Path $appDir 'SHA256SUMS.txt') -TotalCount 1) -split '\s+')[0]
$update = @('setup/speaker.py','9','--host','192.168.1.30',
  '--key',"$env:USERPROFILE\.ssh\xiaoai_doubao_rsa",'--known-hosts',"$env:USERPROFILE\.ssh\known_hosts",
  '--package',(Join-Path $appDir 'xiaoai-tutor-oh2p.tar.gz'),'--package-sha',$digest,
  '--openai-bridge-config',(Join-Path $pair 'config.ini'),'--bridge-ca',(Join-Path $pair 'openai-bridge-ca.crt'))
& $python -X utf8 @update
```

最后一行只验证本地文件；加 `--check-only` 才连接音箱做只读检查，明确准备更新时加 `--execute`。上述是由家长试音的配对目录，儿童模式请选择菜单显示的独立目录。若手里是全新出厂设备，请先核对型号、固件及应用管理状态，出厂系统不能直接运行这个应用更新包。

**在 WSL 中自行构建。** 也可以在同一台电脑的 WSL2 Linux 中构建和更新应用。下面的操作需要 WSL 中可用的 Git、Make、Python 3、OpenSSH 客户端和支持 Linux 容器的 Docker。建议在 Linux 主目录检出本分支，保留脚本的 LF 换行。

```bash
cd ~
git -c core.autocrlf=false clone -b openai-realtime-windows https://github.com/bowen-plus/xiaoai-doubao.git
cd xiaoai-doubao
make -C xiaoai-plus/toolchain build-sherpa-static
make -C xiaoai-plus/toolchain compile
test -s xiaoai-plus/build-armv7/xiaoai_plus_speaker && bash xiaoai-plus/toolchain/package-release.sh
```

在 WSL 中把配对所需的两个文件复制到 Linux 私有目录。先把第一行替换为菜单 3 显示的实际 Windows 配对目录（以下为儿童模式示例）；重新配对后要重新复制。

```bash
pairing=$(wslpath 'C:\Users\你的用户名\AppData\Local\XiaoAI-OpenAI\pairing-child-tutor-liao')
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

上述命令对音箱做只读检查。确认结果后，手动把最后的 `--check-only` 改成 `--execute` 才会更新应用。第一次由家长选择示范模式，在孩子不靠近麦克风时试音：喊 **“你好里奥”**，等唤醒反馈，再说“请给我出一道加法题”，接着回答它的问题。等它说完，再说“再见”；重新喊唤醒词可以开始新的会话。真实音箱的唤醒距离、孩子轻声或带口音时的命中率，需要在家庭环境中试听。
