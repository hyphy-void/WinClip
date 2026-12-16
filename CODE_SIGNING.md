# Code signing policy

**当前状态**　WinClip 自行构建的程序和安装包尚未签名。项目计划申请 [SignPath Foundation](https://signpath.org/) 的开源计划，尚未获得签名授权。以下是蓝牙共享版拟采用的流程。原版的内核驱动不在申请范围内。

## 谁负责发布

| 职责 | 负责人 | 发布前的检查 |
| --- | --- | --- |
| 提交与审查 | [@hyphy-void](https://github.com/hyphy-void) | 审查外部贡献，包括工作流、依赖、构建脚本和设备操作 |
| 签名审批 | [@hyphy-void](https://github.com/hyphy-void) | 核对提交、构建来源、文件清单、测试结果和分发许可，逐次人工批准 |

所有参与者须在 GitHub 和签名服务启用多因素认证。若人员或权限发生变化，先更新本页。数据处理、联网行为和清理方法见[隐私政策](PRIVACY.md)。

## 签名边界

只考虑由本仓库源码在 GitHub 托管的 Windows 运行器上构建的共享版。拉取请求、滚动测试和本机私测包只做检查。测试 PID 的产物不得上传或送签。

1. 核对分配给两个虚拟设备的编号，按[发布说明](https://github.com/hyphy-void/WinClip/blob/main/RELEASING.md)生成候选版。核对同一次构建的产品名、文件版本和产品版本。
2. 只允许逐项选择 `WinClip.exe`、`usb/bridge.exe`、`usb/l2hc-probe.exe`、`usb/winclip-usb.exe` 和安装过程中使用的 `winclip-prerequisite.exe`。核对冻结的 Python 依赖与第三方声明。
3. 接入签名服务后，先签内部程序，在 NSIS 嵌入前单独签 `Uninstall.exe`，最后签 `WinClip-Shared-Candidate-Setup.exe`。逐个验证发布者、签名和时间戳，再对最终文件生成 SHA-256 清单。外层签名不覆盖内部 EXE 的独立签名。

禁止使用 WinClip 的签名权限为 BlueCaster 助手、Qt、Python 运行库和扩展、libusb、微软运行库、USBip 或其他上游二进制文件补签。保留上游署名与已有签名。任何新增程序都须重新审查，不能递归提交整个目录。详见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 如何验证

在文件属性的「数字签名」页查看发布者，也可在 PowerShell 中对实际下载的文件执行 `Get-AuthenticodeSignature -LiteralPath .\WinClip-Shared-Candidate-Setup.exe`。当前未签名文件会显示 `NotSigned`。若将来采用基金会证书，发布者应为 SignPath Foundation。以当次发布页注明的签名状态为准。SHA-256 可供核对文件内容，无法单独证明发布者身份。

若发现文件来源或签名异常，请停止安装，按[安全说明](https://github.com/hyphy-void/WinClip/blob/main/SECURITY.md)私下报告。维护者应暂停发布、核对构建记录，并在必要时通知签名服务处理撤销。
