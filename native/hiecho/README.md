# Hiecho 与 Windows SDP

本目录负责向 Windows 的蓝牙命名空间发布 FE35 服务、查询本机和 FreeClip 2 的服务，以及经由 KMDF 的 `BRB_L2CA_PING` 发起 Hiecho 请求。Windows 模式不接管 USB。以下命令均在仓库根目录运行。

## 复现

```powershell
$py = ".\build\venv\Scripts\python.exe"
& $py -m unittest native.hiecho.test_hiecho
& $py -m native.hiecho
& $py -m native.hiecho --connect
```

第一条只运行离线测试。后两条需要原厂驱动、可用的 `build/msvc/Release/l2hc-probe.exe` 和恰好一个已配对且可连接的 HUAWEI FreeClip 2。它们通过 [WSASetService](https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-wsaqueryset-for-set-service) 注册临时记录，再通过 [WSALookupService](https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-wsaqueryset-for-service-inquiry) 查询本机和耳机的 SDP。会话退出时删除本次记录。`--connect` 额外尝试一次 Winsock 到 AVDTP PSM 25 的连接并立即关闭，不发送媒体。其失败不影响 SDP 测试结果。

2026-12-14 本机实测，临时 FE35 记录数依次为 0、1、0，记录内容包含 FE35 服务类、1002 浏览组和属性 FFFF = 1。Windows 本机 Audio Source 有 1 条，耳机 Audio Sink 有 1 条、AV Remote Control 有 2 条、Handsfree 有 1 条、FE35 有 0 条。能创建 `AF_BTH/SOCK_STREAM/BTHPROTO_L2CAP` 套接字，连接 PSM 25 时却返回 10050（WSAENETDOWN）。这次只验证了原生服务查询与注册。原生端点是否提供 L2HC，需要通过加载后的驱动实际执行 AVDTP Discover 和 Get Capabilities 验证。

## 协商约定

原生入口用 `with native.hiecho.advertise():` 包裹会话，协议层在建立 AVDTP 信令通道前调用 `await negotiate(radio)`，之后调用 `await refresh(radio)`。协议顺序为 0101、0501、080A、建立通道、0501。自定义帧走 L2CAP 信令 Echo，由驱动的 [BRB_L2CA_PING](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/bthddi/ns-bthddi-_brb_l2ca_ping) 发送。WDK 26100 的 `MAX_L2CAP_PING_DATA_LENGTH` 是 44，早期 WinUSB 实测 0901 回复长 56 字节，故原生路径省略此命令。

每个结果表示收到匹配命令、CRC 和 TLV 的 F3 响应。标准原样回显、传输错误或损坏的响应不会计为成功。最终以耳机实际返回的 AVDTP 端点为准。WDK 的 `INDICATION_CODE` 中没有找到自定义入站 Echo 应答回调，此实现保留系统默认处理。

## 可选的 WinUSB 对照

**仅供实验，运行以下命令会让同一蓝牙适配器的其他设备暂时断开。** 需要非蓝牙输入设备，并应先正常停止原播放器。脚本复用已有的启动器、WinUSB 分配和恢复流程，只运行能力探测，不同步配对，不修改主分支的播放器文件。每个命令独立运行一次，完成后检查原厂驱动恢复和耳机重连。

```powershell
& $py -m native.hiecho.winusb_control outbound
& $py -m native.hiecho.winusb_control advertise-only
& $py -m native.hiecho.winusb_control neither
```

2026-12-14，同一副 FreeClip 2、同一配对、入站均为 L2CAP 标准原样回显。以下是 WinUSB 对照结果。

| 模式 | 本地 FE35 | 主动 Hiecho | 耳机返回 SEID |
| --- | --- | --- | --- |
| outbound | 有 | 0101、0501、080A、0501，回复长度 18、25、30、25，CRC 均正确 | 2、10、18、26 |
| advertise-only | 有 | 无 | 2、10、18、26 |
| neither | 无 | 无 | 2、10、18、26 |

三组的 SEID 26 均返回 `7d020000374c02140160`，均恢复原厂驱动并重连。结果表明该次已配对会话能在没有自定义入站回复时看到 L2HC，不能据此推断首次配对是否需要 Hiecho，也不能排除耳机缓存、本机设备身份和协商时序的影响。对照结果不代表 Windows BthPort 实机开流成功。
