# 旧双驱动版的安装与回滚

本页仅适用于 L2hcBth 和 L2hcAudio。若当前版本退出后蓝牙没有恢复，请按[恢复原厂蓝牙](../usb/README.md#恢复原厂蓝牙)操作。

`l2hc-install.exe` 使用 [SetupAPI](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdibuilddriverinfolist) 和 [DiInstallDevice](https://learn.microsoft.com/en-us/windows/win32/api/newdev/nf-newdev-diinstalldevice)。安装工具仅对当前选中的音频设备实例操作，不替换蓝牙适配器驱动，不按通用 A2DP 硬件标识批量更新。目标限定为当前存在、名称为 HUAWEI FreeClip 2、使用 Windows 原厂 `microsoft_bluetooth_a2dp_src.inf` 的 BthA2dp 实例。

## 一次性启动

本地开发包未签名。只在信任这次构建的测试机上使用。进入 Windows「设置 → 系统 → 恢复 → 高级启动 → 立即重新启动」，再选「疑难解答 → 高级选项 → 启动设置 → 重启」，按 **7 或 F7** 选择「禁用驱动程序强制签名」。请先保存工作，启用设备加密的电脑可能要求恢复密钥。

这会在[本次启动](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/test-signing)放宽全系统驱动加载检查。仅安装已核对的开发包，Windows 仍可要求管理员确认或阻止安装。下次正常启动会恢复签名检查，未签名驱动可能无法加载。要继续测试可再次选择[启动设置第 7 项](https://support.microsoft.com/zh-cn/windows/experience/startup-boot/windows-startup-settings)，要恢复日常使用可先执行 `revert`。工具不会自动重启、修改启动配置或导入证书。

## 只读检查

`targets` 返回可选音频实例的 12 位蓝牙地址，以竖线分隔。已有绑定时只列出该设备。交互式安装会向 `preflight` 和 `deploy` 传入同一个地址，各自重新枚举并验证目标，拒绝失效或仍有歧义的选择。不传地址时保留唯一设备检查。

[一体化安装器](../desktop/README.md)运行 `preflight` 检查目标和两套驱动包。`deploy` 只补装缺少的 L2hcAudio 和 L2hcBth，蓝牙切换异常时会尝试撤销本次创建的虚拟声卡。`revert` 还原已绑定的 L2hcBth 并移除 L2hcAudio。返回 3010 时需重启后再检查。

先[构建原生组件](../README.md)，再在仓库根目录执行。无参数等同于 `list`。实例 ID 可能包含蓝牙地址，公开日志时请遮盖。

```powershell
$tool = '.\build\native\install\l2hc-install.exe'
& $tool list
& $tool check
& $tool preflight
$earbuds = '将此处替换为 list 中 present BthA2dp 后面的完整实例 ID'
& $tool check-bth $earbuds
```

- `list` 只列出适用的系统设备和现有 L2HC 实例。`check-bth` 精确匹配单个蓝牙子设备，并验证系统 A2DP 驱动是可用的还原候选。
- `check` 将两个驱动包的 INF、SYS 和 CAT 与构建安装助手时记录的 SHA-256 逐个比对。重建任一驱动后应重新运行 `.\native\install\build.ps1`。文件一致只说明它们与构建时相符，不能证明发布者身份或保证 Windows 会加载驱动。

## 播放器的音频输出自动修复

安装程序在管理员授权时为托盘程序配置按需任务 WinClip-DriverSession-v1，将助手和所选耳机地址、已发布的 INF 文件名保存到管理员可写的 %ProgramFiles%\WinClipDriver。该任务没有触发器，固定执行助手的 driver-session，不接收播放器传入的命令、路径或设备。可用 validate-session 验证定义，用 check-session 检查本机配置。

恢复前会检查目标设备上由 L2hcBth.inf 写入的设备权限。仅在描述符与该驱动的设置完全一致时清除它，防止切换到 Windows 原厂驱动后遗留自定义权限。若存在其他设备策略，安装前检查会拒绝覆盖。恢复后，播放器会检查实际立体声输出，必要时用 [BluetoothSetServiceState](https://learn.microsoft.com/en-us/windows/win32/api/bluetoothapis/nf-bluetoothapis-bluetoothsetservicestate) 刷新这副耳机的 Audio Sink 服务。

启动托盘时，助手核对已选耳机和 Windows INF 的 SHA-256，绑定 L2hcBth 并启用虚拟耳机。正常退出时托盘先隐藏自己的虚拟耳机输出。托盘释放互斥锁或进程异常结束时，助手恢复原厂 A2DP 并尝试停用虚拟耳机。若其他程序仍占用音频设备，Windows 可能拒绝停用，错误写入 output-error.log。退出不移除包和任务。最近一次切换记录位于助手目录下的 session.log。卸载时撤销任务并删除助手。

Rust 安装包使用 `deploy-player [蓝牙地址]`。它沿用 `deploy` 的目标校验和回滚流程，并在驱动配置成功后通过 Windows 任务计划程序注册或更新 `L2HC-AudioRepair-v1`。覆盖安装时即使两套驱动都已存在，也会检查该任务。任务使用管理员的 S4U 非交互会话，桌面用户只有读取和执行权限。唯一操作为系统目录中的 `pnputil.exe /restart-device /deviceid "ROOT\L2hcAudio" /class MEDIA`。默认卸载使用 `revert`，即使设备已被移除也会尝试清理匹配的任务。同名但定义不匹配的任务不会被替换或删除。

勾选「彻底卸载」时，托盘程序通过 `--remove --purge` 调用安装助手的 `purge` 命令。助手先执行普通还原，再清理旧版驱动留下的非活动音频输入节点，并通过 SetupAPI 移除原始 INF 名称和 SHA-256 均匹配的驱动包。可用 `list-cached` 只读检查匹配结果。不会强制移除占用中的包，也不会删除蓝牙配对。服务若被 Windows 标为待删除，需要等系统释放句柄或重启。个人设置和日志仅在助手成功后由当前用户进程按文件名清理。

可选的音频修复任务注册失败且驱动已就绪时，`deploy-player` 返回 `0x20000001`，安装包保留正常播放功能。若虚拟耳机输出缺失，可重新运行安装程序配置按需任务。独立命令 `deploy` 只配置驱动。`validate-repair` 使用 Windows 的只验证模式检查任务定义，`check-repair` 核对现有任务。两者均不注册或执行任务。

## 安装

在本次测试启动的管理员 PowerShell 中运行 `& $tool deploy`。如需分步诊断，可改用下面的命令。先创建端点并验证其回环，再切换蓝牙音频子设备。再次运行 `list` 获取实际的根实例 ID。任一步失败时停止，退出码 3010 表示完成后需重启，工具不会自行重启。

```powershell
& $tool install-audio
& $tool list
.\build\venv\Scripts\python.exe -m native.audio.endpoint --verify
& $tool install-bth $earbuds
```

两个安装命令均在写入前检查对应驱动包。工具通过 SetupCopyOEMInf 预暂存驱动包，并只为指定设备建立单 INF 兼容驱动列表。安装前核对实例、服务、原 INF 与节名，若绑定蓝牙驱动或启动检查失败则尝试还原系统驱动。音频端点创建失败时尝试移除本次刚注册的实例。不会主动操作其他耳机，但蓝牙 INF 使用共有的 A2DP 兼容 ID，暂存后 Windows 未来可能在新设备枚举时将它列为匹配候选。

## 回滚

退出托盘和后台播放进程，在管理员 PowerShell 中运行 `& $tool revert`。如需分步恢复，可改用下面的命令。蓝牙还原只允许选中由 L2hcBth 驱动的 A2DP 实例。删除音频端点只允许选中硬件 ID 为 `ROOT\L2hcAudio` 且服务为 L2hcAudio 的根设备。使用列表中的实际设备实例 ID，不要填写硬件 ID。

```powershell
& $tool list
& $tool restore-bth $earbuds
$audio = '将此处替换为 list 中 L2hcAudio 后面的完整实例 ID'
& $tool remove-audio $audio
& $tool list
```

回滚不要求有项目驱动包，也不会批量移除 Driver Store 包。
