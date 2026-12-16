# WinClip 虚拟 USB 标识申请

2026-12-16 已提交 [pid.codes 申请 #1466](https://github.com/pidcodes/pidcodes.github.com/pull/1466)。请求为虚拟蓝牙控制器分配 `1209:4C36`，为独立音频输出分配 `1209:4C37`。目前等待维护者审核，申请本身不代表取得编号。两项申请值均未写入构建配置。

## 可选途径

- **USB-IF** 提供[自有 VID 的申请途径](https://www.usb.org/getting-vendor-id)。取得 VID 后由持有人管理两个 PID。涉及其他机构的 VID 时应核对其书面授权和 [USB-IF 的许可条件](https://usb.org/usb-if-policy-regarding-vendor-id-numbers-vids)。未找到纯虚拟 USB 设备可以任意使用 VID 的通用豁免。
- **pid.codes** 的[申请说明](https://pid.codes/howto/)允许只有软件的项目说明需求，还可能要求解释为什么需要多个 PID。是否接受本项目由维护者决定。[其 FAQ](https://pid.codes/faq/)说明此计划未获 USB-IF 背书。社区登记与 USB-IF 授权应分别核实。

## 申请记录

1. [设备源码](https://github.com/hyphy-void/WinClip/tree/928f4b5201cce4dacc561b15218eac08a1f2e937eb2485e61851849b0f1e4a44/player)和同一提交的 MIT 许可已公开。提交前核对了上游目录和待审申请，在本地运行了上游的 Python 校验器。
2. 对外提交仅包含 [org/WinClip/index.md](org/WinClip/index.md)、[1209/4C36/index.md](1209/4C36/index.md) 和 [1209/4C37/index.md](1209/4C37/index.md)。两项编号分别用于不同设备的原因见[申请说明](proposal.md)。
3. 等待维护者确认后，核对[当前 PID 列表](https://pid.codes/1209/)、授权主体、适用范围及两款产品的对应关系。候选构建校验格式、保留范围与冲突，无法验证持有权。

## 本地与候选构建

私测使用 `native/rust/build.ps1`。默认 [1209:0001](https://pid.codes/1209/0001/) 和 [1209:0002](https://pid.codes/1209/0002/) 均非唯一，禁止用该实验包对外分发。

仅在授权得到确认后，将两项已分配的 `VID:PID` 分别传入候选构建。VID、PID 各四位十六进制数。

```powershell
& native/rust/build.ps1 -ForDistribution `
    -BluetoothUsbId $assignedBluetoothId -AudioUsbId $assignedAudioId
```

构建从同一份配置生成蓝牙及音频设备描述符和 Rust 音频匹配规则。候选程序位于 `build/shared-usb-candidate/<本次构建目录>/`，安装包名为 `WinClip-UserMode-Candidate-Setup.exe`。不要单独替换 `usb/_internal/usb-ids.json`。若配置变化，应同时重建程序与桥接组件，并再次检查设备绑定、音频路由和卸载恢复。

候选构建同时准备 `build/usb-sources/<本次构建目录>/`。其中包括 Qt Base、libusb、libusb1 的上游源码归档和 SHA-256 清单。构建检查归档摘要、实际打包的 libusb DLL 以及 PyInstaller 收集的 usb1 模块。离线构建需预先在 `build/` 缓存三个归档。安装器不包含这些归档，发布时需和安装包一起提供。

本地候选构建不会上传。发布前还需核对安装目录中 `usb-notices/Review.md` 提出的许可和源码交付事项，检查 Qt、Python 运行时及原生库，确认蓝牙助手来自固定的 BlueCaster 源码版本。

完成编号授权核对和候选包验收后，按[用户态版本的标签发布](../../RELEASING.md#用户态版本的标签发布)配置 GitHub Actions 仓库变量。版本标签触发独立构建，自动发布用户态安装包和对应源码。缺少有效编号时发布会失败。
