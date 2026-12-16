# WinClip 安全与隐私

WinClip 是独立项目，未经设备厂商认证。当前用户态安装包为 `WinClip-UserMode-Setup.exe`，尚未签名。安装前请核对发布页的 SHA-256，阅读[使用与恢复说明](native/usb/README.md)、[Code signing policy](CODE_SIGNING.md) 和[隐私政策](PRIVACY.md)。

## 旧双驱动版本

以下驱动说明仅适用于历史发布中的 `WinClip-Setup.exe`。

**安装器和两个内核驱动尚未签名。** 内核故障可能导致失声、蓝屏或重启。正常的 [Windows 驱动签名策略](https://learn.microsoft.com/windows-hardware/drivers/install/kernel-mode-code-signing-policy--windows-vista-and-later-) 可能阻止安装或在重启后拒绝加载。建议限于可恢复的测试机。安装器不会修改启动配置、导入根证书或自行重启。请保留原厂驱动和可用的备用音频输出。

### 驱动工作方式

- L2hcAudio 基于 Microsoft SysVAD，创建一个 ROOT\L2hcAudio 虚拟播放端点。普通用户进程通过 WASAPI 回环读取路由到该端点的混音，编码为 L2HC。
- L2hcBth 临时接管选定耳机的蓝牙 Audio Sink 子设备，通过 Windows 蓝牙栈的 L2CAP 通道发送信令和音频。蓝牙适配器、其他耳机及耳机固件不需要更换。INF 的兼容 ID 通用于 A2DP，暂存后 Windows 将来可能将其列为其他设备的候选。驱动允许本机交互用户读写传输接口，请勿在不受信任的共享电脑使用。
- 安装助手核对设备、原厂 INF 和节名，并按编译时固定的 SHA-256 检查两个驱动包的 INF、SYS 和 CAT。校验可以发现包混用，不能证明发布者身份。

### 权限及持久化

托盘和更新检查以当前用户运行。安装、覆盖安装和卸载时通过 UAC 调用 l2hc-install.exe，用于暂存驱动、绑定或还原指定实例、管理虚拟端点、设置或移除按需计划任务。拒绝授权可能保留程序文件。登录启动偏好保存在当前用户的 Run 项。

- WinClip-DriverSession-v1 以管理员 S4U 身份运行受保护的 %ProgramFiles%\WinClipDriver\l2hc-install.exe driver-session。目标地址和已发布的 INF 名称来自该目录的 device.txt。托盘启动请求启用驱动，持有互斥锁维持会话。
- L2HC-AudioRepair-v1 在虚拟输出异常缺失时按需调用系统 PnPUtil 重启 L2hcAudio。两项任务不配置定时触发器。桌面用户可请求执行，不能通过播放器提供任意任务命令。
- 驱动会话影响整台机器。不要在多个用户会话中同时切换。不要从他人可写的目录运行安装助手，授权前请确认文件来源。

### 音频、日志和联网

系统提示音、通话和其他应用的播放内容只要进入该端点，就可能通过蓝牙传给选中的耳机。音频在本机内存中处理，不上传到互联网。发布驱动以 [NoRecording.cpp](native/audio/NoRecording.cpp) 替换 SysVAD 文件写入。静音恢复只查询录音会话活动状态和进程号，不采集麦克风样本。

%LOCALAPPDATA%\L2HC 保存偏好、恢复标记和 rust.log / rust.old。驱动助手在受保护目录保存配置、session.log 和可能的 output-error.log。日志可能含设备标识、连接时间、进程号和错误详情。分享前请脱敏。默认卸载保留个人设置和日志，彻底卸载也会保留蓝牙配对及开发备份。旧版 WinUSB 的配对同步机制见 [旧版播放器说明](docs/tools.md#通过-winusb-版播放系统声音)。

启动托盘时和运行期间每小时判断是否需要查询，成功检查后 24 小时内不再自动查询。在「音质与设置」关闭「自动检查更新」或创建空文件 %LOCALAPPDATA%\L2HC\disable-updates 可关闭自动查询。手动入口在「音质与设置」。请求发送到 [GitHub Releases](https://github.com/hyphy-void/WinClip/releases)，服务端可见 IP 和通用客户端标识，不发送耳机地址、音频或日志。经确认后下载并验证稳定版安装器，仍需完成安装向导和必要的 UAC。显式便携版命令 --update-portable 表示同意更新该副本，不安装驱动。下载的安装器可能留在用户临时目录 WinClip-*。

更新只接受固定仓库的更高三段版本，校验资产地址、体积和 [GitHub API 提供的 SHA-256](https://docs.github.com/rest/releases/assets)。哈希与文件来自同一信任域，无法抵御发布账户或构建环境同时失陷。如有疑虑，请取消安装并核对源码。

### 恢复原厂驱动

1. 选择托盘「退出服务」。关闭主窗口只会隐藏界面。会话助手在互斥锁释放或播放器异常退出后尝试将目标绑定回 Windows 的 microsoft_bluetooth_a2dp_src.inf（BthA2dpSrc），并停用虚拟输出。异常断电、助手故障、设备离线或设备占用可能阻止恢复。
2. 重新连接耳机，在 Windows 声音设置确认普通立体声输出。若仍异常，从「已安装的应用」卸载 WinClip。卸载会尝试还原蓝牙驱动、移除虚拟设备和匹配任务。返回 3010 时重启后重试。
3. 若向导不可用，退出托盘，在管理员 PowerShell 中从可信安装目录运行以下命令。先核对设备列表，目标不明确时停止并参阅[按实例回滚](native/install/README.md)。

```powershell
$tool = "$env:LOCALAPPDATA\Programs\L2HC\build\native\install\l2hc-install.exe"
& $tool list
& $tool revert
& $tool list
```

如仍无法恢复，请在设备管理器检查该耳机的立体声子设备及 Microsoft 驱动，勿批量删除蓝牙适配器或系统驱动包。

## 私下报告

优先使用仓库 Security 页的私密漏洞报告入口（如已启用）。若不可用，请在 Issues 仅请求与维护者建立私密联系。请提供版本、Windows 构建号和脱敏的复现步骤，勿公开音频、配对密钥或可利用的漏洞细节。
