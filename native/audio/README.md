# L2HC Audio 播放端点

此虚拟扬声器供[旧双驱动版](../README.md#旧双驱动版)使用。当前 WinClip 使用 [Windows 自带的 USB Audio 2.0 驱动](../usb/README.md#从旧版虚拟耳机升级)，无需安装 L2hcAudio。

该实验驱动面向 x64 Windows 11 22H2 及以上版本。使用 [Microsoft SysVAD](https://github.com/microsoft/Windows-driver-samples/tree/bc620750290b6bd463a8168ade5e54255ab9cac7/audio/sysvad) 的 PortCls、WaveRT 和拓扑实现。构建脚本锁定提交，在 `build/audio-src` 检出干净源码，并在生成的副本中排除八个仅用于硬件旁路的分支。上游源码采用 [MS-PL](https://github.com/microsoft/Windows-driver-samples/blob/bc620750290b6bd463a8168ade5e54255ab9cac7/LICENSE)，分发时请随附构建输出 `build/audio/SysVAD-LICENSE.txt`。

## 构建

在仓库根目录运行，要求已安装 Visual Studio x64 C++ 工具、Windows SDK 10.0.26100.0 和 Git。首次构建需联网获取源码。先运行 `native/bth/build.ps1` 获取校验过的 WDK，或通过 `-Wdk` 指向现有 WDK 目录。

```powershell
.\native\bth\build.ps1
.\native\audio\build.ps1
.\build\venv\Scripts\python.exe -m unittest native.audio.test_endpoint
```

输出 `build/audio/package/L2hcAudio.sys`、`L2hcAudio.inf` 和 `l2hcaudio.cat`。脚本执行 InfVerif /w 和 Inf2Cat，生成的目录尚未签名。构建过程不会安装驱动。通过离线检查并不能证明端点已在 Windows 上枚举。按 [安装与回滚说明](../install/README.md) 注册单个 `ROOT\L2hcAudio` 设备。

## PCM 通路

- 唯一播放端点显示名含 `L2HC Audio`，只接受双声道 96 kHz PCM，每样本 32 位容器、24 位有效数据。不创建麦克风、硬件回环、卸载或其他演示端点。未链接示例的 WAV 文件写入器。
- [Windows 共享模式回环](https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording) 在无硬件回环引脚时复制音频引擎的混音。使用非独占播放，编码器进程须在交互用户会话运行。受保护内容和独占流可能无法回环。该独立软件端点不会自行随耳机连接启停。
- `native.audio.endpoint.async_frames(gain=1.0, endpoint_id=None, stats=None)` 每次产生 5760 字节的 PCM24 LE 交错双声道数据。调用者应在退出时执行 `aclose()`。缓冲最多 8 帧，多余的旧帧会丢弃并计入可选字典的 `capture_drops`。若不存在或有多个匹配播放端点，则拒绝采集。可用 `endpoint_id` 精确选择。

## 装机后验证

在 Windows 11 实机上，单靠引脚格式范围自动生成的 PCM 格式会导致 GetMixFormat 返回格式不支持。INF 通过 [PKEY_AudioEngine_OEMFormat](https://learn.microsoft.com/en-us/windows/win32/coreaudio/pkey-audioengine-oemformat) 指定完整的 WAVEFORMATEXTENSIBLE。左右声道 440 Hz 和 870 Hz 已分别通过回采验证。实测回采信号跟随系统音量，无需重复缩放。静音时仍可能回采到原信号，因此编码前另查端点静音状态，并在取消静音后短暂丢弃缓存。

退出其他向 L2HC Audio 播放的应用，在登录用户会话运行。第一条检查枚举，第二条只向该端点播放一秒低电平立体声测试音，检查左右声道回环主频分别为 440 Hz、870 Hz。不会修改系统音量或默认播放设备。

```powershell
.\build\venv\Scripts\python.exe -m native.audio.endpoint
.\build\venv\Scripts\python.exe -m native.audio.endpoint --verify
```
