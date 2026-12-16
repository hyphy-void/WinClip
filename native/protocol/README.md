# 旧双驱动版的 AVDTP 协议测试

在项目根目录运行以下命令，使用本项目构建的真实编码 DLL 做离线测试。测试耗时约 28 秒，不安装驱动，也不使用实际蓝牙连接。

```powershell
.\build\venv\Scripts\python.exe -m unittest -v native.protocol.test_protocol
```

测试使用原生客户端的双通道分配和关闭逻辑，在 `Radio.call` 边界用模拟耳机取代设备 I/O。它检查 Hiecho 请求、发现和选择 L2HC 2.0、双向控制消息、信令分片、配置、开流、RTP 序号及时间戳、挂起和关闭。拥塞测试对一次写入增加 160 ms 延迟，按真实时钟发送 1680 个 10 ms 音频块，验证自动降档和连续稳定 15 秒后的回升。其他测试覆盖无应答、拒绝、断开、写失败和长期阻塞。它们无法验证驱动加载、BthPort 的实际完成时机或耳机音质。

调用方按顺序注册 Hiecho SDP 信息、打开原生 Radio，执行 `await native.protocol.run(radio, args, pcm)`，最后释放 Radio 和 SDP 记录。`args` 使用 `native.protocol.options` 生成，`pcm` 为含增益处理的 10 ms 双声道 24 bit 小端 PCM 异步迭代器。96 kHz 下每块为 5760 字节。省略该参数时使用原播放器的音源。探测模式不会配置或启动媒体通道，若没有可用 L2HC 端点，返回结果中的 `seid` 为空。

同一信令通道的命令会等待最多 5 秒的响应。媒体通道以单写入加有界队列保持 SDU 顺序。`peak_pending` 记录待发送媒体包的峰值，包含队列中等待的包和正在写入的包。它与 WinUSB 模式下控制器报告的 ACL 计数处于不同层级，真实硬件上仍需确认阈值。APO、HFP 通话切换和音量控制不在此模块范围内。

信令格式参考 [Bluetooth SIG AVDTP 1.3](https://www.bluetooth.com/specifications/specs/a-v-distribution-transport-protocol-1-3/)，本模块只处理源端主动发起的单路媒体会话。
