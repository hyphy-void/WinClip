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

## 发布顺序

1. 更新 CHANGELOG.md 和版本。检查工作区，确认没有录音、配对资料、日志或本机配置。提交到 main 后等待 Windows 工作流成功。
2. 在同一提交执行 `$tag = "v$(& native/version.ps1)"`，再执行 `git tag -a $tag -m "WinClip $tag"` 和 `git push origin $tag`。普通分支、PR 和手动运行只有读权限。版本不符的标签会失败。
3. 标签流水线在 Windows 上重新构建和测试，再由独立的发布作业校验制品、上传草稿和公开 Release。检查 GitHub 最新版、安装包及摘要。不要覆盖已发布的标签。若上传中断，检查未发布的草稿并清理该草稿后重试。
4. 公开后 verify-release 作业会在另一台 Windows 主机上下载并核验新包，自动查找上一个稳定版本，调用其 GitHub 更新器，再检查新程序、驱动文件、保留文件及同版本再次检查。该作业失败不会撤销已经公开的版本。下面的复现命令仅适用于仍是最新版本的目标。

```powershell
& tests/release.ps1 -Version 0.1.0 -UpgradeTo 0.1.1
```

## 硬件验收

在符合驱动签名条件的独立 Windows 11 测试机上配对一副 FreeClip 2。记录原厂立体声驱动、输出和音量，向导安装后检查 UAC、计划任务、虚拟输出和实际播放。使用设置页检查更新并选择同一设备，核对偏好、播放和版本。选择「退出服务」确认普通立体声输出恢复，再卸载并检查任务和虚拟设备已移除。自动化测试不覆盖这些实机步骤。
