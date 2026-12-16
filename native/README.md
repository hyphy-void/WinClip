# WinClip 开发文档

默认构建支持在同一块蓝牙适配器上使用 FreeClip 和其他蓝牙设备。请从[构建与安装](usb/README.md#从源码构建)开始。蓝牙共享原理见[同一块蓝牙芯片如何共享](usb/README.md#同一块蓝牙芯片如何共享)。

## 旧双驱动版

以下记录和命令仅适用于旧版。它使用 L2hcAudio 虚拟扬声器和 L2hcBth 蓝牙驱动。两者均为未签名开发包，安装和重启前请先阅读[一次性启动与回滚说明](install/README.md)。请勿同时启动其他版本的 WinClip。

## 真机记录

2026-12-14，MediaTek 适配器保持 BTHUSB，仅替换 FreeClip 2 的立体声子设备。系统报告需要重启时，实际设备栈仍是 BthA2dp。单独停启该子设备后，确认栈中出现 L2hcBth，且原生接口计数为 1。单看设备名称和服务配置无法判断新驱动是否已经运行。

耳机返回 L2HC 2.0，SEID 27，媒体 MTU 895。96 kHz、24 bit 双声道测试音持续 65 秒，共 6500 帧，其中 640 kbps 2510 帧，960 kbps 3990 帧。第 1000 帧结束预热，第 3169 帧降档，第 4679 帧回升。试听确认音符清楚重复。帧计数来自发送端，不能据此推断耳机端零丢包。

### 蓝牙共存

同一适配器上的 Bose QC45 使用原厂 BthA2dp。连续 125 次约每秒一次的经典蓝牙查询均显示 Bose 与 FreeClip 2 在线。Bose 播放和暂停时都能听到 FreeClip 2 的三音符。连接采样无法排除短暂中断，也不能验证两路声音。

系统回环只打开启动时的默认输出。Bose 接入后默认输出从 Realtek 切到 Bose，须重开采集。重开后的首轮 60 秒双耳机音乐测试中，6002 帧非静音，只有 296 帧处于 960 kbps，降档 3 次。试听反馈 Bose 有声而 FreeClip 2 无声。不能把非静音计数当作解码成功，也不能据此宣称双路持续 960 kbps。

随后在同一条流内每 12 秒先发送测试音，再转发系统音乐。96 秒共 9600 帧，640 kbps 占 9141 帧，960 kbps 占 459 帧，降档 6 次，回升 5 次，采集丢帧计数为零。试听确认两种声音均清楚连续。这一轮验证了双路并发时的自适应回退，首轮无声的原因尚未确定。

保持 Bose 连接并暂停其音乐，改用本地 96 kHz、24 bit 双声道 WAV 直接输入。90 秒内前 1000 帧为 640 kbps，后 8000 帧连续 960 kbps，无降档，待发送包数峰值为 8。86 次查询均显示两副耳机在线，试听确认旋律清晰连续。该对照同时改变了音源与 Bose 的播放状态，无法单独确定拥塞原因。

同一乐段以 50% 发送增益复测 60 秒，960 kbps 累计 34.90 秒，640 kbps 累计 25.10 秒（含预热）。第 1845 帧降档，第 3355 帧回升。发送增益仅作用于本次乐段，未改系统音量。测试后恢复 FreeClip 2 的 BthA2dp 并移除测试包，两副耳机仍在线。

### 虚拟端点和后台重连

同机加载 L2hcAudio 和 L2hcBth 后，Windows 默认多媒体输出从 Bose 自动转到 L2HC Audio。首轮后台会话发送 6476 帧，采集丢帧计数为零，自动降档和回升各两次。正常停止后恢复 Bose，重新启动后自动转回虚拟端点。

电脑端仅断开 FreeClip 2 后，后台收到设备不可用错误，约 4.5 秒后重新完成 START 并恢复默认媒体输出，10 秒后升至 960 kbps。每秒一次的 100 次查询中 Bose 均在线。通话默认设备由 Windows 在断开时切到 Bose，媒体恢复时未同步切回，尚未验证通话。

重连后播放固定电平信号，分别将音量调至 50%、85%、静音、解除静音。编码前 PCM 的均方根幅度约为 0.00474、0.01198、0、0.01198。使用 Windows 默认输出播放拨弦乐，试听确认音量、静音与恢复正常。

另一次耳机离线约 57 秒，恢复蓝牙连接后前三次开通音频通道返回 WinError 71，后台第四次成功，距蓝牙上线约 21 秒。此后 29.57 秒内完成 1000 帧预热及 1957 帧 960 kbps 发送，采集丢帧计数为零。停止后台并移除两个临时驱动包后，两副耳机仍在线，默认播放和通话端点及其音量与测试前一致。未进行重启登录测试。

## 构建和复现

从仓库根目录在 PowerShell 7.4+ 下运行。依赖 VS 2026 x64 C++ Build Tools、Windows SDK 10.0.26100.0、Git、Python、CMake。首次构建会准备 venv，下载固定版本并校验 SHA256 的 WDK NuGet 包，检出固定版本 SysVAD。已有本地缓存可用第二条命令。构建不会安装设备。

```powershell
.\native\build.ps1
.\native\build.ps1 -Offline
.\Native-L2HC.cmd status
.\build\native\install\l2hc-install.exe list
.\build\native\install\l2hc-install.exe check
```

`check` 核对两套驱动的文件与本次构建是否一致。需要旧版托盘和安装包时，按[Python 桌面版说明](desktop/README.md)运行 `.\native\desktop\build.ps1`。构建过程不创建或导入证书。

## 软件分层

| 层 | 实现和验证范围 |
| --- | --- |
| 蓝牙子设备 | `bth/profile.c` 为 BTHENUM 的音频接收端子设备提供 KMDF 1.33 功能驱动。通过 [BthPort 的 L2CAP 接口](https://learn.microsoft.com/windows-hardware/drivers/bluetooth/) 访问已配对的目标，保留蓝牙适配器的驱动。没有直接访问 USB、下载固件或读取系统配对密钥。 |
| 传输 | `bth/requests.h` 将缓冲 IOCTL 映射到 [BRB Ping](https://learn.microsoft.com/windows-hardware/drivers/ddi/bthddi/ns-bthddi-_brb_l2ca_ping)、AVDTP PSM 25 开通、收发与关闭。一次只允许一个客户端连接，槽位 0、1 分别承载信令与媒体。并发收发使用重叠 I/O。 |
| [Hiecho](hiecho/README.md) | 临时注册 FE35，发送 44 字节上限以内的命令。最终成功条件是可用的 L2HC SEID。Windows 上的 SDP 及 WinUSB 对照结果分开记录。 |
| [协议](protocol/README.md) | 复用纯 C DLL 和自适应控制。当前用应用层未完成写入数观察压力，不能把它等同于控制器 ACL 队列。 |
| [音频端点](audio/README.md) | 默认使用 SysVAD WaveRT 立体声输出，Windows 共享混音后回环至 96 kHz PCM24。需分发 SysVAD 许可证。没有音频文件落盘。 |
| [安装与回滚](install/README.md) | 仅绑定用户明确指定的 FreeClip 2 Audio Sink 实例。避免按共享的 110B ID 全局更新。安装验收需要在专用测试机上进行。 |
| 后台进程 | `session.py` 和 `agent.pyw` 在登录用户会话中运行，失败后以 1 至 5 秒退避重试。蓝牙握手耗时另计。 |

## 在一次性测试启动环境中验证

先按[安装说明](install/README.md)检查原厂还原候选。蓝牙接口与虚拟声卡需要分别验收。

1. 可先仅安装 L2hcBth，使用 `probe` 确认 L2HC V2、采样率和可用 SEID。若没有目标端点，检查 AVDTP 和 Hiecho，不要把标准回显当作协商成功。
2. 依次用测试音、指定 WAV 和 `--source system` 测试。系统回环保留现有播放设备，可能同时从扬声器播放。不需要 L2hcAudio。
3. 安装 L2hcAudio 后先用音频验证工具检查左右声道，再在 Windows 中把应用输出选为 L2HC Audio。`play` 默认只采集这个端点，没有此设备时不会回退到其他扬声器。
4. 记录媒体帧、真实听感、降档和恢复，检查同时使用蓝牙键鼠、其他耳机、通话、休眠唤醒、断连重连和重启。切换后仍需验证 Windows 对原有 HFP、AVRCP 和音量控制的处理。当前不承诺无缝通话切换。
5. 退出后台后按安装说明精确回滚，检查原生 BthA2dp、其他设备和配对均正常，再评估第二种适配器。

```powershell
.\Native-L2HC.cmd probe
.\Native-L2HC.cmd play --source tone --seconds 30 --gain 0.10
.\Native-L2HC.cmd play --source wav --wav "stereo96.wav" --bitrate 640
.\Native-L2HC.cmd play --source system --seconds 130
.\build\venv\Scripts\python.exe -m native.audio.endpoint --verify
.\Native-L2HC.cmd play --seconds 130
```

默认自适应模式以 640 kbps 起播 10 秒，随后优先使用 960，短音源可显式传入 `--warmup 0`。协议的 `frames_by_kbps` 包含起播段。单次播放默认增益 10%，虚拟端点后台模式默认增益 100%，保留 Windows 混音后的电平。命令行可用 `--gain` 指定发送增益。

## 登录会话后台播放

日常使用可通过[托盘管理程序](desktop/README.md)查看连接和实时码率、切换登录启动、控制音量及恢复原厂驱动。以下脚本用于开发调试，避免与托盘同时启动。

安装 L2hcAudio 和 L2hcBth 后使用 `Start`。后台进程在 L2HC 开流、虚拟端点回采就绪后将普通和多媒体默认输出切至 L2HC Audio，保留通话默认设备。可用 Windows 音量键调节或静音。关闭连接时尝试恢复原输出，已手动切到其他设备的角色保持不变。原输出若已离线，可能需要手动选择可用设备。固定了输出的应用需要自行切到默认设备。

需要保留默认播放设备时运行 `.\Native-L2HC.cmd watch --no-route`，在应用中单独选择 L2HC Audio。后台运行期间即使没有音乐也会保持媒体流，会增加耗电。退出请用 `Stop`，强制终止进程可能无法恢复默认输出。

```powershell
.\native\background.ps1 Status
.\native\background.ps1 Start
.\native\background.ps1 Stop
.\native\background.ps1 EnableLogin -WhatIf
.\native\background.ps1 DisableLogin -WhatIf
```

`Start` 和 `EnableLogin` 可指定 `-Source system`。登录选项去掉 `-WhatIf` 后才会修改当前用户的 Run 项。后台日志位于 `%LOCALAPPDATA%\L2HC\native.log`。该后台进程不依赖 WinUSB 控制脚本。

## 离线测试边界

- C 主机测试使用真实 WDK 类型与同一份请求处理代码，模拟 BRB 分配、总线提交和完成，检查槽位、长度、MTU、加密标志、错误回收与关闭。覆盖读超时、内存不足时关流、断开失败后释放另一条通道和重新进入工作状态。
- Python 测试在驱动调用边界注入模拟耳机，使用真实编码 DLL，检查协商、双通道、RTP、超时、断连、拥塞和回升。端点数据和内核异步 I/O 均有独立测试。
- InfVerif、Inf2Cat、ApiValidator 验证安装信息、目录和内核导入。它们无法验证 PnP 生命周期、控制器调度、真实驱动加载或耳机听感。
