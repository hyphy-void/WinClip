# WinClip 用户态版

这条构建路线使用微软随 Windows 提供的 WinUSB 和系统音频回环。安装包不含 WinClip 的 SYS、INF 或 CAT，不需要测试签名启动、关闭安全启动或安装信任证书。安装器和用户态程序仍是未签名的本地开发版本，公开分发前还需检查应用签名与依赖许可。

## 蓝牙共享实验版

用 `-SharedUsb` 构建。设备要求与下文镜像版相同。Windows 通过单独安装的 [usbip-win2 0.9.8.1](https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.8.1) 客户端加载通用虚拟 USB 总线驱动。WinClip 自己的蓝牙和音频逻辑都在用户态，安装包不携带该第三方驱动。以下步骤仅适用于本地实验，两个 USB 设备使用 pid.codes 的测试 ID [1209:0001](https://pid.codes/1209/0001/) 和 [1209:0002](https://pid.codes/1209/0002/)，公开分发前须换成已分配的 ID，并更新音频端点匹配。

1. 安装 USBip x64 客户端到默认目录，按安装程序的提示重启。无需配置远程服务器或开放网络端口。安装时需要管理员确认。
2. 运行 `native\rust\build.ps1 -SharedUsb`，缓存齐全时可加 `-Offline`。新装使用 `build\WinClip-Shared-Setup.exe`，它与下文的镜像版共用安装位置和同一个按需任务。若已有镜像版，可直接运行 `build\shared-usb\WinClip.exe` 复用其任务，或先卸载镜像版再安装共享版。共享版没有便携提权回退路径。
3. 暂停播放，点击「连接耳机」。切换时适配器上的所有设备会短暂断开，请备好非蓝牙输入设备。Windows 随后可重连其他设备。FreeClip 2 由 WinClip 管理，系统蓝牙页可能显示它未连接。
4. 确认媒体输出为 **WinClip L2HC** 后播放。也可以在 Windows 音量合成器中为不同应用选择不同设备。播放器只回采该虚拟耳机，找不到匹配端点时终止，不回采其他扬声器。WinClip 发送增益初始为 10%。系统可能在切换、异常退出或设备移除时自动改选其他输出，请先暂停播放再停止 L2HC、退出托盘或更改采样率。
5. 卸载前先停止并退出。系统「已安装的应用」中的「WinClip 蓝牙共享实验版」会移除播放器和任务。若复用了镜像版的安装，请卸载「WinClip 用户态版」。USBip 独立保留，可在同一页面单独卸载 USBip，或运行 `%ProgramFiles%\USBip\unins000.exe`。异常恢复命令见下文。

### 同一块蓝牙芯片如何共享

- WinUSB 接管 MT6639 后，Bumble 先与 FreeClip 2 建立私有连接。桥接进程将控制器第二页事件掩码恢复到默认值，让 Windows 接收它预期的加密状态事件。随后通过虚拟 USB 蓝牙设备交给系统 BTHUSB 管理其余连接。Windows 继续使用原有配对信息。
- HCI 命令按序执行。虚拟复位不复位物理控制器。根据连接句柄和地址分发事件与 ACL 数据，分配控制器缓冲区，并按连接拆分完成通知。本机实测 8 个缓冲位中 6 个供 L2HC 使用，2 个供 Windows 使用。
- 第二个虚拟设备为只播放的 USB Audio Class 1.0 耳机，双声道、96 kHz、24 位。设备端按 USB 帧时钟消费数据，Rust 通过 WASAPI 回采并编码。按 PnP 父设备及序列号识别端点，仅接管普通媒体角色。退出时仅在默认输出仍为 WinClip 的情况下尝试恢复原路由。
- 两台虚拟设备分别监听随机的 `127.0.0.1` 端口，禁止列出导出设备，首次导入后关闭监听。USBip 使用单次挂载，退出时只分离本次挂载的端口。共享版的 `--check` 检查安装和适配器，`--test-stream` 才启动完整虚拟设备及 18 秒串流。
- 目前验证的是经典蓝牙立体声。没有实现 SCO 通话音频，未经验证的场景包括 BLE 外设、睡眠唤醒及多设备长期并发。请避免共享期间在系统设置里重置蓝牙或重新配对 FreeClip 2。

### 双耳机实机验证与排队指标

2026-12-16，Win11 x64 上从普通权限进程运行共享版 `--test-stream`。WinClip 控制 FreeClip 2，Windows 在同一块 MT6639 上自动重连 Bose QuietComfort 45，并发布其独立立体声输出。测试开始后分别向 WinClip L2HC 和 Bose 输出低音量 440 Hz 和 660 Hz 正弦波，同时对这两个输出、Realtek USB Audio 和 HyperX Cloud III 做 WASAPI 回环。没有录制麦克风。

| 双路同时发声时长 | 18 秒内的 L2HC 发送 | Windows 发送的 ACL 包 | L2HC 待完成峰值 / 结束时 | 调度迟到 / 采集丢帧 |
| --- | --- | --- | --- | --- |
| 2 秒 | 1,800 帧、1,819 包 | 182 | 44 / 0 | 0 / 0 |
| 10 秒 | 1,800 帧、1,815 包 | 561 | 24 / 0 | 0 / 0 |

两轮回环均在各自端点测到对应频率，Realtek 和 HyperX 的采样峰值均为零。停止时自动分离两个虚拟 USB 设备，恢复原厂蓝牙驱动。耳机重新连接原厂栈可能需要等待。回环结果只能验证 Windows 音频路由，不能测量耳机端缓冲、解码结果或实际听感。

继续复测时，原有自适应策略在 640 kbps 下发生过一次拥塞中断。842 帧平均编码耗时 127 微秒，最慢 703 微秒，写入桥接进程峰值为 4 包，但 ACL 待完成数达到 101。为此共享版为自适应模式增加了 320 kbps 档。在 640 kbps 下待发达到 20 包或连续 10 帧达到 12 包时降档。连续 5 秒待发不超过 5 包且无调度或采集异常才尝试回升。固定档不启用此策略。

更新后重复两轮 10 秒双路播放，每轮 18 秒内发出 1,800 帧。编码平均 108 / 109 微秒、P99 为 190 / 187 微秒、最慢 318 / 312 微秒，写入峰值均为 1 包，ACL 待完成峰值 16 / 30 包，结束时清零。每轮 Windows 发送 566 个 ACL 包。实测结果随无线环境变化，仍保留超出 100 包时停止并恢复的保护。

日志中 `Encoder us` 单独统计测试期间的编码耗时，帧周期为 10,000 微秒。`writer_peak` 是编码后等待写入桥接进程或等待其回复的 RTP 包峰值。`peak ACL pending` 是 Bumble 交给发送队列、控制器尚未报告完成的 ACL 包峰值，包含排队和在途两部分。桌面显示的待发数取写入队列与最近一次 ACL 反馈中的较大者。不同码率下每帧可能拆成不同数量的包，不能直接用包数推算播放延迟。

## 镜像版使用条件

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
