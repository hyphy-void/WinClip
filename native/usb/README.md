# WinClip 用户态版

这条构建路线使用微软随 Windows 提供的 WinUSB 和系统音频回环。安装包不含 WinClip 的 SYS、INF 或 CAT，不需要测试签名启动、关闭安全启动或安装信任证书。安装器和用户态程序仍是未签名的本地开发版本，公开分发前还需检查应用签名与依赖许可。

## 使用条件

- 本机验证组合为 Windows 11 x64、MediaTek MT6639 蓝牙功能 `0489:E110 / MI_00` 和一副已在 Windows 中配对的 HUAWEI FreeClip 2。蓝牙适配器须使用原厂 BTHUSB 驱动。请先退出原版 WinClip，保留现有配对。程序依赖 Visual C++ x64 运行库。
- **镜像期间整块适配器归 WinClip 独占。** 使用它的键鼠、电话和其他耳机会断开。请准备非蓝牙输入设备。需要同时使用其他蓝牙设备时，请让 Windows 用另一块适配器管理它们。本版没有实现同一适配器上的系统蓝牙共存。
- 接管后必须还有可用的 Windows 播放设备。程序镜像此时的默认多媒体输出，原扬声器也可能出声。不会新增 L2HC 播放端点，不采集麦克风。使用 96 kHz 编码时，WASAPI 可能将较低采样率的混音转换到 96 kHz。
- 用户态栈独立保存配对。首次建立连接可能需要将耳机置于配对模式。密钥以当前用户的 DPAPI 保护，保存在 `%LOCALAPPDATA%\L2HC\pairing.dpapi`。桌面版不向 Windows 写入密钥。若重新配对覆盖了耳机上的旧密钥，恢复原厂驱动后可能需要重新配对。

## 安装、播放和恢复

1. 运行 `build\WinClip-UserMode-Setup.exe`，确认安装时的 UAC。安装目录固定为 `%ProgramFiles%\WinClipUSB`。从开始菜单打开「WinClip 用户态版」。与原版共用托盘单实例锁、音质设置和日志。
2. 先调低原播放设备音量，点击「连接耳机」并确认接管。日常使用不需要再次批准驱动切换或恢复。为避免启动时打断其他蓝牙设备，只有手动请求才会接管适配器。
3. 显示「L2HC 已启用」后播放音乐。滑块只控制发给耳机的增益，每次启动默认为 10%。支持 96 kHz 自适应、固定 320/640/960 kbps 和 48 kHz 固定 320 kbps。640/960 超过耳机声明上限。只改码率会沿用连接，改采样率会重新连接。播放中改变系统默认设备后请停止并重新连接。
4. 点击「停止镜像」或托盘「退出服务」恢复 Windows 蓝牙。关闭主窗口会保留托盘。蓝牙电量、原版驱动修复、开机启动和自动升级在这个版本中停用。
5. 如果断电或出现恢复提示，请先退出所有播放器，保留安装目录和 `%LOCALAPPDATA%\L2HC\restore.json`，再用 PowerShell 运行下方恢复命令。日志在 `%LOCALAPPDATA%\L2HC\rust.log`。确认设备管理器中的 MediaTek Bluetooth Adapter 已正常启动后可重连。如任务损坏，可在设备管理器中对该适配器选择「更新驱动程序」→「浏览我的电脑」→「让我从计算机上的可用驱动程序列表中选取」，恢复已安装的 MediaTek 蓝牙驱动。
6. 卸载时先退出托盘，再在 Windows「已安装的应用」卸载「WinClip 用户态版」。卸载也需要管理员权限。要更新本实验版，先卸载再安装。

```powershell
$exe = "$env:ProgramFiles\WinClipUSB\WinClip.exe"
(Start-Process -FilePath $exe -ArgumentList '--restore' -Wait -PassThru).ExitCode
```

便携目录 `build\user-mode` 可独立测试。它没有安装高权限任务，接管和恢复时会各弹一次 UAC。应允许两次。恢复时把上方路径替换为便携版的 WinClip.exe。

## 从源码构建

需要 [开发工具](../../docs/tools.md)、PowerShell 7.4+、NSIS 3、Qt 6.10.2 MSVC x64 和 Windows SDK 10.0.26100。无需 WDK、SysVAD 或原版驱动构建产物。

```powershell
.\setup.cmd
.\native\rust\build.ps1 -UserMode
```

缓存齐全时第二条可加 `-Offline`。构建包含 Rust 测试、播放器和桥接测试、任务定义验证以及驱动包文件检查。构建本身不会安装任务或接管设备。安装后运行以下命令分别检查预检和 18 秒实机镜像，后者会断开同一适配器上的其他设备。

```powershell
$exe = "$env:ProgramFiles\WinClipUSB\WinClip.exe"
(Start-Process -FilePath $exe -ArgumentList '--check' -Wait -PassThru).ExitCode
(Start-Process -FilePath $exe -ArgumentList '--test-stream' -Wait -PassThru).ExitCode
```

## 权限和数据流

- 安装器在 Program Files 的独立目录放置程序。管理员仅在安装时注册无触发器的按需任务 `WinClip-UsbSession-v1`，固定运行 `usb\winclip-usb.exe session`。任务使用安装时保存的目标适配器和受保护的恢复记录。普通用户的播放器只发出会话请求，不向任务传递路径、设备或可执行命令。
- 用户态蓝牙桥持有会话互斥量。正常退出、桌面进程关闭管道或桥进程崩溃后，任务负责恢复。程序重新查询驱动及启动状态，确认无误才删除当前用户的恢复记录。断电后需要手动恢复。
- Rust 继续执行 WASAPI 回环、编码、RTP 分包、码率切换和统计。蓝牙桥通过 Bumble、libusb 和 WinUSB 完成 HCI、Hiecho、AVDTP 和媒体发送。管道先返回协商 MTU，之后每个以小端 u16 标长的 RTP 包对应一个小端 u16 的 ACL 积压计数。它反映控制器队列，不能证明耳机端实际解码或听感。
- 蓝牙助手及易失性固件初始化参考 [BlueCaster](../../player/LICENSE-BlueCaster.txt)。从本机原厂驱动包读取 RAM 镜像，不分发固件。更多背景见[用户态路线调查](../user-mode-research.md)。

## 本机验证记录

2026-12-16，在上述组合上，安装后从非管理员进程运行 `--check` 和 `--test-stream`。任务为 S4U、无触发器，操作固定为 `winclip-usb.exe session`。安装目录内没有 SYS、INF、CAT。接管后驱动提供者为 Microsoft，使用 `winusb.inf`。停止后恢复至本机原有的 MediaTek `oem9.inf`，任务返回 0，FreeClip 2 重新连接 Windows。

| 实验 | 观察结果 |
| --- | --- |
| 安装版 96 kHz 自适应，默认输出为 Realtek USB Audio | SEID 26、MTU 895。18 秒共 1,800 帧、1,838 包，低音量测试音有 198 帧非静音。38 帧使用 960 kbps，队列积压后降至 640 kbps。调度迟到和回采丢帧均为 0，结束时 ACL 积压为 0。 |
| 安装版 48 kHz，协商成功后强制终止蓝牙桥 | 任务在没有播放器配合的情况下恢复原厂驱动并清除受保护的恢复文件。运行 `--restore` 确认设备状态并清除用户目录的残留标记。 |

以上为发送端和 Windows 设备状态的验证。测试使用了本机既有的用户态配对记录，未验证全新配对、长时间稳定播放或实际听感。
