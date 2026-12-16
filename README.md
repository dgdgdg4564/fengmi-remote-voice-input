# 峰米投影仪蓝牙语音遥控器 → Windows 电脑语音输入

把峰米 S5（Fengmi S5 / peppa，Android 9，Amlogic T982）原装蓝牙语音遥控器（RF464A）接到 Windows 11 电脑上当「按住说话、松手出字」的语音输入法。

**硬前提**：投影仪平时不开机。整个方案不依赖投影仪在线——遥控器语音帧本来就是标准 mSBC 编码，直接在电脑侧抓包、解码、识别。

## 它是怎么工作的

```
遥控器 ──BLE──▶ 电脑蓝牙适配器 ──USB──▶ USBPcap 抓包
                                              │
                                  HCI ACL → L2CAP → ATT 解析
                                              │
                              60 字节语音帧（[0]=0x01, [1]=序号, [2]=0xAD, ..., [6:59] 载荷）
                                              │
                                  ffmpeg -f sbc 解码 → 16kHz 单声道 PCM
                                              │
                          ┌───────────────────┴───────────────────┐
                   云端版（推荐）                            本地版
              腾讯云「一句话识别」                      sherpa-onnx + SenseVoice
                每月 5000 次免费、约 0.5s                离线、约 300-400MB 内存
                          └───────────────────┬───────────────────┘
                                              │
                                 Win32 SendInput 上屏（打字 + 回退删字）
```

抓到的每一帧语音是 60 字节：`[0]=0x01`，`[1]=序号`，`[2]=0xAD`，`[3]=0`，`[4]=0`，`[5]=CRC`，`[6..59]` 为载荷；取 `v[2:59]`（57 字节）就是标准 mSBC 帧，可直接喂给 `ffmpeg -f sbc`。

## 文件说明

| 文件 | 作用 |
|---|---|
| `voice_daemon_cloud.py` | 常驻程序·云端版：抓包→ffmpeg 解码→腾讯云一句话识别→上屏。内存约 34MB |
| `voice_daemon_local.py` | 常驻程序·本地版：抓包→ffmpeg 解码→SenseVoice(sherpa-onnx)识别→上屏。离线可用，需另外下载模型 |
| `tencent_asr.py` | 腾讯云一句话识别封装（读 `tencent_secret.json` 或环境变量 `FENGMI_TENCENT_SECRET`） |
| `parse_pcap.py` | USBPcap pcap 解析（USBPcap 负载 → HCI ACL → L2CAP → ATT） |
| `hotwords.txt` | 英文热词纠错表：每行一个规范词，或 `错词=正确词` |

## 依赖

- Windows 10/11，管理员权限（USBPcap 需要）
- Python 3.10+
- [USBPcap](https://github.com/desowin/usbpcap)（默认路径 `C:\Program Files\USBPcap\USBPcapCMD.exe`，可用环境变量 `USBPcapCMD` 覆盖）
- ffmpeg（默认找 `C:\Program Files\ffmpeg\bin\ffmpeg.exe`，可用环境变量 `FENGMI_FFMPEG` 覆盖）
- 云端版：`pip install tencentcloud-sdk-python-asr`
- 本地版：`pip install sherpa-onnx numpy`，并下载 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` 的 `model.int8.onnx` 与 `tokens.txt` 到 `asr/sensevoice/`（或用环境变量 `FENGMI_SENSEVOICE_DIR` 指定）

## 快速开始

### 1. 云端版（内存小）

在腾讯云开通「语音识别」，并建议给一个只带 `QcloudASRFullAccess` 权限的子账号建 API 密钥，然后新建 `tencent_secret.json` 放在同目录（或环境变量 `FENGMI_TENCENT_SECRET` 指向它）：

```json
{"secretId": "你的 SecretId", "secretKey": "你的 SecretKey", "region": "ap-shanghai"}
```

```powershell
# 管理员 PowerShell
python voice_daemon_cloud.py
```

### 2. 本地版（离线）

把 SenseVoice int8 模型放到 `asr/sensevoice/`（`model.int8.onnx` + `tokens.txt`），然后管理员 PowerShell：

```powershell
python voice_daemon_local.py
```

### 3. 使用

1. 确认遥控器已经和电脑配对（不再是连到投影仪）。
2. 按住遥控器语音键说话，松开约 0.25 秒静音即自动结束并识别、上屏。
3. 热词纠错直接改 `hotwords.txt` 即可（改完重启守护进程生效）。

## 已知限制

- 针对峰米 S5 / RF464A 的帧格式写的；其他遥控器若帧头不同需调整 `parse_att` 后的 `0xAD` 判定。
- 需要遥控器已连接到电脑、USBPcap 驱动已安装、以管理员运行。
- 解码依赖系统里 `USBPcapCMD.exe` 的命名管道模式（`-o \\.\pipe\fengmi_voice`）。
- 云端版每月免费额度 5000 次，用完后服务会停止（不会自动扣费，需关闭后付费）。
- 语音只在内存中处理：云端版会上传至腾讯云识别，本地版完全离线。

## 隐私与合规

- 仓库**不包含**任何密钥、抓包、录音或日志。
- 仅供个人学习与折腾使用；请自行遵守当地法律法规及设备相关协议。

## License

MIT