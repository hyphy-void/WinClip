# WinClip 虚拟 USB 标识申请

WinClip 于 2026-12-16 提交了 [pid.codes 申请 #1466](https://github.com/pidcodes/pidcodes.github.com/pull/1466)，目前仍在审核。两个申请编号均未写入构建配置。

| 申请编号 | 虚拟 USB 设备 |
| --- | --- |
| `1209:4C36` | [蓝牙 HCI 控制器](../../player/usb_bluetooth.py) |
| `1209:4C37` | [USB Audio Class 2.0 独立音频输出](../../player/usb_audio.py) |

两台设备可独立连接和移除。耳机断开时，WinClip 移除音频输出，保留蓝牙控制器。组织介绍和两个 PID 条目见 [PR 文件变更](https://github.com/pidcodes/pidcodes.github.com/pull/1466/files)。

## 可选途径

- **USB-IF** 提供[自有 VID 的申请途径](https://www.usb.org/getting-vendor-id)。取得 VID 后由持有人管理两个 PID。涉及其他机构的 VID 时应核对其书面授权和 [USB-IF 的许可条件](https://usb.org/usb-if-policy-regarding-vendor-id-numbers-vids)。未找到纯虚拟 USB 设备可以任意使用 VID 的通用豁免。
- **pid.codes** 的[申请说明](https://pid.codes/howto/)允许只有软件的项目说明需求，还可能要求解释为什么需要多个 PID。是否接受本项目由维护者决定。[其 FAQ](https://pid.codes/faq/)说明此计划未获 USB-IF 背书。社区登记与 USB-IF 授权应分别核实。

## 本地与候选构建

私测使用 `native/rust/build.ps1`。默认 [1209:0001](https://pid.codes/1209/0001/) 和 [1209:0002](https://pid.codes/1209/0002/) 均非唯一，禁止用该实验包对外分发。

维护者确认后，核对[当前 PID 列表](https://pid.codes/1209/)、授权主体、适用范围和设备对应关系。候选构建只检查编号格式、保留范围和冲突，无法验证持有权。

确认授权后，将两项已分配的 `VID:PID` 分别传入候选构建。VID、PID 各四位十六进制数。

```powershell
& native/rust/build.ps1 -ForDistribution `
    -BluetoothUsbId $assignedBluetoothId -AudioUsbId $assignedAudioId
```

构建从同一份配置生成蓝牙及音频设备描述符和 Rust 音频匹配规则。候选程序位于 `build/shared-usb-candidate/<本次构建目录>/`，安装包名为 `WinClip-UserMode-Candidate-Setup.exe`。不要单独替换 `usb/_internal/usb-ids.json`。若配置变化，应同时重建程序与桥接组件，并再次检查设备绑定、音频路由和卸载恢复。

候选构建同时准备 `build/usb-sources/<本次构建目录>/`。其中包括 Qt Base、libusb、libusb1 的上游源码归档和 SHA-256 清单。构建检查归档摘要、实际打包的 libusb DLL 以及 PyInstaller 收集的 usb1 模块。离线构建需预先在 `build/` 缓存三个归档。安装器不包含这些归档，发布时需和安装包一起提供。

本地候选构建不会上传。发布前还需核对安装目录中 `usb-notices/Review.md` 提出的许可和源码交付事项，检查 Qt、Python 运行时及原生库，确认蓝牙助手来自固定的 BlueCaster 源码版本。

完成编号授权核对和候选包验收后，按[用户态版本的标签发布](../../RELEASING.md#用户态版本的标签发布)配置 GitHub Actions 仓库变量。版本标签触发独立构建，自动发布用户态安装包和对应源码。缺少有效编号时发布会失败。
