# WinClip 虚拟 USB 标识申请草稿

2026-12-16 核查时，[pid.codes 的 1209 索引](https://pid.codes/1209/)中未找到 WinClip 或 hyphy-void，仓库中也没有正式分配记录。此目录仅用于准备材料，尚未提交。下文的两个备选编号不会写入构建配置。

## 可选途径

- **USB-IF** 提供[自有 VID 的申请途径](https://www.usb.org/getting-vendor-id)。取得 VID 后由持有人管理两个 PID。涉及其他机构的 VID 时应核对其书面授权和 [USB-IF 的许可条件](https://usb.org/usb-if-policy-regarding-vendor-id-numbers-vids)。未找到纯虚拟 USB 设备可以任意使用 VID 的通用豁免。
- **pid.codes** 的[申请说明](https://pid.codes/howto/)允许只有软件的项目说明需求，还可能要求解释为什么需要多个 PID。是否接受本项目由维护者决定。[其 FAQ](https://pid.codes/faq/)说明此计划未获 USB-IF 背书。社区登记与 USB-IF 授权应分别核实。

## 提交前核对

1. 确认[公开仓库](https://github.com/hyphy-void/WinClip)已有这两台虚拟设备的源代码和 MIT 许可。当前工作分支中的实现需先在公开地址可见，必要时改用永久提交链接。
2. 查询[机构列表](https://pid.codes/org/)和[当前 PID 列表](https://pid.codes/1209/)，并检查待审申请。此处暂选 `4C36` 和 `4C37`，核查时列表中未见两者。未登记不代表已获分配，申请前应再次核实冲突。若更换编号，同步修改文件夹名和[申请说明](proposal.md)。
3. 在 pid.codes 网站仓库的工作副本内放置 [org/WinClip/index.md](org/WinClip/index.md)、[1209/4C36/index.md](1209/4C36/index.md) 和 [1209/4C37/index.md](1209/4C37/index.md)。以 proposal.md 作为 PR 说明。申请需项目负责人授权后单独提交。
4. 取得明确分配后保留依据，核对授权主体、适用范围及两款产品的对应关系。候选构建校验格式、保留范围与冲突，无法验证持有权。

## 本地与候选构建

私测使用 `native/rust/build.ps1 -SharedUsb`。默认 [1209:0001](https://pid.codes/1209/0001/) 和 [1209:0002](https://pid.codes/1209/0002/) 均非唯一，禁止用该实验包对外分发。

仅在授权得到确认后，将两项已分配的 `VID:PID` 分别传入候选构建。VID、PID 各四位十六进制数。

```powershell
& native/rust/build.ps1 -SharedUsb -ForDistribution `
    -BluetoothUsbId $assignedBluetoothId -AudioUsbId $assignedAudioId
```

构建从同一份配置生成蓝牙及音频设备描述符和 Rust 音频匹配规则。候选程序位于 `build/shared-usb-candidate/<本次构建目录>/`，安装包名为 `WinClip-Shared-Candidate-Setup.exe`。不要单独替换 `usb/_internal/usb-ids.json`。若配置变化，应同时重建程序与桥接组件，并再次检查设备绑定、音频路由和卸载恢复。

候选构建不会自动上传。发布前还需核对安装目录中 `usb-notices/Review.md` 提出的许可和源码交付事项，检查 Qt、Python 运行时及原生库，确认蓝牙助手来自固定的 BlueCaster 源码版本。原有标签发布流程针对双驱动版本，不能据此判断共享版已通过发布验收。
