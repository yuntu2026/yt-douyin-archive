# 第三方组件与许可

本项目的 MIT 许可只约束云途拥有权利的部分，不限制以下独立组件原有的许可、替换、调试和再分发权利。安装版在 `_internal/notices` 提供可收集的依赖许可原文及清单。未包含语音模型、个人凭据或用户采集内容。

| 组件 | 作用 / 来源 |
| --- | --- |
| Python 3.12 | [PSF 许可](https://docs.python.org/3/license.html)，嵌入式解释器 |
| Qt 6.9.3 / PySide6 Essentials / Shiboken 6.9.3 | LGPLv3 动态库；可在安装目录替换为接口兼容版本。源码：[Qt](https://download.qt.io/archive/qt/6.9/6.9.3/single/)、[Qt for Python](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.9.3-src/)。自安装版分发起至少三年，接收者可向发行人索取所分发 LGPL 组件的对应源代码，费用不超过提供副本的实际成本。发行人再次分发时须履行相应义务。|
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Unlicense；抖音公开提取器兼容代码改编自 [viking1304 的提案](https://github.com/yt-dlp/yt-dlp/pull/17826)，原贡献沿用 Unlicense。 |
| [Douyin_TikTok_Download_API](https://github.com/evil0ctal/Douyin_TikTok_Download_API) | MIT；作者主页列表使用的 `x-secsdk-web-signature` 纯 Python 签名算法参考了该项目 `src/dtk/signing/native/websign.py` 的公开研究，已独立改写并加入本项目的错误处理。 |
| [Node.js](https://nodejs.org/) / [Feishu OpenAPI MCP](https://github.com/larksuite/lark-openapi-mcp) | 以独立进程运行，含各自依赖，参考随附版权说明。 |
| [MCP Python](https://github.com/modelcontextprotocol/python-sdk) | MIT；与提供方通过 stdio 通信。 |
| [FFmpeg](https://ffmpeg.org/) | 安装包不包含 FFmpeg。除非用户显式指定可执行文件路径，否则按需获取 [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/0.8.2/) Windows wheel 中的独立 Gyan 构建，校验后使用。见[构建与源码](https://www.gyan.dev/ffmpeg/builds/)。 |
| [FunASR](https://github.com/modelscope/FunASR)、PyTorch、ModelScope 及模型 | 首次配置单独安装或引用个人已有环境；模型授权与代码许可不同，请在模型页面分别确认。 |
| PyInstaller / Inno Setup | 构建工具。PyInstaller 引导程序适用其许可例外，安装程序适用 Inno Setup 许可。 |

如需替换桌面依赖，可使用公开源码、依赖清单及构建脚本重新构建。视频、抖音与飞书商标和服务属于相应权利人；本项目并非上述平台官方产品。
