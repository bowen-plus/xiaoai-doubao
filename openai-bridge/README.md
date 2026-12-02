# 在 Mac 上给小爱音箱接入 OpenAI 实时语音

使用 Windows 10 的电脑请打开 [Windows 10 使用指南](WINDOWS.md)，可直接运行自检、电脑语音对话或局域网中转。

音箱负责唤醒、收音和播放。Mac 上的中转程序接收家庭局域网内的加密语音连接，再访问 OpenAI Realtime API。只有 Mac 持有 OpenAI API Key。关掉中转、让 Mac 睡眠或将 Mac 带离家中，都会中断这个语音模式。

原项目验证的硬件是**小米智能音箱 Pro，型号 OH2P，固件 1.62.2**。本分支提供应用源码，已做离线测试，仍需真机验证。第一步可以单独在 Mac 上完成。

## 1. 在 Mac 上检查 API 和网络

在本分支的仓库根目录打开终端，使用 Python 3.10 或以上版本。下面的输入密钥命令适用于 macOS 默认的 zsh，粘贴时屏幕会隐藏密钥。

```zsh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r openai-bridge/requirements.txt
read -rs 'OPENAI_API_KEY?请输入 OpenAI Platform 项目 API Key，然后按回车：'
echo
export OPENAI_API_KEY
```

直连时运行 `unset OPENAI_PROXY_URL`。如果你在受支持的地区使用 Clash Verge，可从 Clash 的「设置」查看 HTTP 或混合代理端口。把下面示例中的 `7897` 换成实际端口。订阅链接留在 Clash 里，Mac 上的中转只需访问本机端口，Clash 可以保持关闭「允许局域网连接」。

```zsh
export OPENAI_PROXY_URL=http://127.0.0.1:7897
```

检查将连接正式 API，并等待服务端确认语音模型、声音和转写配置。它不打开麦克风，也不请求生成语音。

```zsh
python openai-bridge/bridge.py --check-upstream
```

看到 `OpenAI Realtime OK`，说明这台 Mac 此刻可以建立该配置的实时会话。默认对话模型是 `gpt-realtime-2.1-mini`，输入转写使用 `gpt-transcribe`。可通过 `OPENAI_REALTIME_MODEL`、`OPENAI_REALTIME_VOICE` 调整对话模型和声音，在启动前重新检查即可。

| 提示 | 优先检查 |
| --- | --- |
| 代理连接失败或 407 | Clash 是否正在运行、本地 HTTP 或混合端口，以及代理鉴权 |
| OpenAI 返回 401 | 项目密钥是否有效 |
| OpenAI 返回 403 | 项目权限和实际使用地是否受支持 |
| OpenAI 返回 429 | API 项目余额、账单和速率限制 |
| 配置被拒绝 | 该 API 项目可用的实时模型、声音和转写模型 |

中国大陆目前不在 OpenAI 官方支持地区名单中，从未支持的地区访问服务可能导致账号暂停。ChatGPT 和 API 平台分别计费，项目可用额度以 API 平台显示为准。[服务地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories) · [API 账单](https://platform.openai.com/settings/organization/billing/overview)

## 2. 启动家庭局域网中转

让音箱和 Mac 连接可互访的同一家庭网络。在 Mac「系统设置 → 网络」中查看 Wi-Fi 或以太网的 IPv4 地址，建议给 Mac 保留这个地址。在刚才的终端执行以下命令，把第一行换成 Mac 的实际地址。

```zsh
export BRIDGE_HOST=192.168.1.20
python openai-bridge/prepare.py "$BRIDGE_HOST"
bridge_dir="$HOME/.config/xiaoai-openai"
export BRIDGE_CERT="$bridge_dir/bridge.crt"
export BRIDGE_KEY="$bridge_dir/bridge.key"
export BRIDGE_TOKEN="$(cat "$bridge_dir/bridge.token")"
python openai-bridge/bridge.py
```

中转监听 Mac 家庭网络地址的 TCP 8765 端口。如果 macOS 防火墙询问是否允许 Python 接收入站连接，需要允许家庭网络内的音箱连接。此端口只供家庭网络使用。Mac 每次重新打开终端后需要重新设置上述环境变量，然后启动中转；首次生成的文件可以继续使用。手动终止服务请按 Control-C。

`prepare.py` 会为音箱生成独立的连接令牌、信任证书和完整的 `config.ini`，并为 Mac 生成 TLS 证书和私钥。默认配置开启中文或英文对话，保留「豆包豆包」本地唤醒词，关闭家庭记忆。如音箱已有自定义音量、唤醒或记忆设置，可在首次运行时附加 `--base-config /路径/现有配置.ini`，生成器会保留这些设置。更换局域网地址或服务证书到期后，使用 `--out` 生成一套新配置，同时更新两端。Mac 私钥与 OpenAI Key 只保存在 Mac 上。

## 3. 对已安装原项目的音箱更新应用

这一步适用于已经装好原项目、已有正常应用管理权限的 OH2P。未改装的音箱可以先完成第 1 步验证。原发布页里的旧二进制只支持豆包。需要在已启动 Docker 的 Mac 上，从**本分支**根目录构建 ARM 应用及安装包。

```zsh
make -C xiaoai-plus/toolchain build-sherpa-static
make -C xiaoai-plus/toolchain compile
test -s xiaoai-plus/build-armv7/xiaoai_plus_speaker && bash xiaoai-plus/toolchain/package-release.sh
```

在新的终端从仓库根目录执行以下只读检查。把 `speaker_ip` 换成**音箱**的局域网地址，与前面的 Mac 地址是两台设备。命令复用该音箱已有的管理连接和受信任的主机记录。

```zsh
speaker_ip=192.168.1.30
bridge_dir="$HOME/.config/xiaoai-openai"
package=dist/xiaoai-doubao-oh2p-v0.1.0.tar.gz
package_sha="$(shasum -a 256 "$package" | cut -d ' ' -f 1)"
bridge_args=(--host "$speaker_ip" --package "$package" --package-sha "$package_sha"
             --openai-bridge-config "$bridge_dir/config.ini" --bridge-ca "$bridge_dir/openai-bridge-ca.crt")
bash setup/09-install.sh "${bridge_args[@]}" --check-only
```

确认型号、已有安装、配置和自编译应用包后，需要实际更新时执行 `bash setup/09-install.sh "${bridge_args[@]}" --execute`。中转运行期间，先用成年人语音喊「豆包豆包」，再说「用英语和我聊聊今天的天气」，确认能连续对话两轮。模型切换不会自动生成新的本地唤醒词。若 Mac 自检成功、音箱却连不上，优先检查 Mac 是否睡眠、两台设备是否可互访、证书所用 IP 是否与 Mac 当前 IP 相同，以及两端是否使用同一次生成的令牌。

若将原项目用作儿童英语玩伴，请先核对未成年人数据要求，特别是处理 13 岁以下儿童个人数据前的零数据保留要求。[OpenAI 未成年人 API 指引](https://developers.openai.com/api/docs/guides/safety-checks/under-18-api-guidance)
