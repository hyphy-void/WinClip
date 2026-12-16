# WinClip 第三方软件声明

根目录 [LICENSE](LICENSE) 保留 darakcheeff 的 MIT 声明。第三方代码、库和工具各自适用其许可证。软件许可不代表商标授权、专利许可保证或设备厂商认证。

## Windows x64 发布包

| 组件 | 来源与分发说明 |
| --- | --- |
| C 编码器、查找表与基础测试 | [L2HC-native-linux d702e2d](https://github.com/darakcheeff/L2HC-native-linux/tree/d702e2d44f1222b58598d144e8547721de54b83d)，MIT。Windows 移植和优化见[独立 C 编码器](docs/tools.md#独立-c-编码器)和[桌面版说明](native/rust/README.md)，编码器静态链接。 |
| 虚拟音频驱动（仅旧双驱动版） | [Microsoft Windows-driver-samples / SysVAD bc62075](https://github.com/microsoft/Windows-driver-samples/tree/bc620750290b6bd463a8168ade5e54255ab9cac7/audio/sysvad)，Copyright (c) 2015 Microsoft。SysVAD 及其衍生部分适用 [MS-PL](native/audio/SysVAD-LICENSE.txt)。构建时调整耳机拓扑、去除旁路分支，用空实现替代录音写入。安装目录附 SysVAD-LICENSE.txt。 |
| Qt Base 6.10.2 | 动态链接未修改的 Core、Gui、Widgets、qwindows、qico、qmodernwindowsstyle。按 LGPLv3 分发。允许替换兼容库、修改 Qt 以及为调试这些修改进行逆向工程。见 [Qt 说明](native/rust/qt-notices/Qt.txt)、[LGPL](native/rust/qt-notices/LGPL-3.0-only.txt) 和 [GPL](native/rust/qt-notices/GPL-3.0-only.txt)。安装目录 qt-notices 内含第三方文本和 CycloneDX 清单。对应的 [Qt Base 源码](https://download.qt.io/archive/qt/6.10/6.10.2/submodules/qtbase-everywhere-src-6.10.2.tar.xz) 也随 Release 提供。 |
| Rust crate | [Cargo.lock](native/rust/Cargo.lock) 锁定 anyhow、windows、windows-sys、cc 及传递依赖。对双许可选择 MIT，unicode-ident 同时适用 Unicode-3.0。安装目录 Rust-LICENSES.txt 由锁定的 crate 原文生成，含版本和构建依赖。 |
| 构建与平台 | NSIS [许可](https://nsis.sourceforge.io/License) 用于生成安装器。Visual Studio、Windows SDK / WDK、Rust 工具链、CMake 和 aqtinstall 用于构建。Windows 系统库和 [Visual C++ x64 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) 由系统或用户提供。 |

## 用户态版本

[用户态构建](native/usb/README.md) 使用 Rust 和 Qt，省略 SysVAD 及两个自研内核驱动。它包含 BlueCaster 助手（附 LICENSE-BlueCaster.txt）、由 PyInstaller 冻结的 Python 蓝牙桥、Bumble、libusb1、libusb、pywin32 及其传递依赖，使用 Windows 自带的 WinUSB。固件从本机驱动读取。公开分发前须核对冻结环境、第三方依赖许可、声明与对应源码。用户态版本的发布附件包含 Qt Base、libusb 和 libusb1 对应源码。

安装目录中的 `usb-notices` 收录冻结包的 Python 许可文本、BlueCaster 独立助手的 Rust 依赖许可、原生文件 SHA-256、运行库来源和 `Review.md`。核对时以当次构建为准。所有上游 EXE、DLL 和 PYD 均排除在 WinClip 独立签名范围之外，详见 [Code signing policy](CODE_SIGNING.md)。

用户态版本使用独立安装的 [usbip-win2 客户端](https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.8.1)。客户端和虚拟总线驱动不随 WinClip 打包。缺少时，安装器会从上游下载并验证原版安装程序，USBip 可以独立卸载。USB/IP 服务端按 [USB/IP 协议](https://docs.kernel.org/usb/usbip_protocol.html) 实现，仅在本机回环地址工作。

### 用户态版本许可核对

2026-12-16 检查了 0.1.1 私测构建的 PyInstaller 清单、wheel 许可、BlueCaster 目标依赖图和原生库来源。下面的记录供复核，不能用来证明另一份候选包已满足全部分发条件。

| 范围 | 核对结果和交付方式 |
| --- | --- |
| BlueCaster 助手 | 只从 [9033e08](https://github.com/SeiyaFunaokaJP/BlueCaster/tree/9033e086dead171a1fa32ca688ec87823e36be7c) 的 `bluecaster-driver` 目标构建，选择 MIT，保留上游产品信息、许可和版权。目标图含构建依赖共 67 个 Rust 包，`unicode-ident` 另含 Unicode-3.0。不得改为分发含 BTstack 的完整发行包或 `bluecaster-core.exe`。 |
| Python 与桥接程序 | CPython 采用 PSF 许可及附带的第三方声明。PyInstaller 6.22.3 的未修改引导程序按 [Bootloader Exception](https://pyinstaller.org/en/stable/license.html) 随本项目程序组合交付。`Python.txt` 保留相应条款。 |
| Python 依赖 | [核对版本](https://github.com/hyphy-void/WinClip/blob/main/native/rust/usb-notices/reviewed.txt)包括 Bumble（Apache-2.0）、cffi（MIT-0）、platformdirs 和 pyee（MIT）、pySerial、pyserial-asyncio、PyUSB 和 websockets（BSD-3-Clause）、typing_extensions（PSF-2.0）。pywin32 按子组件保留各自许可。pySerial 3.5 的 wheel 缺失原文，使用仓库保留的上游许可。 |
| cryptography 51.0.1 | 主包采用 Apache-2.0 或 BSD-3-Clause。此次 Windows wheel 的两个 CycloneDX 清单记录了 OpenSSL 4.1.1 和 40 个 Rust 组件，其中 self_cell 可选 Apache-2.0，另有 LLVM 例外和 Unicode-3.0 条款。保留 wheel 的许可和 SBOM，发布前逐项核对嵌入组件的版权与 NOTICE。 |
| USB 库 | libusb1 3.4.0 和 libusb 1.0.29 采用 LGPL-2.1-or-later。核对冻结模块和 DLL 后附带源码压缩包。`Python.txt` 内有绑定许可，严格构建还从 libusb 源码提取 `libusb-AUTHORS.txt` 与 `libusb-COPYING.txt`。 |
| Qt | 沿用上方 Qt Base 的动态链接和 LGPLv3 交付方式。保留插件许可、SBOM、第三方声明和对应源码。 |

允许为调试对 LGPL 库的修改而进行逆向工程。可退出程序后替换兼容的 Qt DLL、插件或 `usb/_internal/usb1/libusb-1.0.dll`。如需替换冻结的 Python 绑定，可在匹配版本的源码树运行 `setup.cmd`，用 `build\venv\Scripts\python.exe -m pip install --no-deps --force-reinstall <修改后的本地绑定包>` 安装替换版本，再执行 `native\rust\build.ps1` 重建私测包。原版源码校验只适用于未改动的上游文件。

**本机运行库差异**　本次 Miniconda 环境另带 bzip2 1.0.8、Expat 2.8.2 和 libffi 3.4.8（MIT）、libmpdec 4.0.1（BSD-2-Clause）、zlib 1.3.2、OpenSSL 3.5.7（Apache-2.0）、XZ 5.8.2 的 liblzma 和 zstd 1.5.7。`Runtime.txt` 记录了发行包级别的许可，不能将 XZ 和 zstd 整包的许可直接套用到单个 DLL。另有微软 UCRT 和 VC 运行库。请勿直接分发本机私测包。发布前须按候选构建的实际来源核对这些文件的许可、附带声明、微软运行库再分发资格及签名计划对系统库的要求。

## 旧版及开发工具

[BlueCaster](https://github.com/SeiyaFunaokaJP/BlueCaster/tree/9033e086dead171a1fa32ca688ec87823e36be7c) 的 MediaTek 初始化参考及旧版辅助程序沿用 [MIT 声明](player/LICENSE-BlueCaster.txt)。固件从本机驱动读取。原版双驱动 Rust 安装包不含 BlueCaster 可执行文件、固件、Python 解释器或以下 Python 依赖。

[旧版播放器](player/requirements.txt) 使用 Bumble、NumPy、SoundCard、pywin32、pycaw。[Python 桌面版](native/desktop/requirements.txt) 另用 PyInstaller、PySide6-Essentials。版本由各自的 requirements 文件固定。重新分发 Python 版前应单独核查冻结后的全部依赖、插件及各自条款。
