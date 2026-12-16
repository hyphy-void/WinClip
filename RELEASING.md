# 构建与发布

桌面版的版本来源是 [native/rust/Cargo.toml](native/rust/Cargo.toml) 中的 package.version。修改后在 native/rust 下执行 `cargo metadata --offline --format-version 1` 同步 Cargo.lock 的本地包版本。版本格式为三个不带前导零的十进制数，每段 0 至 65535。驱动 INF 的 DriverVer 用于 Windows 设备匹配和排序，独立维护，应用更新不改动它。

## 本地复现

需要 Windows x64、PowerShell 7.4+、Visual Studio C++、SDK 10.0.26100.0、Python 3.13、Rust stable MSVC、CMake、NSIS 和 aqtinstall。首次运行需要联网。下列流程不安装内核驱动。

```powershell
cmake -S . -B build/msvc -A x64
cmake --build build/msvc --config Release
ctest --test-dir build/msvc -C Release --output-on-failure
& native/bth/build.ps1
& native/audio/build.ps1
& native/rust/build.ps1
& tests/install.ps1 -Installer build/rust/WinClip-Setup.exe
```

安装测试使用同一个 NSIS 安装器的 `/S /PORTABLE /D=新目录` 模式。它解包实际程序、依赖、许可和驱动文件，跳过设备预检、托盘退出、快捷方式、注册表、管理员操作及设备部署。空目录测试核对三个 PE 的文件与产品版本，运行驱动包哈希校验并编码一帧静音。保留测试目录以便检查。

## 蓝牙共享版滚动测试

推送到 `main` 后，Windows 工作流通过检查才会刷新 [shared-rolling 预发布](https://github.com/hyphy-void/WinClip/releases/tag/shared-rolling)，说明来自 [docs/shared-rolling.md](docs/shared-rolling.md)。工作流检查当前主分支，跳过过期提交。只更新无附件的源码预发布，不改变 Latest。GitHub 自动生成源码压缩包。两项 USB 编号获批并完成候选包验收前，请勿上传私测二进制。

`shared-usb` 在单独的 GitHub 托管 Windows 运行器上用 CPython 3.14 和 VS 2026 构建完整的 NSIS 安装器。PR、主分支、版本标签和手动构建都会执行检查。该任务只读仓库，用 7-Zip 解包核对程序和声明，不安装程序、不连接设备、不调用签名服务，也不上传共享版产物。要在新的工作目录中复现，请安装上述依赖，确保 `7z.exe` 在 PATH 中，在 PowerShell 7.4+ 中执行以下命令。使用 VS 2022 时把生成器改成 `Visual Studio 17 2022`。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:CMAKE_GENERATOR = 'Visual Studio 18 2026'
$env:PIP_CONSTRAINT = "$PWD\native\rust\usb-notices\reviewed.txt"
& tests/usb-ids.ps1
.\setup.cmd
& native/rust/build.ps1 -SharedUsb -VerifySources
& tests/shared-signing.ps1
```

`-VerifySources` 保持私测编号，同时启用候选构建的严格依赖和源码校验。核对 `build/shared-usb/usb-notices/Review.md`、`Runtime.txt` 和 `build/usb-sources/shared-usb/`。依赖变更时先检查上游许可、声明和源码版本，再更新 [reviewed.txt](native/rust/usb-notices/reviewed.txt)。如果 DLL 清单出现残留文件，请在干净的构建目录中复现。

`build/shared-audit/shared-usb/signing-scope.json` 记录七个自研 EXE 的相对路径与 SHA-256，旁边的 `Uninstall.exe` 是 NSIS 嵌入前导出的副本。候选版使用与候选目录同名的独立审计目录。清单只用于核对当前构建，不能直接作为签名请求。正式接入前按 [Code signing policy](CODE_SIGNING.md) 明确审批人，核实 MFA、[基金会条款](https://signpath.org/terms) 和 [GitHub 构建来源验证](https://docs.signpath.io/trusted-build-systems/github)。获批后才在策略及发布页标注签名服务和证书来源。

实际启用基金会证书后，按[官方条款](https://signpath.org/terms)在签名政策中加入以下署名，并在每次下载页链接该政策。

> Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/)

新装测试需覆盖已有兼容 USBip、未安装 USBip、现有安装不完整和下载失败。首次安装 USBip 完成后应返回 3010，提示手动重启。可运行 `build/usb-session/Release/winclip-prerequisite.exe check` 检查现有依赖，0 表示可复用，10 表示未安装。用 `verify <官方安装文件路径>` 单独校验安装程序，不执行安装。

## 蓝牙共享版的独立验收

下方的标签工作流仍只发布原版。共享版沿用桌面程序版本号，禁止将本地的 `WinClip-Shared-Setup.exe` 当作正式版上传。

1. 按[用户态版文档](native/usb/README.md)准备依赖，在本机执行 `& tests/usb-ids.ps1` 和 `& native/rust/build.ps1 -SharedUsb`。构建会执行 Rust、Python、USB 助手测试，并生成 `usb-notices/Review.md`。核实其中的版本、原生依赖、许可和对应源码交付，检查安装器及可执行文件签名。
2. 按[设备编号说明](docs/usb-id-request/README.md)核实两个标识的分配依据，用 `-SharedUsb -ForDistribution` 和已分配的两组编号重建。检查独立生成的 `WinClip-Shared-Candidate-Setup.exe` 和候选目录，确认包内没有自研驱动、固件、USBip 客户端、配对信息或日志。验证独立安装的 USBip 版本、签名与卸载入口。
3. 在目标 Windows 环境安装候选包，用 `tests/shared-usb.ps1 -Player "$env:ProgramFiles\WinClipUSB\WinClip.exe" -Seconds 300 -Cycles 3 -CheckCalls` 复测。另测双路有声输出、持续播放、耳机重连、通话与返回、故障恢复、睡眠唤醒和卸载。麦克风实测须事先征得使用者同意。记录设备、驱动版本、时长、丢帧、剩余队列、异常及复现步骤。验证普通用户启动不弹 UAC，卸载后保留原配对和独立的 USBip 安装。
4. 按[常驻共享复测](native/usb/README.md#常驻共享复测)验证停止和启动 L2HC 时两台虚拟设备持续在线，默认设置下其他耳机播放和默认输出保持稳定。测试时使用安装目录中的播放器和候选包的设备编号。结束共享或退出托盘后检查两台虚拟设备都已移除，原厂蓝牙已恢复。

安装后运行 `& tests/shared-install.ps1 -Payload $candidateDirectory`，传入本次生成的候选目录。它只读核对文件哈希、任务和卸载入口。再核对 `build/usb-sources/` 下与本次候选目录同名的源码目录及其摘要。共享版安装包和对应源码需要一起交付。

## 原版发布顺序

1. 更新 CHANGELOG.md 和版本。检查工作区，确认没有录音、配对资料、日志或本机配置。提交到 main 后等待 Windows 工作流成功。
2. 在同一提交执行 `$tag = "v$(& native/version.ps1)"`，再执行 `git tag -a $tag -m "WinClip $tag"` 和 `git push origin $tag`。普通分支、PR 和手动运行只有读权限。版本不符的标签会失败。
3. 标签流水线在 Windows 上重新构建和测试，再由独立的发布作业校验制品、上传草稿和公开 Release。检查 GitHub 最新版、安装包及摘要。不要覆盖已发布的标签。若上传中断，检查未发布的草稿并清理该草稿后重试。
4. 公开后 verify-release 作业会在另一台 Windows 主机上下载并核验新包，自动查找上一个稳定版本，调用其 GitHub 更新器，再检查新程序、驱动文件、保留文件及同版本再次检查。该作业失败不会撤销已经公开的版本。下面的复现命令仅适用于仍是最新版本的目标。

```powershell
& tests/release.ps1 -Version 0.1.0 -UpgradeTo 0.1.1
```

## 硬件验收

在符合驱动签名条件的独立 Windows 11 测试机上配对一副 FreeClip 2。记录原厂立体声驱动、输出和音量，向导安装后检查 UAC、计划任务、虚拟输出和实际播放。使用设置页检查更新并选择同一设备，核对偏好、播放和版本。选择「退出服务」确认普通立体声输出恢复，再卸载并检查任务和虚拟设备已移除。自动化测试不覆盖这些实机步骤。
