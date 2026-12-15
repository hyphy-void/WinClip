<img src="native/desktop/winclip.svg" width="76" alt="WinClip">

# WinClip

**Windows 上的 L2HC 协议补丁**

WinClip 将 Windows 系统音频编码为 L2HC，并通过蓝牙发送到已配对的耳机。目前适配 HUAWEI FreeClip 2。程序运行在电脑上，不修改耳机固件。

这是独立的第三方开源项目，与华为无隶属、合作或授权关系。文中的品牌、型号和协议名称仅用于说明设备兼容性和技术用途，相关商标归各自权利人所有。

[桌面版构建与使用说明](native/rust/README.md) · [开发驱动与卸载恢复](native/install/README.md) · [图标源文件](native/desktop/winclip.svg)

[下载最新桌面版](https://github.com/hyphy-void/WinClip/releases/latest) · [安全、音频隐私与恢复](SECURITY.md) · [第三方声明](THIRD_PARTY_NOTICES.md) · [版本记录](CHANGELOG.md) · [构建与发布](RELEASING.md)

Windows 11 x64 需要 [Visual C++ x64 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)。请下载 `WinClip-Setup.exe` 并对照 `SHA256SUMS.txt` 核验。**安装器和开发驱动尚未签名，建议仅在测试机上使用。** 安装前请阅读安全说明。

托盘启动时和持续运行期间会检查 GitHub 正式版，成功检查后 24 小时内不再自动查询。在「音质与设置」可关闭「自动检查更新」。也可在「音质与设置 → 设备与驱动 → 检查更新」手动检查。确认后自动下载并校验，打开安装向导后选择原来的耳机并确认管理员授权。

> [Rust 原生桌面版](native/rust/README.md) 使用 Rust 采集、协商、发送和管理托盘，静态链接 C 编码器。运行时无需 Python。原有 Python 版保留，可作为对照和回退。

> [原生驱动实验版](native/README.md)已在 MediaTek 适配器和 FreeClip 2 上验证虚拟扬声器、自动切换输出、断线重连、音量控制和自适应播放。查看 [Windows 托盘管理与安装程序](native/desktop/README.md)。下文描述 WinUSB 版本，使用原生版请先阅读独立的构建、一次性启动和回滚说明。

仓库还包含独立的纯 C 编码器、WAV 编码工具和 Windows 蓝牙能力探测器。

## 通过 WinUSB 版播放系统声音

本机已构建完成。双击 **L2HC.cmd**，允许驱动切换，等到出现 `START accepted` 和 `Windows loopback` 后播放音乐。按 **Q** 停止，允许驱动恢复，等到出现 `Restored` 再关闭窗口。

- 本版本面向一副在 Windows 已配对、名称为 HUAWEI FreeClip 2 的耳机，以及 MediaTek MT6639 蓝牙接口 `0489:E110 / MI_00`。仅验证了这组硬件。需要非蓝牙键鼠。
- 运行时临时将这块蓝牙接口切换到微软 WinUSB。其他使用该适配器的蓝牙设备会断开。通过 Bumble 用户态蓝牙栈播放，Windows 音频设置中不会新增 L2HC 输出设备。
- 使用 WASAPI 回环采集启动时的默认播放设备，原扬声器可能同时发声。默认发送增益为 25%，请从小音量开始。播放器不更改 Windows 音量，不采集麦克风。要只在耳机播放本地文件，可使用 WAV 模式。
- 不要直接关闭窗口。若异常退出，先确认播放器进程已经结束，再在项目目录运行 `.\L2HC.cmd --restore`。恢复前请保留构建目录和 `%LOCALAPPDATA%\L2HC\restore.json`。
- 本机已经同步过 FreeClip 2 的配对，日常使用无需同步。独立栈的配对以当前 Windows 用户的 DPAPI 加密保存在 `%LOCALAPPDATA%\L2HC\pairing.dpapi`。重新配对后若要更新 Windows 的对应记录，可显式加 `--sync`。该选项在恢复时将这副耳机的新配对通过本地临时文件交给 BlueCaster 辅助程序，结束后删除临时文件。不同步时 Windows 可能需要重新配对。

```powershell
.\L2HC.cmd
.\L2HC.cmd --seconds 30 --gain 0.2
.\L2HC.cmd --source wav --wav "音乐.wav" --rate 48000
.\L2HC.cmd --source tone --seconds 10
.\L2HC.cmd --rate 96000 --bitrate 640 --gain 0.10
.\L2HC.cmd --rate 96000 --bitrate 960 --warmup 10 --gain 0.10
.\L2HC.cmd --source tone --rate 96000 --bitrate 960 --warmup 10 --seconds 70 --gain 0.30
.\L2HC.cmd --source probe
.\L2HC.cmd --restore
```

`--source probe` 会切换驱动并主动执行能力协商，但不播放。仅需查看 Windows 原生协商时使用下文的 `l2hc-probe.exe`。WAV 模式接受与 `--rate` 相同采样率的单声道或双声道 16/24/32 bit 整数 PCM。默认 48 kHz、320 kbps。实时播放可选 320、640、960 kbps，后两档超出耳机声明范围。不会回落到 SBC 或 AAC。测试音默认发送增益为 30%，峰值为满幅的 25% 乘以 `--gain`，0.30 表示 30% 发送增益，不改变 Windows 音量。

96 kHz / 960 kbps 建议用 `--warmup 10` 先发送 10 秒 640 kbps，再在同一连接上切换码率，保留声道历史。起播时间包含在 `--seconds` 内，默认不设起播段。若 WAV 短于起播段，将不会进入目标档。日志里的 `target_frames` 和 `target_kbps` 排除起播段。`payload_kbps` 统计全程编码载荷，不含 RTP 或蓝牙开销。队列积压超过 100 包时终止并恢复驱动。

播放器在 96 kHz 下使用纯 C 的 `l2hc_native_set_v2_96k`，共享 7 位帧头，左右声道独立编码。每帧 960 个采样点，640 kbps 对应 800 字节，960 kbps 对应 1200 字节。MTU 为 895 时，后者拆为两个带头各 613 字节的包，时间戳相同，序列号递增。离线 `l2hc-enc.exe` 保留 Linux 原有格式，96 kHz 裸帧与播放器格式不同。

### 自适应码率

本机当前用户已启用 `%LOCALAPPDATA%\L2HC\adaptive-default` 标记。存在该文件时，无参数启动 `L2HC.cmd` 使用下面的自适应配置，显式传入播放参数则使用命令行配置。该标记不注册开机自启。删除标记可恢复项目原来的无参数默认值。

后台播放时双击 `Stop-L2HC.cmd` 或运行 `.\L2HC.cmd --stop` 请求停止，按提示允许恢复驱动。当前后台实例日志在 `build/continuous.log` 和 `build/continuous.err`。正在播放时请勿直接执行 `--restore`。

```powershell
.\L2HC.cmd --bitrate auto --gain 0.10
```

自动选择 96 kHz、24 bit、双声道，前 10 秒使用 640 kbps。起播结束且最近 2 秒每帧发送后待完成的 ACL 包不超过 5 个时，切到 960 kbps。可用 `--warmup 0` 直接从 960 开始。固定码率的命令不启用自适应。

- 每 10 ms 采样一次蓝牙控制器的待完成包数。连续 5 帧达到 12 包，或单帧达到 24 包，下一帧切到 640 kbps。
- 首次降档至少保持 640 kbps 约 15 秒。如果回升后不足 45 秒就再次降档，最低保持时间依次增至 30、45、60 秒，连续保持 960 kbps 达 45 秒后重置。回升还要求最后 1500 帧（约 15 秒）待完成包数都不超过 5。两档共用连接、编码器历史、RTP 时间戳和序列号。
- 在 640 kbps 仍出现超过 100 包的积压时，停止播放并恢复驱动。这个策略只观察本机发送队列，无法直接测量耳机端丢包或解码状态。
- `RESULT` 中 `frames_by_kbps` 包含起播段，`adaptive_down` 和 `adaptive_up` 只计拥塞降档和恢复，首次升档不计。自适应模式的 `target_kbps` 是起播时间之后两档的平均载荷码率。

## 实机验证

| 环节 | 本机结果 |
| --- | --- |
| Windows 自带协议栈 | SEID 2 SBC、SEID 10 AAC |
| 独立栈完成 Hiecho 服务、设备、音频能力交换后 | 增加 SEID 18（0x4C36）和 SEID 26（0x4C37） |
| SEID 26 的厂商信息 | `7D 02 00 00 37 4C 02 14 01 60`，按 FreeClip 2 布局解读为 L2HC 2.0、24 bit、48/96 kHz、144/192/320 kbps |
| 耳机接受的配置 | `7D 02 00 00 37 4C 02 04 01 60`，48 kHz、24 bit、双声道，实际发送 320 kbps |
| 媒体通道 | MTU 895，每 10 ms 一包，12 字节 RTP 头、1 字节载荷头、400 字节编码帧 |
| 听音验证 | 15 秒升调测试音和 45 秒系统音乐均获实际听音确认，系统音乐共 4,500 帧 |
| 启动器复测 | 1,200 帧非静音系统音频，关闭后恢复原驱动并确认 Windows 自动重连 |

### 96 kHz / 24 bit 实测

FreeClip 2 接受了 `7D 02 00 00 37 4C 02 10 01 60`。保留耳机的码率掩码，按实发帧长度计算码率。下列数值为发送端统计，听感由佩戴者确认。

| 载荷档位 | 实测结果 |
| --- | --- |
| 640 kbps | 系统音乐 60 秒，6000 帧非静音，639.96 kbps，回环队列零丢帧，音乐清楚连续 |
| 704 kbps（临时实验） | 单包发送 15.1 秒，耳机无声，未保留此档 |
| 960 kbps 测试音 | 640 起播 10 秒后，均分两包连续发送 60 秒，6000 帧，959.99 kbps，三音符清楚重复 |
| 960 kbps 音乐（当前方案） | 640 起播 10 秒后，均分两包持续 120 秒，12000 帧非静音，959.99 kbps。全程采集队列零丢帧，最大发送帧间隔 26.11 ms，ACL 待完成数峰值 31，结束归零，试听清楚连续 |
| 960 kbps 音乐（对照） | 680＋520 字节分片时听感清楚，但目标段约 48 秒后积压超过 100 包，自动停止 |

高码率对无线环境敏感。直接以 960 kbps 开流曾出现无声和持续拥塞。起播段和分包方式均有变化，尚无法单独确定原因。近距离可以尝试 960 kbps，移动或遇到断续时建议使用 640 kbps。

自适应实测按用户要求提前结束，持续 710.83 秒。71,080 帧中 39,371 帧为 960 kbps，31,709 帧为 640 kbps。发生 17 次降档、16 次回升，结束时在 640 kbps。试听未察觉切换。WASAPI 在后段报告采集不连续，不能据此认定全程无音频缺失。

协商字段参考 [CodecInjectorL2HC 的协议资料](https://github.com/LostMyMind/CodecInjectorL2HC/tree/d90aba1/codec-l2hc/src/main/cpp)。播放器不加载 Android 专有编码库。上述结果只验证这组设备和实际播放参数，不能据此推断其他固件表现、音源原始采样率、耳机内部位深或无损播放。

## 首次构建播放器

需要 Git、Python 3.12 或更高版本（实测 3.14 x64）、Visual Studio 2026 C++ Build Tools、Windows SDK、支持 VS 2026 的 CMake、Rustup 的 stable MSVC 工具链。运行 `.\setup.cmd` 创建独立 Python 环境、构建 DLL 和工具、编译驱动辅助程序并测试。构建期间不会切换驱动。

- [Bumble](https://github.com/google/bumble) 负责蓝牙协议，SoundCard 负责系统回环。依赖见 [requirements.txt](player/requirements.txt)。
- 使用 [BlueCaster 固定版本](https://github.com/SeiyaFunaokaJP/BlueCaster/tree/9033e086dead171a1fa32ca688ec87823e36be7c) 的驱动辅助程序和 MediaTek 初始化资料，保留 [MIT 声明](player/LICENSE-BlueCaster.txt)。MT6639 的 RAM 固件从本机原厂驱动包读取，未随项目分发。
- 下文的独立 CMake 命令适用于只使用编码器或被动探测器的场景。


源码、查找表及基础测试来自 [L2HC-native-linux 的 d702e2d](https://github.com/darakcheeff/L2HC-native-linux/tree/d702e2d44f1222b58598d144e8547721de54b83d)，保留上游 [MIT 许可](LICENSE)。移植调整了结构体布局声明、编译器指令和移位运算，并增加参数检查。无需 PipeWire、BlueZ 或 Android 运行库。

## 构建与测试

在项目根目录使用 PowerShell。需要 CMake 3.21 以上和支持 C11 的工具链。使用 Visual Studio 2026 时需要支持该生成器的 CMake 版本，本机验证使用 4.4.2。

### MSVC x64 静态库

```powershell
cmake -S . -B build/msvc -G "Visual Studio 18 2026" -A x64
cmake --build build/msvc --config Release
ctest --test-dir build/msvc -C Release --output-on-failure
```

使用 VS 2022 时将生成器改为 `Visual Studio 17 2022`。

### MSVC x64 DLL

```powershell
cmake -S . -B build/dll -G "Visual Studio 18 2026" -A x64 -DBUILD_SHARED_LIBS=ON
cmake --build build/dll --config Release
ctest --test-dir build/dll -C Release --output-on-failure
```

DLL 和导入库位于 `build/dll/Release/`。

### MinGW-w64 和 Ninja

缺少工具时可用 `scoop install cmake ninja gcc` 补齐。

```powershell
cmake -S . -B build/mingw -G Ninja -DCMAKE_C_COMPILER=gcc -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON
cmake --build build/mingw
ctest --test-dir build/mingw --output-on-failure
```

## WAV 转 L2HC

```powershell
.\build\msvc\Release\l2hc-enc.exe input.wav output.l2hc
.\build\msvc\Release\l2hc-enc.exe -b 960 "音乐 片段.wav" high.l2hc
```

- `-b` 或 `--bitrate` 可选 320、480、640、960 kbps，默认 320。输出路径须为新文件。
- 输入支持 RIFF/WAVE 整数 PCM 和扩展 PCM，单声道或双声道，16、24、32 bit，44.1、48、88.2、96 kHz。浮点 WAV 需先转为整数 PCM。
- 不重采样。44.1/48 kHz 每帧每声道 480 点，88.2/96 kHz 为 960 点。末帧不足补零，工具会报告补零数。输出是连续裸帧，不含 WAV 头、原始长度或 RTP 封装。请另存原始参数和采样点数。
- 成功退出码为 0，文件或编码错误为 1，用法错误为 2。

## 接入

链接 CMake 目标 `l2hc_native`，包含 [l2hc_native.h](include/l2hc_native.h)。按顺序调用 `l2hc_native_create`、`l2hc_native_set_param`、逐帧调用 `l2hc_native_encode`，最后调用 `l2hc_native_destroy`。创建失败返回空指针，设置和编码成功返回 0。首次创建会初始化共享查找表，应在启动多个编码线程前完成。

以 48 kHz、24 bit、双声道、320 kbps 为例，每声道 480 个采样点，输入 2880 字节，输出 400 字节。24 bit PCM 每个采样占 3 字节。输出参数 `out_bytes` 只返回实际长度，调用方应为输出分配 `L2HC_MAX_FRAME_BYTES` 字节。上游按四舍五入的整数毫秒计算帧长，88.2 kHz、960 点、960 kbps 时可达 1320 字节。

## 验证范围

- `correctness` 检查连续 50 帧双声道测试音的帧长和同步字节。
- `encoder` 对照未修改上游生成的两帧校验值，并检查多种采样率、位深、声道数和码率组合的输出长度、缓冲区边界及异常输入。
- 有 Python 3.8 以上时，CTest 自动加入 `cli_linux_reference`。它生成六份 WAV，核对 Linux 默认构建的 SHA-256，并检查中文路径、奇数长度元数据、扩展 PCM、截断、错误输入和输出防覆盖。日常测试无需 Linux 或 QEMU。

以上均为离线测试。实机协商和听音结果见本文开头。

## 复现 Linux 对照

基准来自 QEMU 中的 Alpine Linux x86-64、GCC 14.2.0、未修改的上游 d702e2d。上游 Makefile 默认使用 `-O3 -ffast-math`。Windows 显式按四路累加 MDCT 内积，匹配这次 Linux 构建的求和顺序。六组输入包含脉冲、三角波、静音和双声道正弦波，共 75 帧、62,000 字节，MSVC 和 MinGW 的输出均与默认基准逐字节相同。

不同编译选项会改变浮点舍入。`tests/linux_fast.sha256` 是默认基准，`tests/linux_strict.sha256` 是同一套源码改用 `-O2` 的对照。后者有四组与默认结果不同，因此不能推断任意构建和输入都一致。

在 Linux 项目根目录执行以下命令。参考程序直接读原始 PCM，与 Windows WAV 解析器相互独立。

```sh
mkdir -p build/reference
cd build/reference
git clone https://github.com/darakcheeff/L2HC-native-linux.git upstream
git -C upstream checkout d702e2d44f1222b58598d144e8547721de54b83d
python3 ../../tests/vectors.py
gcc -O3 -ffast-math -fPIC -shared upstream/src/l2hc_native.c -lm -o libl2hc.so
gcc -Iupstream/include ../../tests/linux_ref.c -L. -ll2hc -Wl,-rpath,'$ORIGIN' -o ref
for f in *.pcm; do ./ref "$f" > "${f%.pcm}.l2hc" || exit 1; done
sha256sum -c ../../tests/linux_fast.sha256
```

将生成的六个 `.l2hc` 文件放入 Windows 项目的 `build/reference`，执行逐字节比较。省略最后一个目录参数时只比对已保存的哈希值。

```powershell
python -B tests/test_cli.py build/msvc/Release/l2hc-enc.exe build/reference
```

## Windows 蓝牙能力探测

`l2hc-probe.exe` 读取 Windows 蓝牙栈与耳机重连时的 AVDTP 协商。它不接管适配器，不切换编码器，也不向耳机主动发送请求。

1. 先按上文构建 MSVC Release。运行 `.\build\msvc\Release\l2hc-probe.exe --list` 查看设备名称、12 位十六进制地址和连接状态。
2. 对于已配对的单副 HUAWEI FreeClip 2，可双击项目根目录的 `probe-freeclip.cmd`，允许管理员提示。其他设备请在管理员 PowerShell 中运行 `.\build\msvc\Release\l2hc-probe.exe --watch 112233445566`，将示例地址换成目标地址。
3. 看到 `READY` 后，在 Windows 蓝牙设置中断开再连接耳机，无需取消配对。等待 60 秒自动结束。脚本会把本次输出写入 `build/probe-report.txt`，再次运行会覆盖该报告。报告包含目标设备地址，分享前请脱敏。

实时模式按 [BTHPORT 事件 402](https://github.com/wireshark/wireshark/blob/master/extcap/etl.c) 的 HCI 类型读取数据，利用连接完成事件绑定目标地址和句柄，在内存中重组 ACL。只解析与主机请求匹配的 GetCapabilities 或 GetAllCapabilities 成功响应。能观察到 Discover 时按音频接收端 SEID 筛选，否则标记为角色未核实。监听期间系统可能产生其他蓝牙设备的事件，不保存原始流量。不要直接关闭监听窗口。意外中断留下同名会话时，可用管理员命令 `logman stop L2HC-Capability-Probe -ets` 终止它。

- `Vendor ID`、`Codec ID` 和十六进制字节来自响应。版本和字段解释依据第三方逆向资料。0x4C37 使用 [FreeClip 2 的字段定义](https://github.com/LostMyMind/CodecInjectorL2HC/blob/HEAD/codec-l2hc/src/main/cpp/l2hc_codec_info.h)，0x4C35 和 0x3500 只按 [Linux 项目文档](https://github.com/darakcheeff/L2HC-native-linux/blob/d702e2d44f1222b58598d144e8547721de54b83d/docs/L2HC_SPECIFICATION.md) 暂作部分解释。不会从型号填充缺失值。
- 耳机宣告的档位不等同于当前播放配置，也不能据此确认每种组合都能播放。Windows 可能只查询部分端点，日志也可能截断。缺少 L2HC 响应时结论为未知。仅支持单个 AVDTP 信令包，支持底层 HCI ACL 分片重组。
- `--caps` 可离线解析服务能力 TLV，不包含 AVDTP 信令头。例如下面是构造的样本，不能当作实测数据。

```powershell
.\build\msvc\Release\l2hc-probe.exe --caps "01 00 07 0d 00 ff 7d 02 00 00 37 4c 02 14 01 60 00"
```

探测返回 0 表示找到可识别的 L2HC 通告，2 表示调用或跟踪错误，3 表示没有可确认的 L2HC 通告。

### FreeClip 2 使用 Windows 原生协议栈时的记录

在 MediaTek Bluetooth Adapter 和 Windows 原生蓝牙栈上，连续两次重连都只发现两个音频接收端点。以下为 GetAllCapabilities 返回的 Media Codec 内容，包含媒体类型和编码类型。

| SEID | 原始字节 | 解读 |
| --- | --- | --- |
| 2 | `00 00 3F FF 02 35` | SBC，44.1/48 kHz，bitpool 2–53 |
| 10 | `00 02 80 01 8C 83 82 70` | AAC，44.1/48 kHz，VBR，码率字段 230000 bps |

第二次监听还在 Discover 前观察到以 `3F 04 03`、`3F 01 01`、`3F 04 01` 开头的 L2CAP Echo 请求。探测器仅报告这类请求的前三个字节和可识别的 0xFE35 服务查询，不回应或修改协议。这两次原生协议栈监听没有观察到 L2HC 端点。独立栈已成功获取能力，详见本文开头。可对照[第三方的 Hiecho 记录](https://github.com/LostMyMind/CodecInjectorL2HC/blob/HEAD/codec-l2hc/src/main/cpp/l2c_echo_protocol.h)检查端点公布条件。
