# Windows 蓝牙与音频方案调查（历史记录）

本文保留 2026-12-14 的方案比较和实测结果。当前 WinClip 通过 USB/IP 向 Windows 提供虚拟蓝牙控制器和独立音频输出，已支持在同一块 MT6639 上共享蓝牙。实现和验证范围见[蓝牙共享说明](usb/README.md#同一块蓝牙芯片如何共享)。

2026-12-14，Windows 11 专业版 x64，Build 26300，MediaTek BTHUSB，HUAWEI FreeClip 2。目标是单个适配器、其他蓝牙设备继续由 Windows 管理、Windows 可选播放端点和 96 kHz / 24 bit / 960 kbps 优先自适应。

## 当时的决策

当时的桌面版使用项目自带的 L2hcAudio 和 L2hcBth。开发包使用[一次性测试启动](install/README.md)。若希望完全沿用系统提供的驱动，可以使用独立 USB 蓝牙适配器和 WinUSB 路线，代价是需要第二块适配器才能让 Windows 继续管理其余设备。

| 功能 | 项目实现 | 可替换性 |
| --- | --- | --- |
| 编码、切档、RTP、AVDTP、Hiecho 请求与解析、服务记录、重连、托盘 | [编码](../player/audio.py)、[控制策略](../player/play.py)、[传输协议](protocol/__init__.py)、[Hiecho](hiecho/__init__.py)、[会话](session.py) | 已在用户态运行 |
| 为目标 Audio Sink 获取设备地址，提交 Hiecho Echo，开关信令和媒体两个 L2CAP 通道，查询 MTU、发送和接收 | [KMDF 入口](bth/profile.c)、[BRB](bth/requests.h)、[客户端](bth/radio.py) | 未找到满足上述约束的免自研驱动后端 |
| 独立的 Windows 渲染端点 | [SysVAD 派生驱动](audio/README.md) | 桌面端默认使用，镜像模式可以省略 |
| 采集、静音、音量、路由恢复和降采样 | [WASAPI 端点逻辑](audio/endpoint.py) | 已在用户态，默认匹配 L2HC Audio |

## Nekodrop 的适用边界

查阅 [Nekodrop 架构](https://github.com/zheznanohana/nekodrop/blob/ab5739c1fef39a60dd30740720d33485d66d59c9/docs/ARCHITECTURE.zh-CN.md) 和 [BLE 广播实现](https://github.com/zheznanohana/nekodrop/blob/ab5739c1fef39a60dd30740720d33485d66d59c9/rust/crates/nekodrop-airdrop/src/beacon.rs#L160-L206)。AirDrop 路径用 BLE 唤醒，文件经 Wi-Fi AWDL 和 IPv6 传输。它在支持的无线网卡上用 UMDF 寄存器代理和用户态无线电后端接管硬件，部分后端还自行维持普通 Wi-Fi 联网。USB 路线使用 WinUSB。可借鉴按能力切换后端、按需接管和恢复。

[安装脚本](https://github.com/zheznanohana/nekodrop/blob/ab5739c1fef39a60dd30740720d33485d66d59c9/installer/install.ps1#L1025-L1040) 对代理 DLL 与目录执行本机签名和信任配置。[安装器签名政策](https://github.com/zheznanohana/nekodrop/blob/main/docs/CODE-SIGNING.md)另行说明 EXE 签名。该机制不提供可用于我们两个内核 SYS 文件的微软发布签名。

## 单适配器实测

1. 系统原厂 BthA2dp 保持连接。`netsh winsock show catalog` 列出 MSAFD L2CAP，地址族 32、类型 1、协议 256。SDK 10.0.26100.0 的 ws2bth.h 定义了 BTHPROTO_L2CAP 和 30 字节的打包 SOCKADDR_BTH。
2. 未连接套接字创建成功。本地 bind 采用端口 0、BT_PORT_ANY 和 0x1001 均返回 10050，RFCOMM 对照采用 0 和 BT_PORT_ANY 成功。此时无需联系耳机。
3. 用[已有探针](hiecho/__main__.py)对唯一已配对且在线的 FreeClip 2 单次调用 winsock_psm25，目标 PSM 0x19。connect 返回 10050（WSAENETDOWN），未发送音频，未注册临时服务。结束后耳机仍处于连接状态，未修改驱动、配对、安全设置或默认输出。复测与[先前 SDP 实验](hiecho/README.md)一致。

本机单次探测命令如下。执行前应确认目标在线且空闲。连接成功也只表示通道打开，尚需验证 Hiecho、双通道、MTU、包边界、发送完成反馈和共存。

```powershell
.\build\venv\Scripts\python.exe -c "from native.hiecho.__main__ import paired,winsock_psm25; print(winsock_psm25(paired()))"
```

[微软 Winsock 文档](https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-socket)列出的蓝牙协议只有 RFCOMM。[CPython issue 148449](https://github.com/python/cpython/issues/148449#issuecomment-4236997500)记录了类似的无效 L2CAP 传输路径。错误本身不能证明每个系统版本都不可行，也不代表耳机拒绝 L2HC。

当前蓝牙驱动使用 [IOCTL_INTERNAL_BTH_SUBMIT_BRB](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/bthioctl/ni-bthioctl-ioctl_internal_bth_submit_brb)。[UMDF 2 与 KMDF 差异](https://learn.microsoft.com/en-us/windows-hardware/drivers/wdf/comparing-umdf-2-0-functionality-to-kmdf)明确列出内部设备控制请求属于 KMDF 独有能力。改用 UMDF 代理无法直接保留这条 BthPort 路径。

| 候选 | 结论 |
| --- | --- |
| [OpenA2DP](https://github.com/RafiMota/open-a2dp) | 同样保留 KMDF 传输和虚拟音频驱动，项目说明仍处于 pre-alpha。没有现成 L2HC 后端。 |
| [ldac-a2dp-windows](https://github.com/yariktop133/ldac-a2dp-windows) | 一个 KMDF 驱动提供蓝牙传输和 [ACX 渲染端点](https://learn.microsoft.com/en-us/windows-hardware/drivers/audio/acx-audio-class-extensions-overview)，编码器在用户态。可参考它把端点挂到目标耳机上的思路，保留本项目用户态 AVDTP。该项目只有自签测试驱动，不能直接用于 L2HC。 |
| [Alternative A2DP Driver](https://www.bluetoothgoodies.com/a2dp/) | 替换系统 A2DP，公开支持列表未见 L2HC，未找到第三方编解码器或通用 L2CAP 接口。可以询问厂商合作。 |
| [Windows A2DP Offload](https://learn.microsoft.com/en-us/windows-hardware/drivers/audio/audio-sideband-a2dp-offload) | 需要音频驱动及控制器或传输驱动配合，普通用户态 DLL 无法独立接入。 |
| [BlueCaster](https://seiyafunaokajp.github.io/BlueCaster/architecture.html) | 用户态协议栈加微软 WinUSB，独占目标适配器。项目现有 [WinUSB 播放器](../player/play.py)也采用独占适配器的思路。 |

## 可复用蓝牙用户态接口的专项复核

判断可替换性的依据是 [Radio 与 Channel 的调用约定](bth/radio.py)、[握手](hiecho/__init__.py)及[发送队列](protocol/__init__.py)。现有路径要对指定设备交换带自定义负载的经典蓝牙 L2CAP Echo，连接两条 PSM 0x0019 通道，取得对端 MTU，按 SDU 边界双向收发，并得到可用于拥塞判断的完成反馈。候选也可通过内置的等效协议处理来满足这些条件。另需确认不会与 Windows 对同一耳机的 A2DP 占用冲突，且可与其他设备共存。

| 候选 | 实际可见能力 | 缺口与决策 |
| --- | --- | --- |
| [Windows Winsock](https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-socket) 与 [SDP](https://learn.microsoft.com/en-us/windows-hardware/drivers/bluetooth/accessing-sdp-service-information) | 服务发现、注册及 RFCOMM 可用。本轮只做本地 socket 测试，端口 0 和 BT_PORT_ANY 均为 RFCOMM 成功、L2CAP 10050。 | 未获得可承载 AVDTP 的通道。已有报告的远端连接结果见上，本轮没有再次连接耳机。 |
| [BthPort 内部请求](https://learn.microsoft.com/en-us/windows-hardware/drivers/bluetooth/building-and-sending-a-brb) | 系统蓝牙栈能处理 BRB，现有 KMDF 驱动通过此机制完成请求。 | 接口面向驱动，不能直接由普通桌面程序调用。保留现有小型桥接驱动。 |
| [MagicAAP 与 Pods](https://github.com/nah1121/Pods) | 社区客户端可经现有驱动访问 AirPods 控制协议，文档介绍单客户端和 PSM 0x1001。 | 未见允许第三方选择任意耳机及 0x0019 双通道的受支持接口。未独立验证驱动签名或分发权。 |
| [BthPS3](https://github.com/nefarius/BthPS3) | 扩展 Windows 蓝牙栈，为特定游戏控制器实现 L2CAP 服务和过滤。 | 公开用途是控制器入站服务，未见通用的出站 AVDTP、Echo 及媒体队列接口。 |
| [virtual-A2DP-driver](https://github.com/salahmakboul/virtual-A2DP-driver) | 文档提出用 AF_BTH 原始套接字及双通道。 | 传输层标为开发中，缺少本机可复现的成功路径，不据此认定 Windows 支持此方案。 |
| [OpenA2DP](https://github.com/RafiMota/open-a2dp) 与 [LibrePods Windows](https://github.com/raab-ing/librepods-windows) | 可参考用户态与驱动分层。 | 前者自带 KMDF 传输，后者说明驱动为测试签名。均未发现可直接替换的生产签名桥接包。 |
| [Alternative A2DP Driver](https://www.bluetoothgoodies.com/a2dp/) | 替换 A2DP 并提供内置编码器。 | 公开资料中没有找到第三方 L2HC 编码插件、原始通道和 Echo 的 SDK。如厂商愿意提供正式接口，需核实版本、授权和发送完成语义。 |
| [BlueCaster](https://seiyafunaokajp.github.io/BlueCaster/architecture) | WinUSB 加 BTstack 可让用户态管理协议。 | 适合专用的第二个 USB 蓝牙适配器。不能在同一块适配器上同时保留 Windows 原生管理。 |

公开资料复核于 2026-12-14。除本机系统接口外，表中第三方蓝牙方案仅依据公开资料评估，未安装，也未把未找到接口解释为不存在私有 SDK。若有厂商提供候选，先验证其正式包签名和再分发许可，再在保留一台其他蓝牙设备连接时验证上述调用约定。能扫描耳机、查询 SDP 或调整现有编码器参数均不足以证明可接入本项目。

## 系统镜像

[WASAPI 回环](https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording)可直接镜像当前输出。项目已有 `--source system`，原输出可能同步出声，无法单靠回采创建独立的系统扬声器。
