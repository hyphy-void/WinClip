# WinClip 第三方软件声明

根目录 [LICENSE](LICENSE) 保留 darakcheeff 的 MIT 声明。第三方代码、库和工具各自适用其许可证。软件许可不代表商标授权、专利许可保证或设备厂商认证。

## Windows x64 发布包

| 组件 | 来源与分发说明 |
| --- | --- |
| C 编码器、查找表与基础测试 | [L2HC-native-linux d702e2d](https://github.com/darakcheeff/L2HC-native-linux/tree/d702e2d44f1222b58598d144e8547721de54b83d)，MIT。Windows 移植和优化见[独立 C 编码器](docs/tools.md#独立-c-编码器)和[桌面版说明](native/rust/README.md)，编码器静态链接。 |
| 虚拟音频驱动 | [Microsoft Windows-driver-samples / SysVAD bc62075](https://github.com/microsoft/Windows-driver-samples/tree/bc620750290b6bd463a8168ade5e54255ab9cac7/audio/sysvad)，Copyright (c) 2015 Microsoft。SysVAD 及其衍生部分适用 [MS-PL](native/audio/SysVAD-LICENSE.txt)。构建时调整耳机拓扑、去除旁路分支，用空实现替代录音写入。安装目录附 SysVAD-LICENSE.txt。 |
| Qt Base 6.10.2 | 动态链接未修改的 Core、Gui、Widgets、qwindows、qico、qmodernwindowsstyle。按 LGPLv3 分发。允许替换兼容库、修改 Qt 以及为调试这些修改进行逆向工程。见 [Qt 说明](native/rust/qt-notices/Qt.txt)、[LGPL](native/rust/qt-notices/LGPL-3.0-only.txt) 和 [GPL](native/rust/qt-notices/GPL-3.0-only.txt)。安装目录 qt-notices 内含第三方文本和 CycloneDX 清单。对应的 [Qt Base 源码](https://download.qt.io/archive/qt/6.10/6.10.2/submodules/qtbase-everywhere-src-6.10.2.tar.xz) 也随 Release 提供。 |
| Rust crate | [Cargo.lock](native/rust/Cargo.lock) 锁定 anyhow、windows、windows-sys、cc 及传递依赖。对双许可选择 MIT，unicode-ident 同时适用 Unicode-3.0。安装目录 Rust-LICENSES.txt 由锁定的 crate 原文生成，含版本和构建依赖。 |
| 构建与平台 | NSIS [许可](https://nsis.sourceforge.io/License) 用于生成安装器。Visual Studio、Windows SDK / WDK、Rust 工具链、CMake 和 aqtinstall 用于构建。Windows 系统库和 [Visual C++ x64 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) 由系统或用户提供。 |

## 用户态桌面实验版

[用户态构建](native/usb/README.md) 使用 Rust 和 Qt，省略 SysVAD 及两个自研内核驱动。它包含 BlueCaster 助手（附 LICENSE-BlueCaster.txt）、由 PyInstaller 冻结的 Python 蓝牙桥、Bumble、libusb1、libusb、pywin32 及其传递依赖，使用 Windows 自带的 WinUSB。固件从本机驱动读取。该构建用于本地验证，公开分发前须另行核对冻结环境、第三方依赖许可、声明与对应源码。

安装目录中的 `usb-notices` 收录冻结包的 Python 许可文本、BlueCaster 独立助手的 Rust 依赖许可、原生文件 SHA-256 清单和 `Review.md`。清单按本次构建生成，未完成的人工核对和对应源码交付事项见该文件。

蓝牙共享版使用独立安装的 [usbip-win2 客户端](https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.8.1)。客户端和虚拟总线驱动不随 WinClip 打包。缺少时，安装器会从上游下载并验证原版安装程序，USBip 可以独立卸载。USB/IP 服务端按 [USB/IP 协议](https://docs.kernel.org/usb/usbip_protocol.html) 实现，仅在本机回环地址工作。

## 旧版及开发工具

[BlueCaster](https://github.com/SeiyaFunaokaJP/BlueCaster/tree/9033e086dead171a1fa32ca688ec87823e36be7c) 的 MediaTek 初始化参考及旧版辅助程序沿用 [MIT 声明](player/LICENSE-BlueCaster.txt)。固件从本机驱动读取。原版双驱动 Rust 安装包不含 BlueCaster 可执行文件、固件、Python 解释器或以下 Python 依赖。

[旧版播放器](player/requirements.txt) 使用 Bumble、NumPy、SoundCard、pywin32、pycaw。[Python 桌面版](native/desktop/requirements.txt) 另用 PyInstaller、PySide6-Essentials。版本由各自的 requirements 文件固定。重新分发 Python 版前应单独核查冻结后的全部依赖、插件及各自条款。
