<div align="center">

# LaTeXSnipper ✨

**将截图、图片、PDF 和手写内容转换为可编辑的公式与文本。**

[![GitHub Release](https://img.shields.io/github/v/release/SakuraMathcraft/LaTeXSnipper?style=flat-square\&label=Release)](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest)
[![GitHub Stars](https://img.shields.io/github/stars/SakuraMathcraft/LaTeXSnipper?style=flat-square\&label=Stars\&color=FFD700)](https://github.com/SakuraMathcraft/LaTeXSnipper/stargazers)
[![GitHub Downloads](https://img.shields.io/github/downloads/SakuraMathcraft/LaTeXSnipper/total?style=flat-square\&label=Downloads)](https://github.com/SakuraMathcraft/LaTeXSnipper/releases)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-orange?style=flat-square)
[![License](https://img.shields.io/badge/license-GPLv3-blue?style=flat-square)](LICENSE)

**[下载桌面端](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest)** · [用户手册](user_manual/user_manual.md) · [常见问题](docs/faq.md) · [功能演示](#功能演示)

[English](readme.md) · 简体中文

<img width="960" alt="LaTeXSnipper：识别历史、公式编辑器与实时预览" src="docs/latexsnipper.png" />

</div>

> [!IMPORTANT]
> **3.5.0 LTS 是 LaTeXSnipper 的最后一个稳定版本。**
>
> 💛 感谢每一位使用 LaTeXSnipper、分享反馈和参与贡献的朋友。接下来的开发将聚焦于 [TeXBrains](https://github.com/texbrains)。

---

## 核心功能

| 功能           | 你可以做什么                                             |
| ------------ | -------------------------------------------------- |
| 📸 **识别**    | 框选截图、打开图片、选择 PDF 页面或手写，识别公式、文本和图文混排内容              |
| ⌨️ **编辑与预览** | 编辑 LaTeX 源码，使用内置 MathJax 实时预览公式              |
| 🔄 **导出**    | 复制公式或导出文档，支持 LaTeX、MathML、Word、PDF、Typst 等 20 种格式  |
| 🧩 **集成**    | 在 Word/PowerPoint 中使用，或通过 Automation API 连接脚本与其他工具 |
| 🧠 **模型选择**  | 使用随包 MathCraft OCR 在本地识别，也可配置本地或线上外部模型          |
| 🎨 **个性化**   | 中英文界面、亮暗主题、自定义快捷键、历史记录与收藏夹                         |

**MathCraft OCR：** [基准测试结果](https://github.com/SakuraMathcraft/MathCraft-Models/tree/main/benchmarks) · [复现套件](benchmarks/mathcraft_ocr/README.md)

---

## 下载与开始使用

1. **安装桌面端。** 从 [Releases](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest) 下载对应系统的安装包。
2. **选择识别模型。** 安装后直接运行，在设置中选择内置模型和识别类型。
3. **开始识别与编辑。** 使用截图识别、图片、PDF 或手写入口，然后查看、复制或导出结果。

Windows/Linux 安装包提供 CPU 与 NVIDIA GPU 发行，macOS 14.0 及以上的 Apple Silicon 设备使用 CPU。安装包自带 Python、推理依赖和模型，本地识别首次运行无需下载依赖或模型。GPU 发行自带私有 CUDA/cuDNN 库，要求支持的 NVIDIA 显卡与驱动。Linux 要求 glibc 2.35 及以上，缺少系统图形库时 apt 可能需要联网补齐。详见[安装要求](docs/faq.md#which-installer-should-i-use)。

各发行版内置对应的 MathCraft v2 公式权重。CPU 版使用 INT8，NVIDIA 版使用 CUDA FP16，两版均包含共用的文字识别模型。

日常应用更新只下载业务包，保留 Python、Qt、推理依赖和模型。若提示底座需要升级，或安装资源缺失、损坏，请运行对应的完整安装包。配置、历史和其他用户数据会保留。详见[应用更新与完整安装](user_manual/user_manual.md#应用更新与完整安装)。

> [!TIP]
> 权限、安装资源和故障排查见[常见问题](docs/faq.md)、[用户数据位置](docs/user_data_storage.md)和[完整用户手册](user_manual/user_manual.md)。

---

## 功能演示

### 截图识别

![截图识别演示](docs/demos/screenshot-recognition.gif)

### 图片识别

![图片识别演示](docs/demos/image-recognition.gif)

### PDF 识别

![PDF 识别演示](docs/demos/pdf-recognition.gif)

---

## Microsoft Office 插件

LaTeXSnipper Office 插件支持 Windows 和 macOS 的桌面版 Microsoft Word 与 PowerPoint，可在本地编辑和渲染公式。Word 还支持公式编号和交叉引用。截图识别通过 LaTeXSnipper 桌面端的自动化接口接收结果。

在 [GitHub Releases](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest) 单独下载对应平台的 Office 插件安装包。

- **Windows**：Word 支持 OLE 和 OMML，PowerPoint 支持 OLE 和 PNG。
- **macOS（Apple Silicon）**：Word 使用原生 OMML，PowerPoint 支持 PNG 和 SVG。

[Office 加载项指南](user_manual/user_manual.md#加载项介绍与系统要求) · [平台要求与源码](Office_plugin/README.md) · [公式工作流](docs/office_plugin_formula_workflows.md)

---

## Automation API

通过脚本、批量程序、编辑器集成或经授权的远程设备，调用 MathCraft 或已配置的外部模型。

* **桌面快捷操作：** 将 Snipaste、AutoHotkey、AutoKey、Hammerspoon 或 ShareX 接入图片识别流程。
* **批量与编辑器工作流：** 使用 Python/curl 提交图片，将结果插入自己的工具。
* **手机远程调用：** 使用快捷指令或 Tasker，通过安全隧道连接正在运行的桌面端。

> [!CAUTION]
> 接口**默认关闭**。本机客户端从 `automation-api.json` 读取地址和 token；远程访问需显式开启、使用独立密钥，并通过 HTTPS 或加密隧道连接，**不要以明文 HTTP 暴露到公网**。远程外部模型调用单独授权，可能产生服务商费用。

[API 文档与连接配置](docs/automation_api.md) · [客户端示例](examples/automation/)

---

## 导出

内置导出覆盖 **LaTeX、Markdown 公式、MathML、HTML、Word OMML 和 SVG 代码**。

> [!NOTE]
> Windows、macOS 和 Linux 均从应用进程的 `PATH` 查找 **Pandoc**，用于导出 Word、PowerPoint、EPUB、PDF、Typst 等文档。PDF 导出还需要外部 LaTeX PDF 引擎。详见 [Pandoc 配置](user_manual/user_manual.md#预览与导出)。

完整格式列表与要求见 [用户手册](user_manual/user_manual.md)。

---

## 支持者名单

感谢所有参与开发、测试、文档和社区支持的朋友。

| 支持者                                           | 贡献  |
| --------------------------------------------- | --- |
| [strangelion](https://github.com/strangelion) | 贡献者 |
| [Galileo927](https://github.com/Galileo927)   | 贡献者 |
| [ljygo](https://github.com/ljygo)             | 赞助者 |
| [Yokie-D](https://github.com/Yokie-D)         | 赞助者 |

---

## 支持本项目

LaTeXSnipper 是**免费开源、无广告、无内购的个人项目**。如果它对你有帮助，欢迎点亮 Star、分享给有需要的人、[反馈问题](https://github.com/SakuraMathcraft/LaTeXSnipper/issues)，或赞助项目维护。

|                                                           支付宝                                                          |                                                           微信                                                          |                                                                中文交流群                                                                |
| :--------------------------------------------------------------------------------------------------------------------: | :-------------------------------------------------------------------------------------------------------------------: | :---------------------------------------------------------------------------------------------------------------------------------: |
| <img width="300" alt="支付宝收款码" src="https://github.com/user-attachments/assets/1efa46b7-07cb-4a3e-821d-f23b7a36ab34" /> | <img width="300" alt="微信收款码" src="https://github.com/user-attachments/assets/19065b1d-ac40-478e-8318-fabb75488c5c" /> | <img width="300" alt="LaTeXSnipper community chat QR code" src="https://github.com/user-attachments/assets/bd034db2-e828-47d8-a38a-7f1845b7ca8f" /> |

---

## 许可证

[GNU General Public License v3](LICENSE)。
