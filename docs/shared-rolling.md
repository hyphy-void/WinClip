**Windows 11 x64 · HUAWEI FreeClip 2 · MediaTek MT6639（0489:E110）**

这是蓝牙共享版的滚动测试入口。主分支通过 Windows 检查后更新。需要现有正式版，请前往[正式版下载页](https://github.com/hyphy-void/WinClip/releases/latest)。

- 连接和断开跟随 Windows 蓝牙，耳机出盒回连后自动恢复 L2HC。
- Windows、WinClip 和耳机同步媒体音量，默认开启听力保护。使用耳机麦克风时优先保障通话。
- 新安装器自动检查 USBip，缺少时联网下载并验证官方客户端及驱动。首次安装需管理员权限，安装驱动后请手动重启。

### 当前仅提供源码

[两个 USB PID 的申请](https://github.com/pidcodes/pidcodes.github.com/pull/1466)仍在审核。[0001](https://pid.codes/1209/0001/) 和 [0002](https://pid.codes/1209/0002/) 是非唯一的内部测试编号。请勿分发使用这两个编号的安装包。待编号获批并完成验证后再提供公开安装包。

在 Assets 中下载 **Source code (zip)**，按[构建说明](https://github.com/hyphy-void/WinClip/blob/shared-rolling/native/usb/README.md#从源码构建)准备环境，解压后在项目根目录用 PowerShell 7.4 或更高版本运行

```powershell
.\setup.cmd
if ($LASTEXITCODE -eq 0) { .\native\rust\build.ps1 -SharedUsb }
```

本机私测使用 `build\WinClip-Shared-Setup.exe`。安装器未签名。请先阅读[使用与恢复说明](https://github.com/hyphy-void/WinClip/blob/shared-rolling/native/usb/README.md)，备好非蓝牙键鼠。启动或结束共享时，同一适配器上的其他设备会短暂断开。
