<p align="center">
  <img src="native/desktop/winclip.svg" width="84" alt="WinClip">
</p>

<h1 align="center">WinClip</h1>

<p align="center">
  <strong>让 HUAWEI FreeClip 系列在 Windows 上也能用 L2HC 听歌。</strong><br>
  96 kHz / 24 bit · 最高 960 kbps · 无需刷耳机固件
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows_11-x64-0078D4?style=flat-square" alt="Windows 11 x64">
  <a href="https://github.com/hyphy-void/WinClip/actions/workflows/windows.yml"><img src="https://img.shields.io/github/actions/workflow/status/hyphy-void/WinClip/windows.yml?branch=main&amp;style=flat-square&amp;logo=githubactions&amp;logoColor=white&amp;label=build" alt="Windows 构建状态"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/hyphy-void/WinClip?style=flat-square&amp;color=7456cc" alt="MIT 许可证"></a>
</p>

<p align="center">
  <a href="https://github.com/hyphy-void/WinClip/archive/refs/heads/main.zip"><strong>⬇️ 下载源码</strong></a> ·
  <a href="#install">🚀 安装指南</a> ·
  <a href="CHANGELOG.md">📝 更新日志</a> ·
  <a href="https://github.com/hyphy-void/WinClip/issues">💬 反馈问题</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/winclip-dark.png">
    <img src="docs/winclip-light.png" width="560" alt="WinClip 主界面，显示 FreeClip 2 音量和最近两分钟的实时码率">
  </picture>
</p>

## 🎧 好音质，少折腾

在 Windows 蓝牙设置中连接 FreeClip，再把声音输出切换到名称带 **(L2HC)** 的耳机。想让其他应用继续用扬声器，可以只在音量合成器里切换音乐播放器的输出。

- **🔗 自动连接**　耳机出盒并连上 Windows 后，WinClip 自动启用 L2HC。关闭主窗口后，音乐继续播放。
- **🎛️ 音量同步**　耳机手势、Windows 播放设备和 WinClip 滑块同步调节媒体音量，默认开启听力保护。
- **🎙️ 通话优先**　可以直接使用耳机麦克风。通话期间音乐会降低码率，可能短暂断续或静音。
- **📈 实时码率**　主界面显示最近两分钟的码率变化。音频在本机处理，不上传到互联网。

## 兼容性

| 项目 | 支持情况 |
| --- | --- |
| 系统 | Windows 11 x64 |
| 蓝牙适配器 | 仅支持 MediaTek MT6639（`0489:E110`），使用原厂蓝牙驱动 |
| HUAWEI FreeClip 2 | 已在上述组合验证播放和通话 |
| HUAWEI FreeClip 一代 | 可识别型号，播放和通话仍待实机验证 |

<a id="install"></a>

## 🚀 第一次使用

> [!IMPORTANT]
> **当前版本仅提供源码。** [发布页](https://github.com/hyphy-void/WinClip/releases)中 v0.1.0 和 v0.1.1 的 `WinClip-Setup.exe` 是旧版安装包。按下方指南生成的安装包尚未签名，使用[临时测试编号](docs/usb-id-request/README.md)，仅供本机测试，请勿分发。

1. **配对耳机。** 请仅配对一副 FreeClip，并保留默认蓝牙名称。升级前先退出并卸载旧版 WinClip。
2. **构建并安装。** [下载源码](https://github.com/hyphy-void/WinClip/archive/refs/heads/main.zip)并解压，按[构建指南](native/usb/README.md#从源码构建)生成安装包，以管理员身份运行 `build\WinClip-x64-Setup.exe`。安装器会按需下载并验证 USBip。首次安装 USBip 后请手动重启。
3. **连接并播放。** 打开 WinClip，在 Windows 中连接耳机。看到「L2HC 已启用」后，在声音设置中选择 **HUAWEI FreeClip 2 (L2HC)**，先调低音量再播放。实际名称随耳机型号变化。

> 启用 WinClip 或恢复原厂蓝牙时，同一适配器上的其他设备会短暂断开。请提前备好有线键鼠或其他输入设备。

**想切回普通蓝牙？** 右键点击托盘图标，选择「退出服务」。WinClip 会移除虚拟输出并恢复原厂蓝牙驱动，保留 Windows 配对。遇到异常请查看[恢复步骤](native/usb/README.md#恢复原厂蓝牙)。

## 🎚️ 码率怎么选？

默认的 **96 kHz 自适应** 从 640 kbps 起播，连接稳定后升到 960 kbps，拥塞时自动降档。

| 使用场景 | 在「音质与设置」中选择 |
| --- | --- |
| 🎵 日常听歌，边听边走 | 96 kHz · 自适应 |
| 📶 连接稳定，想固定高码率 | 96 kHz · 固定 960 kbps |
| 📉 声音断断续续 | 96 kHz · 固定 640 或 320 kbps |
| 💿 使用 48 kHz 输出 | 48 kHz · 固定 320 kbps |

640 和 960 kbps 均高于 FreeClip 2 声明的最高码率。只改码率时会沿用当前连接，切换采样率时播放会短暂停顿。

---

📚 [安装、使用与恢复](native/usb/README.md) · [构建与发布](RELEASING.md) · [开发工具](docs/tools.md)

[代码签名政策](CODE_SIGNING.md) · [隐私政策](PRIVACY.md)

WinClip 是独立开源项目，与华为无隶属或授权关系。感谢 [L2HC-native-linux](https://github.com/darakcheeff/L2HC-native-linux) 提供 C 编码器。详见 [MIT 许可证](LICENSE) 和[第三方声明](THIRD_PARTY_NOTICES.md)。
