# WinClip · Rust 原生桌面版

默认构建为[用户态版本](../usb/README.md)。在仓库根目录运行 `setup.cmd` 后执行 `native/rust/build.ps1`。下文仅记录旧双驱动版本，构建时需指定 `-LegacyDrivers`。

Windows 上的 L2HC 协议补丁，由第三方独立开发。

Windows 11 x64，目标设备为 FreeClip 2。使用已有的 L2hcBth、L2hcAudio 开发驱动和 C++ 安装助手。Rust 程序静态链接 C 编码器，Rust 负责界面布局、交互、采集、编码调用和蓝牙会话，通过 qt.cpp 调用 Qt 6.10.2 Widgets 并绘制耳机与曲线。运行需要随包的 Qt 库和 MSVC 运行库。Python 仅供旧版、驱动构建流程及对照测试使用。

## 启动和回退

应用图标采用项目内的 [W 形声波图标](../desktop/winclip.svg)。在已安装 PySide6 的环境中从仓库根目录执行 `python native/desktop/build_icon.py` 可重新生成多尺寸 ICO。设备插画和控制图标由 Qt 绘制。

已安装匹配驱动时，先从通知区域正常退出正在运行的旧版托盘程序，再启动 `build\rust\WinClip.exe`。两版共用托盘和播放互斥锁。已有托盘时再次启动只会通知现有实例显示窗口。回退时退出 Rust 托盘并重新启动原程序。请勿同时使用 WinUSB 版。

新装或覆盖安装请先阅读[驱动与恢复说明](../install/README.md)。`build\rust\WinClip-Setup.exe` 使用现有的 NSIS 安装流程和安装目录，会替换已安装的程序并尝试配置驱动。包含开发驱动，需要相应签名条件和管理权限。请保留旧版安装包。便携版请保留同目录的 Qt6Core.dll、Qt6Gui.dll、Qt6Widgets.dll、winclip.ico、platforms、imageformats、styles 和 qt-notices。单独复制 EXE 无法运行。管理驱动需使用安装版。

左键托盘图标打开快捷控制，右键菜单可打开主界面。关闭窗口会保留后台播放。主界面的「音质与设置」可选择 96 kHz 自适应、96 kHz 固定 960 / 640 / 320 或 48 kHz 固定 320 kbps。640 和 960 超过耳机声明的最高码率。48 kHz 使用 129 点 FIR 连续降采样。音量控制只针对虚拟扬声器。显示的电量来自当前耳机的 Windows 免提服务，可能为缓存值。

### 跟随系统蓝牙

WinClip 在托盘运行时，跟随 Windows 中目标耳机的蓝牙连接。启动时耳机已经在线，或稍后在 Windows 中连接耳机，都会自动启动 L2HC。离线时后台等待，只有用户主动点「连接耳机」才会发起蓝牙连接。成功启动后，主界面和快捷面板显示「L2HC 已启用」。切换音质会按新设置重建当前会话。

- 「连接耳机」可在主界面、快捷面板或托盘右键菜单使用。WinClip 通过已绑定的 L2hcBth 驱动向已配对的目标耳机发起蓝牙连接并启动 L2HC，无需先去 Windows 蓝牙面板连接。请先打开电脑蓝牙并将耳机取出充电盒。
- 「断开耳机」会停止传输并请求 Windows 断开这副耳机，保留配对。离线时可点「连接耳机」，拨号过程中可取消。连接后自动提供 L2HC，临时错误会退避重试。旧版手动开关及启动参数不再控制服务。
- 关闭主窗口仍在托盘运行。托盘右键菜单和设置页中的「退出服务」会停止播放、恢复目标耳机的 Windows A2DP 驱动并停用 L2HC 虚拟声卡。再次启动会自动启用已安装的驱动。退出保留安装文件和登录启动偏好。
- 「音质与设置」的「设备与驱动」中可点击「卸载 WinClip」打开 Windows 登记的卸载向导。便携版打开的也是本机已安装副本的卸载向导。确认后才会退出托盘并请求管理员授权。默认卸载会恢复原厂驱动，移除虚拟声卡、配套任务、程序文件和新旧开始菜单快捷方式，保留个人设置、日志和 Windows 缓存的驱动包。
- 勾选「彻底卸载」还会清除当前用户的已知配置、日志、旧输出标记和未使用的匹配驱动包。Windows 可能要在重启后才能移除待删除的驱动服务。两种方式都保留 Windows 蓝牙配对、旧播放器的 `pairing.dpapi` 和开发备份。静默卸载默认保留数据。
- 启动前若 Windows 正在使用这副耳机的立体声输出，播放器会先释放该通道，避免设备被占用。退出时若目标仍在线，播放器会等待 Windows 恢复普通蓝牙输出。重连后仍显示未插入时，播放器会仅刷新这副耳机的 Audio Sink 服务一次，保留配对。刷新期间声音会短暂中断，本机实测整个退出过程约 8 秒。此时重新启动会等到切换结束。
- 若已主动断开耳机或在 Windows 禁用了原厂播放输出，恢复步骤不会强制连接或启用它。日志中「Windows A2DP output active」表示播放器已找到可用的原厂播放设备。驱动恢复和输出状态分别记录在 rust.log。

### Windows 声音输出名称

WinClip 在托盘运行时，即使耳机离线，也会约每 2 秒检查一次唯一启用的 L2HC 播放输出。Windows 重建输出后，如果显示「扬声器 (L2HC Audio)」，程序会恢复耳机类型、图标和名称，例如「耳机 (HUAWEI FreeClip 2 L2HC)」。系统暂时查不到耳机名称时保留现有名称，稍后再查。

断开时通过唯一的 L2hcBth 驱动接口查询已配置耳机的 Windows 名称。此操作不会发起蓝牙连接、重启声卡、切换默认输出或调整音量。显示耳机名称不代表已开始传输音频。

### 耳机电量同步

后台约每 300 毫秒检查目标耳机的 Windows 蓝牙连接状态。短暂查询失败会保留上次确认的状态。Windows 正在执行的蓝牙调用仍可能需要几秒才能返回。

主界面或托盘面板可见时，播放器在握手期间确认目标蓝牙设备已连接，再预读 Windows 免提服务电量。音频首帧到达时立即刷新界面，若预读失败则再次查询。前 5 秒内未读到电量时随界面刷新重试，之后每秒重试。读到后每 5 秒更新。同一连接中短暂读取失败时，最多显示最近 15 秒内的读数。断开后隐藏电池图标和百分比，重连同一耳机也会重新读取。

### Windows 已连上耳机，播放器仍在等待音频输出

蓝牙连接和 L2HC 虚拟播放输出可以分别失效。发现输出缺失后，播放器起初约每 200 毫秒检查一次，持续缺失时逐渐放慢。若至少 600 毫秒内连续确认同一张 L2hcAudio 虚拟声卡正在运行，且找不到活动或已禁用的 L2HC 播放输出，播放器会在后台请求 Windows 执行已注册的任务。输出恢复后自动连接耳机。每次输出缺失只请求一次，两次请求至少相隔 30 秒。耳机离线且未发起连接、退出、诊断和手动禁用输出时不会自动重启声卡。

首次安装或覆盖升级时，安装助手会在同一次管理员授权中配置自动修复，无需运行脚本。卸载时会清理配套任务。便携版可以沿用本机已有的任务，首次配置请使用安装包。

Windows 任务 `L2HC-AudioRepair-v1` 只按需调用系统 PnPUtil 重启 L2HC 虚拟声卡，不设置定时或开机触发器。任务在非交互会话中执行，不启动播放器、脚本或其他用户指定的命令。播放器本身以普通用户权限运行。

等待音频输出时界面显示「正在准备音频输出…」，蓝牙在线时可点「断开耳机」。若任务未注册或启动失败，播放器记录日志，不弹出管理员提示。输出持续缺失约 12 秒后，手动连接停止等待，可在「音质与设置」查看提示。已禁用的输出需在 Windows 声音设置中启用。若找不到输出，请重新运行安装程序。输出恢复后，播放器会尽量沿用本次运行中上一次播放的音量上限和静音状态，不主动提高音量或取消静音。没有上次读数时，新输出音量可能为 100%。

### 语音输入后的静音恢复

托盘播放时，后台每 400 毫秒检查一次 Windows 音频会话。只读取麦克风会话的活动状态和进程编号，不打开麦克风或保存录音。若新的录音进程开始采集，且 L2HC 自己的回环会话在前后 1 秒内由有声切为静音，程序会等待录音结束。最后一次检测到录音后约 2 秒，若回环仍被静音，程序仅取消当前进程在 L2HC 虚拟耳机上的会话静音。短暂重连期间保留这次判断，失去会话超过 30 秒或断开时清除。恢复动作写入 `rust.log`。

已自行恢复、启动时已静音或未检测到对应录音时不处理。此判断依据时间关联，不能识别谁发起了静音。刚好在录音开始时手动静音 L2HC 应用也可能触发恢复，过短的录音则可能漏检。要持续静音请用托盘静音或耳机主音量。程序不会更改其他应用的静音状态。若仍无声，请在 Windows 音量合成器中检查音乐播放器。

在配置好下文的 Qt 运行环境后，可运行 `cargo test --manifest-path native/rust/Cargo.toml --no-default-features --release --locked audio::recovery -- --include-ignored`。其中实机测试要求已有 L2HC 虚拟耳机，使用独立测试进程的真实回环会话和模拟录音事件，不切换默认设备。

## 复现构建

首次打包需要 Python 3、curl 和联网下载 Qt Base 对应源码，以生成第三方声明。此后可使用离线构建。完整步骤见[构建与发布](../../RELEASING.md)。

从仓库根目录运行。需要 PowerShell 7.4+、Rust stable x64 MSVC、VS C++ 工具、Windows SDK 10.0.26100.0。首次构建通过 Scoop 的 aqtinstall 准备 Qt 6.10.2 MSVC 组件，下载到 build/qt。完整打包还需 NSIS 和已通过校验的驱动及安装助手。首次准备驱动见 [native](../README.md)。

```powershell
.\native\rust\build.ps1 -LegacyDrivers -PlayerOnly
.\native\rust\build.ps1 -LegacyDrivers
# 本地已有 Cargo 缓存和 Qt SDK 时
.\native\rust\build.ps1 -LegacyDrivers -Offline
cargo clippy --manifest-path native/rust/Cargo.toml --no-default-features --release --all-targets --locked -- -D warnings
```

构建脚本运行 Rust 测试，不安装驱动。可用 `--check` 非独占检查蓝牙接口、WASAPI 和编码器，结果写入日志。退出旧托盘后，`--test-stream` 会独占设备并实际发送 1800 帧系统音频，期间会切换默认媒体输出。

实机往返测试需先退出托盘、停止通话并让目标耳机处于可连接状态。在配置好下文的 Qt 环境后执行 `cargo test --manifest-path native/rust/Cargo.toml --no-default-features --locked --release real_headset_round_trip -- --ignored --nocapture`。测试会实际连接、发送系统音频、断开整副耳机再重连，检查 Windows 蓝牙状态和两次传输的帧数。

## 液态玻璃界面与对照测试

设备页、设置页、托盘快捷面板和右键菜单共用浅色和深色主题。Qt 在应用内绘制波纹背景并缓存圆角边缘的折射效果，指针移动时更新局部高光。程序不采集桌面图像。快捷面板和菜单允许少量桌面背景透出。

右键点击托盘图标，点击顶部耳机可打开主界面。点击扬声器切换静音，拖动滑块调整音量。静音时滑块变灰并保留音量位置。等待音频输出时隐藏音量条。可直接连接或断开耳机、切换登录时启动，或选择「退出服务」。按 Esc 或点击菜单外部关闭。

从仓库根目录运行下列命令。测试使用固定模拟数据，在隐藏窗口中验证玻璃高光、滑块按压反馈、选择框和音量控件。截图覆盖连接、等待、静音、低电量与设备未就绪状态，保存在 `build/rust-*.png`。Python 对照脚本读取截图中的控件信息，核对相同缩放下两版设备页和设置页的窗口尺寸和可见文本。由于两版视觉设计不同，不再要求像素相同。测试不会改动真实音量或连接。

```powershell
$qt=(Resolve-Path build/qt/6.10.2/msvc2022_64).Path
$oldPath=$env:Path
$oldPlugin=$env:QT_PLUGIN_PATH
try {
    $env:Path="$qt/bin;$oldPath"
    $env:QT_PLUGIN_PATH="$qt/plugins"
    cargo test --manifest-path native/rust/Cargo.toml --no-default-features --release --locked render_dashboard -- --ignored
} finally {
    $env:Path=$oldPath
    $env:QT_PLUGIN_PATH=$oldPlugin
}
.\build\venv\Scripts\python.exe -B -m tests.compare_dashboard
```

## Rust 播放器的 MDCT

播放器自动选择加速方式，忽略旧版的 `rust-avx2` 设置。实际使用的指令集只记录在 `rust.log` 中。`--no-avx2` 仅用于 `--check` 诊断。

默认版先检查 CPU 和操作系统支持，再由独立进程对 48 和 96 kHz 编码输出做逐字节自检。缺少支持时跳过自检，子进程启动失败、超过 5 秒、异常退出或结果不一致时本次运行回退到 SSE。可分别运行 `WinClip.exe --check` 和 `WinClip.exe --check --no-avx2` 检查两条路径。实验版使用 FFT，不参与 AVX2 选择。

默认版在 x64 启动编码器时检测 AVX2。支持时由 [mdct.rs](src/mdct.rs) 计算双声道 MDCT，按八个频点一组存放系数，两声道共享一次系数读取，并保持原有浮点累加顺序。仅为使用过的帧长创建查找表。不支持时走 C 版 SSE。C 负责加窗、量化和打包。加窗工作区和 PCM 输出缓冲区随实例复用。单独从 CMake 构建的 DLL 不需要 Rust，仍用原有 SSE 或标量路径。

实验版将加窗输入折叠到 DCT-IV，用 N/2 点混合基 FFT 和前后旋转计算，复杂度为 O(N log N)。旋转因子按长度缓存，FFT 工作区由线程复用。运行下列命令生成独立的 `build\rust\experimental-fft\WinClip.exe`，不替换默认版及安装包。

```powershell
.\native\rust\build.ps1 -LegacyDrivers -ExperimentalFft
cargo test --manifest-path native/rust/Cargo.toml --no-default-features --locked --release bench_mdct -- --ignored --nocapture
cargo test --manifest-path native/rust/Cargo.toml --no-default-features --locked --release stereo_tones -- --nocapture
```

2026-12-14，Ryzen 7 9850X3D，Release 版。每档 1000 帧，包含静音、脉冲、常量和伪随机 PCM。三种实现逐帧轮换顺序，计时覆盖一次完整编码调用，排除初始化、音频采集、蓝牙传输。数字为一次复测的中位耗时，单位为微秒。

| Hz / kbps | C SSE | Rust AVX2 | Rust FFT | FFT 与 SSE 码流不同的帧数 |
|---|---:|---:|---:|---:|
| 48000 / 320 | 75.7 | 56.9 | 45.4 | 1 |
| 96000 / 640 | 175.3 | 104.4 | 47.4 | 2 |
| 96000 / 960 | 174.3 | 103.8 | 47.1 | 6 |

AVX2 的 3000 帧及另测的 120 帧双声道音调切档均与 C SSE 逐字节相同。FFT 在归一化测试信号上的频谱最大绝对误差小于 1e-7，但持续音调切档测试中有 119/120 帧的编码结果改变。码流差异本身不能推断听感。FFT 保留为实验选项。两个发布程序均通过了 `--check` 的 100 帧 WASAPI 回采与编码检查，尚未用这两条新路径做耳机试听。

## 独立 C 编码器对照

x64 默认用 SSE 并行处理四个 MDCT 频点，保持四路累加和末次加法的顺序。保留标量实现。以下命令使用项目已有的测试虚拟环境。

```powershell
cmake -S . -B build/scalar -A x64 -DBUILD_SHARED_LIBS=ON -DL2HC_SCALAR_MDCT=ON
cmake --build build/scalar --config Release --target l2hc_native
cmake -S . -B build/simd -A x64 -DBUILD_SHARED_LIBS=ON -DL2HC_SCALAR_MDCT=OFF
cmake --build build/simd --config Release
ctest --test-dir build/simd -C Release --output-on-failure
.\build\venv\Scripts\python.exe -B tests/compare_mdct.py build/scalar/Release/l2hc_native.dll build/simd/Release/l2hc_native.dll
```

2026-12-14 在本机使用 MSVC Release，对每档 1000 帧相同的伪随机 PCM 交替调用两版 DLL。全部逐字节一致。中位时间含 Python 包装调用，排除采集、调度与发送。

| Hz / kbps | 标量 ms | SIMD ms | 加速 |
|---|---:|---:|---:|
| 48000 / 320 | 0.2283 | 0.0847 | 2.70 倍 |
| 96000 / 640 | 0.7659 | 0.1875 | 4.08 倍 |
| 96000 / 960 | 0.7668 | 0.1862 | 4.12 倍 |

## 验证边界

本机使用已经装好的两套驱动。第一次 Rust 实机发送的媒体 MTU 为 895，1800 帧中 1752 帧非静音，1000 帧预热后 800 帧为 960 kbps，待发峰值 9。第二次通过 Rust 托盘暂停和继续，前后发送 562 和 1450 帧。两次均未记录采集队列溢出或超过 40 ms 的调度迟到。暂停和退出时已检查媒体角色恢复。此后补充了电量和主题显示，断线重试有模拟测试。

发送端统计不能验证听感、无线丢包或耳机解码。采集不足一帧时补零，丢帧计数只反映本地队列溢出。未做物理断链、长期续航、升级安装、登录自启或卸载实测。
