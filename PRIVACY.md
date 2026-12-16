# WinClip 隐私政策

适用于 WinClip Windows 桌面版。当前版本、旧镜像版和双驱动版的联网与配对行为有所不同。WinClip 无需注册账号，不内置使用统计或自动上传故障日志的服务。

## 播放、蓝牙与通话

- WinClip 读取本机蓝牙适配器、配对设备名称和地址、音频端点、音量、连接和电量状态，用于选择耳机、切换驱动及恢复播放。设备名称可能含个人信息。
- 发送到所选播放端点的混音会在本机内存中处理并通过蓝牙传给耳机，可能包括其他应用、系统提示和通话声音。当前版本的 USB/IP 服务只监听本机 `127.0.0.1`。同一适配器上的其他设备数据也会经过本机蓝牙桥。
- 当前版本由 Windows 管理配对和通话。使用免提功能时，语音数据经本机桥接转发。程序会检查录音会话状态和相关进程号，以协调通话与媒体播放。正常播放和通话不会将音频写入日志或上传至互联网。通话应用本身如何处理声音由该应用决定。
- 旧镜像版可能另存当前用户受 Windows DPAPI 保护的 `pairing.dpapi`。当前版本不需要用户导出配对密钥。不要提交配对文件、驱动备份或包含设备标识的原始日志。

## 何时联网

| 版本或操作 | 用途与控制方式 |
| --- | --- |
| 当前版本安装 | 缺少 USBip 时，安装器会从 GitHub 下载并验证 [usbip-win2](https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.8.1)。可在安装前取消，或先自行安装兼容版本。USBip 独立安装和卸载。Windows 验证签名时也可能访问证书服务。 |
| 当前版本与镜像版日常播放 | 不执行双驱动版的 GitHub 自动更新检查。蓝牙桥通过本机回环通信。 |
| 原版双驱动桌面程序 | 默认向 GitHub 查询最新版本，成功后 24 小时内不再自动查询。在「音质与设置」关闭「自动检查更新」，或启动前创建空文件 `%LOCALAPPDATA%\L2HC\disable-updates`。手动检查和确认下载仍可联网。 |

GitHub 及其下载服务可收到 IP 地址、请求时间、请求路径和客户端标识。这些请求不附带耳机地址、音频、密钥或日志。请参阅 [GitHub 隐私声明](https://docs.github.com/zh/site-policy/privacy-policies/github-general-privacy-statement) 和 [Microsoft 隐私声明](https://privacy.microsoft.com/zh-cn/privacystatement)。从源码构建会另行访问软件包和源码托管服务。

## 查看与清理

偏好、状态及诊断日志位于 `%LOCALAPPDATA%\L2HC`，包括 `rust.log` 和 `rust.old`。日志可能含时间、设备名称或地址、进程号、文件路径、播放统计及错误。当前版本在 `%ProgramFiles%\WinClipUSB\usb` 保存适配器配置及驱动切换期间的恢复信息。原版的驱动助手还在 `%ProgramFiles%\WinClipDriver` 保存配置和诊断记录。

卸载 WinClip 后，Windows 配对、用户设置、日志和单独安装的 USBip 会保留。退出托盘、确认原厂蓝牙已恢复后，可按需删除个人日志和偏好。多个版本共用用户目录，恢复未完成时请保留 `restore.json` 及驱动备份。删除旧版配对记录可能需要重新配对。不要直接删除驱动目录。

向 [WinClip 项目](https://github.com/hyphy-void/WinClip)反馈问题前，请先遮盖设备地址、用户名及其他个人信息。公开讨论对所有人可见。涉及隐私泄露时，请通过项目的私密安全报告渠道联系维护者。
