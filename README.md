<p align="center">
  <img src="native/desktop/winclip.svg" width="84" alt="WinClip">
</p>

<h1 align="center">WinClip</h1>

<p align="center">
  <strong>让 HUAWEI FreeClip 2 在 Windows 上也能用 L2HC 听歌。</strong><br>
  96 kHz / 24 bit · 最高 960 kbps · 无需刷耳机固件
</p>

<p align="center">
  <a href="https://github.com/hyphy-void/WinClip/releases/latest"><img src="https://img.shields.io/github/v/release/hyphy-void/WinClip?style=flat-square&amp;logo=github&amp;color=2563eb" alt="最新版本"></a>
  <img src="https://img.shields.io/badge/Windows_11-x64-0078D4?style=flat-square" alt="Windows 11 x64">
  <a href="https://github.com/hyphy-void/WinClip/actions/workflows/windows.yml"><img src="https://img.shields.io/github/actions/workflow/status/hyphy-void/WinClip/windows.yml?branch=main&amp;style=flat-square&amp;logo=githubactions&amp;logoColor=white&amp;label=build" alt="Windows 构建状态"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/hyphy-void/WinClip?style=flat-square&amp;color=7456cc" alt="MIT 许可证"></a>
</p>

<p align="center">
  <a href="https://github.com/hyphy-void/WinClip/releases/latest"><strong>⬇️ 下载桌面版</strong></a> ·
  <a href="#install">🚀 安装指南</a> ·
  <a href="CHANGELOG.md">📝 更新日志</a> ·
  <a href="https://github.com/hyphy-void/WinClip/issues">💬 反馈问题</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/winclip-dark.png">
    <img src="docs/winclip-light.png" width="560" alt="WinClip 主界面示例，显示 FreeClip 2 电量、音量和 640 与 960 kbps 之间的码率切换">
  </picture>
</p>

> [!NOTE]
> **[蓝牙共享版 · 滚动测试](https://github.com/hyphy-void/WinClip/releases/tag/shared-rolling)** 已合入主分支。仅验证 MediaTek MT6639（0489:E110）和 FreeClip 2，自动跟随 Windows 蓝牙连接，支持耳机麦克风和三方音量同步。USB PID 申请期间提供[源码和本机私测步骤](native/usb/README.md)。下方正式版下载和安装步骤仍对应双驱动版。

## 🎧 好音质，少折腾

连上 FreeClip 2，照常听歌、追剧、打游戏。WinClip 默认会根据蓝牙连接状况自动调节音质，不用来回改设置。

- **🔗 自动切换**　耳机连上 Windows，WinClip 就会自动启用 L2HC。
- **📈 实时码率**　最近两分钟的升降档都画在曲线上，什么时候跑到 960 kbps 一目了然。
- **🎛️ 快捷控制**　点一下托盘图标，就能连接耳机、看电量、调音量。关掉主窗口，音乐继续。
- **🔒 本地处理**　WinClip 不上传音频，也不采集麦克风声音。

<a id="install"></a>

## 🚀 第一次使用

> [!WARNING]
> **安装器和两个内核驱动均未签名，建议仅在可恢复的测试机上使用。** 普通重启后 Windows 可能阻止驱动加载。安装前请阅读[安全与恢复说明](SECURITY.md)。

1. **配对耳机**　在 Windows 11 x64 的蓝牙设置中配对 FreeClip 2，并安装 [Visual C++ x64 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)。
2. **下载安装包**　从 [GitHub Releases](https://github.com/hyphy-void/WinClip/releases/latest) 下载 `WinClip-Setup.exe` 和 `SHA256SUMS.txt`，核对安装包的 SHA-256。
3. **安装驱动**　按[一次性启动指南](native/install/README.md#一次性启动)重启电脑，运行安装包，选中耳机并确认管理员授权。
4. **放首歌试试**　打开 WinClip，连接耳机。看到「L2HC 已启用」后，先调低音量，再播放音乐。

**想切回普通蓝牙？** 右键点击托盘图标，选择「退出服务」。WinClip 会尝试恢复这副耳机的 [Windows 原厂驱动](SECURITY.md#恢复原厂驱动)，保留蓝牙配对。

## 🎚️ 码率怎么选？

默认的 **96 kHz 自适应** 从 640 kbps 起播，连接稳定后升到 960 kbps，拥塞时自动降档。

| 使用场景 | 在「音质与设置」中选择 |
| --- | --- |
| 🎵 日常听歌，边听边走 | 96 kHz · 自适应 |
| 📶 连接稳定，想固定高码率 | 96 kHz · 固定 960 kbps |
| 📉 声音断断续续 | 96 kHz · 固定 640 或 320 kbps |
| 💿 使用 48 kHz 输出 | 48 kHz · 固定 320 kbps |

640 和 960 kbps 均高于 FreeClip 2 声明的最高码率。播放中点击「应用音质」，耳机会短暂重连。

---

📚 [桌面版使用说明](native/rust/README.md) · [驱动与回滚](native/install/README.md) · [构建与发布](RELEASING.md) · [WinUSB 旧版与开发工具](docs/tools.md)

[Code signing policy（代码签名政策）](CODE_SIGNING.md) · [隐私政策](PRIVACY.md)

WinClip 是独立开源项目，与华为无隶属或授权关系。感谢 [L2HC-native-linux](https://github.com/darakcheeff/L2HC-native-linux) 提供 C 编码器。详见 [MIT 许可证](LICENSE) 和[第三方声明](THIRD_PARTY_NOTICES.md)。
