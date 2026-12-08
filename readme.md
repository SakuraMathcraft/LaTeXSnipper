<div align="center">

# LaTeXSnipper ✨

**Turn screenshots, images, PDFs, and handwriting into editable formulas and text.**

[![GitHub Release](https://img.shields.io/github/v/release/SakuraMathcraft/LaTeXSnipper?style=flat-square\&label=Release)](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest)
[![GitHub Stars](https://img.shields.io/github/stars/SakuraMathcraft/LaTeXSnipper?style=flat-square\&label=Stars\&color=FFD700)](https://github.com/SakuraMathcraft/LaTeXSnipper/stargazers)
[![GitHub Downloads](https://img.shields.io/github/downloads/SakuraMathcraft/LaTeXSnipper/total?style=flat-square\&label=Downloads)](https://github.com/SakuraMathcraft/LaTeXSnipper/releases)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-orange?style=flat-square)
[![License](https://img.shields.io/badge/license-GPLv3-blue?style=flat-square)](LICENSE)

**[Download](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest)** · [User Manual (Chinese)](user_manual/user_manual.md) · [FAQ](docs/faq.md) · [Demos](#demos)

English · [简体中文](README.zh-CN.md)

<img width="960" alt="LaTeXSnipper: recognition history, formula editor, and live preview" src="docs/latexsnipper.png" />

</div>

> [!IMPORTANT]
> **3.5.0 LTS is the final stable release of LaTeXSnipper.**
>
> 💛 Thank you to everyone who used LaTeXSnipper, shared feedback, or contributed to the project. Future development will focus on [TeXBrains](https://github.com/texbrains).

---

## What You Can Do

| Feature                  | What it offers                                                                                                   |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| 📸 **Recognize**         | Capture a region, open an image, select PDF pages, or write by hand; recognize formulas, text, and mixed content |
| ⌨️ **Edit and preview**  | Edit LaTeX source with live preview from the bundled MathJax runtime                         |
| 🔄 **Export**            | Copy formulas or export documents in 20 formats, including LaTeX, MathML, Word, PDF, and Typst                   |
| 🧩 **Integrate**         | Work in Word/PowerPoint or connect scripts and other tools through the Automation API                            |
| 🧠 **Choose your model** | Run the bundled MathCraft OCR locally, or configure a local/online external model |
| 🎨 **Make it yours**     | English/Chinese interface, light/dark themes, configurable shortcuts, history, and favorites                     |

**MathCraft OCR:** [benchmark results](https://github.com/SakuraMathcraft/MathCraft-Models/tree/main/benchmarks) · [reproduce the benchmarks](benchmarks/mathcraft_ocr/README.md)

---

## Download and Get Started

1. **Install the desktop app.** Choose the package for your system from [Releases](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest).
2. **Select recognition.** Start the installed app and choose the built-in model and recognition type in Settings.
3. **Recognize and edit.** Use Capture Recognize, Image, PDF, or Handwriting, then review, copy, or export the result.

Windows/Linux installers provide CPU and NVIDIA GPU editions. macOS 14.0 or later on Apple Silicon uses CPU. Installers include Python, inference dependencies and models, so local recognition needs no first-run dependency or model downloads. GPU builds carry private CUDA/cuDNN libraries and require a supported NVIDIA GPU and driver. Linux requires glibc 2.35 or newer, and apt may need network access to install missing system GUI libraries. See [installer requirements](docs/faq.md#which-installer-should-i-use).

Each edition bundles the matching MathCraft v2 formula weights. CPU editions use INT8, and NVIDIA editions use CUDA FP16. Both include the shared text OCR models.

Routine app updates download only application code and resources, retaining Python, Qt, inference dependencies and models. If an update requires a new base, or installed resources are missing or damaged, run the matching complete installer. Settings, history and other user data are preserved. See the [update and installation guide (Chinese)](user_manual/user_manual.md#应用更新与完整安装).

> [!TIP]
> For permissions, resources, and troubleshooting, see the [FAQ](docs/faq.md), [user data locations](docs/user_data_storage.md), and [full user manual (Chinese)](user_manual/user_manual.md).

---

## Demos

### Screenshot Recognition

![Screenshot recognition demo](docs/demos/screenshot-recognition.gif)

### Image Recognition

![Image recognition demo](docs/demos/image-recognition.gif)

### PDF Recognition

![PDF recognition demo](docs/demos/pdf-recognition.gif)

---

## Microsoft Office Plugin

LaTeXSnipper Office adds local formula editing and rendering to desktop Microsoft Word and PowerPoint on Windows and macOS. Word also supports equation numbering and cross-references. Screenshot OCR uses the LaTeXSnipper desktop app through its Automation API.

Download the Office add-in for your platform from [GitHub Releases](https://github.com/SakuraMathcraft/LaTeXSnipper/releases/latest).

- **Windows**: Word supports OLE and OMML. PowerPoint supports OLE and PNG.
- **macOS (Apple Silicon)**: Word uses native OMML. PowerPoint supports PNG and SVG.

[Office user guide (Chinese)](user_manual/user_manual.md#加载项介绍与系统要求) · [Platform requirements and source](Office_plugin/README.md) · [Formula workflows](docs/office_plugin_formula_workflows.md)

---

## Automation API

Use MathCraft or your configured external model from scripts, batch jobs, editor integrations, or authorized remote devices.

* **Desktop shortcuts:** connect Snipaste, AutoHotkey, AutoKey, Hammerspoon, or ShareX to an image-recognition workflow.
* **Batch and editor workflows:** submit images with Python/curl and insert results into your tools.
* **Mobile access:** connect Shortcuts or Tasker to your running desktop app through a secure tunnel.

> [!CAUTION]
> The API is **disabled by default**. Local clients use the address and token in `automation-api.json`. Remote access requires explicit opt-in, a separate key, and HTTPS or an encrypted tunnel; **do not expose it over plain public HTTP**. Remote external-model access is separately controlled and may incur provider charges.

[API reference and connection setup](docs/automation_api.md) · [Ready-to-adapt client examples](examples/automation/)

---

## Export

Built-in exports cover **LaTeX, Markdown math, MathML, HTML, Word OMML, and SVG code**.

> [!NOTE]
> Optional document exports use **Pandoc** from the application's `PATH` on Windows, macOS and Linux. PDF export also requires an external LaTeX PDF engine. See [Pandoc setup](docs/faq.md#how-is-pandoc-provided).

See the [user manual](user_manual/user_manual.md) for the full format list and requirements.

---

## Supporters

Thanks to everyone who helps with development, testing, documentation, and community support.

| Supporter                                     | Contribution |
| --------------------------------------------- | ------------ |
| [strangelion](https://github.com/strangelion) | Contributor  |
| [Galileo927](https://github.com/Galileo927)   | Contributor  |
| [ljygo](https://github.com/ljygo)             | Sponsor      |
| [Yokie-D](https://github.com/Yokie-D)         | Sponsor      |

---

## Support the Project

LaTeXSnipper is a **free, open-source, ad-free personal project with no in-app purchases**. If it helps your work, consider starring the repository, sharing it, [reporting an issue](https://github.com/SakuraMathcraft/LaTeXSnipper/issues), or sponsoring maintenance.

|                                                                  Alipay                                                                 |                                                                  WeChat Pay                                                                 |                                                               Community chat (Chinese)                                                              |
| :-------------------------------------------------------------------------------------------------------------------------------------: | :-----------------------------------------------------------------------------------------------------------------------------------------: | :-------------------------------------------------------------------------------------------------------------------------------------------------: |
| <img width="300" alt="Alipay donation QR code" src="https://github.com/user-attachments/assets/1efa46b7-07cb-4a3e-821d-f23b7a36ab34" /> | <img width="300" alt="WeChat Pay donation QR code" src="https://github.com/user-attachments/assets/19065b1d-ac40-478e-8318-fabb75488c5c" /> | <img width="300" alt="LaTeXSnipper community chat QR code" src="https://github.com/user-attachments/assets/bd034db2-e828-47d8-a38a-7f1845b7ca8f" /> |

---

## License

[GNU General Public License v3](LICENSE).
