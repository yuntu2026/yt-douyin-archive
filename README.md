# 云途抖音入库工具

![抖音入库工具 · 把视频口播整理进飞书表格](readme-cover.q90.webp)

把获准处理的抖音视频转成逐字稿，再把链接和文本批量写进飞书表格。

| 想做什么 | 从这里开始 |
| --- | --- |
| 安装 Windows 版 | [下载 1.0.0 安装包](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.0.0/YuntuDouyin-1.0.0-Windows-x64-Setup.exe) · [首次配置](docs/首次配置.md) |
| 试一条链接 | [快速开始](#quick-start) · [问题反馈](https://github.com/yuntu2026/yt-douyin-archive/issues/new/choose) |

<p align="center"><strong>Windows 10 / 11 x64</strong>　·　中文语音识别　·　无需独立显卡　·　MIT 源码</p>
[开发实战与提示词](docs/开发实战.md) · [使用许可](LICENSE.txt)

当前源码按 MIT 协议开放。历史发行包按随包许可使用。安装包约 89 MiB，未签名。[核对 SHA256](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.0.0/SHA256SUMS.txt) · [安全说明](SECURITY.md)

## 第一次用，先存一条视频

1. **装好看板。** 下载上面的安装版，核对文件后双击安装。打开「云途抖音入库工具」。
2. **接好飞书和转写。** 在「首次配置」里填入自己的飞书应用与多维表格，按提示准备 Python 3.12 和语音模型，建议预留 8 GB。[跟着配置图操作](docs/首次配置.md)
3. **验证结果。** 粘贴一条自己有权处理的分享链接，点「写入飞书」。看到「已写入」后，去表格的「视频原文」里搜一句刚听到的话。

**收藏了一条视频，过几周只记得里面的一句话，怎么找回来？**

把抖音分享文案粘进看板，点一次「写入飞书」。工具会下载音频，在你的电脑上把口播转成文字，再把每条作品整理成飞书多维表格里的一行。下次只要在「视频原文」列搜索那句话，就能找到作品，点原链接回看。

![云途入库看板：批量粘贴、处理进度、历史和失败重试](docs/展示/dashboard-readme.q90.webp)

<p align="center"><sub>Windows 桌面程序实机截图 · 内容为演示数据，不包含用户历史。</sub></p>

<details>
<summary><strong>查看视频详情与首次配置界面</strong></summary>

| 查看口播和互动数据 | 连接自己的飞书与本机模型 |
| :---: | :---: |
| ![视频详情](docs/展示/detail-readme.q90.webp) | ![首次配置](docs/展示/setup-readme.q90.webp) |

</details>

> **下载的是什么？** 默认保存 WAV 音频、逐字稿和作品资料，**不保留完整 MP4 视频**。「作品描述」来自作者发布时的配文，「视频原文」来自音轨识别，两者分开保存。没有识别到语音时，原文留空，不拿标题充数。

## 一条链接能得到什么？

下面是一条**虚构示例**，展示同一条视频在飞书里各列的内容。

| 字段 | 示例 |
| :--- | :--- |
| 标题、作者 | 如何给访谈做索引 · 小林的剪辑室 |
| 作品描述 | 三个步骤，整理一场两小时的访谈。#剪辑笔记 |
| 视频原文 | 我以前剪访谈的时候啊，最费时间的其实不是剪，是找那一句话…… |
| 互动数据 | 点赞 128 · 评论 0 · 收藏 36 · 分享 9 · 播放量留空 |
| 回看与追溯 | 视频 ID、原链接、封面链接、发布时间、时长、转写状态 |

- **一次粘贴多条**：短链、作品长链接和整段分享文案都能识别。同批重复作品合并，任务逐条处理，一条失败不影响下一条。
- **看进度，也能查历史**：看板显示采集、转写、写入三个阶段。按作者、标题或视频 ID 搜索，打开详情复制完整原文，失败项可单独重试。
- **重复提交不重复建行**：先查视频 ID，没找到就新增，找到一行就更新，已有多行则停止。写完回读核对数字、封面链接和全文。

<a id="quick-start"></a>
## 先跑通一条，再批量导入

> [!IMPORTANT]
> **Windows 用户**：打开 [Releases](https://github.com/yuntu2026/yt-douyin-archive/releases)，在 Assets 中选择 `Windows-x64-Setup.exe` 结尾的安装包，不是 Source code。程序未做代码签名，请按 [安全说明](SECURITY.md) 核对 SHA-256。若安全软件报警请停止安装，不要关闭防护。

### 1 · 选一种方式启动

**安装版**：双击安装程序，完成后从桌面打开「云途抖音入库工具」。桌面运行时、Node.js 和飞书 MCP 已随包提供。第一次使用仍需准备 Python 3.12 x64（本机转写）、模型和自己的飞书应用；程序会按需下载并校验 FFmpeg。按 [首次配置指南](docs/首次配置.md) 操作，不用执行下面的开发命令。

<details>
<summary>开发者选读 · 从源码启动</summary>

在 Windows x64 上安装 [Python 3.12 x64](https://www.python.org/downloads/release/python-31210/) 和 [Node.js 22](https://nodejs.org/en/download)。下载并解压源码，在能看到 `app.py` 的文件夹里打开 PowerShell，依次运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci --ignore-scripts
.\启动抖音入库.cmd
```

</details>

### 2 · 选择使用方式

| 我想做什么 | 需要准备什么 |
| --- | --- |
| 只下载音频和作品资料 | 完成上面的依赖安装，使用下方 `collect` 命令，不需要飞书账号或语音模型 |
| 用看板批量写入飞书 | 在「首次配置」中设置本机 FunASR、自己的飞书应用与目标多维表格 |
| 跟着做自己的小工具 | 阅读 [开发实战：六段可复制提示词](docs/开发实战.md)，了解每一步的验收方法 |

已有 FunASR 可以直接复用。新电脑可以在「首次配置」中安装 CPU 环境和三套模型，建议预留 **8 GB** 可用空间。飞书应用需要数据表读写权限，自动补列还需要字段管理权限。具体步骤见 **[首次配置指南](docs/首次配置.md)**。

### 3 · 检查第一条结果

粘贴一条你有权处理的抖音分享文案，点 **写入飞书**。等状态变成「已写入」，打开详情，挑一句口播对照原音，再查看飞书记录。确认字段和表格权限无误，再批量提交。

<details>
<summary><strong>只想下载音频？用命令行分步运行</strong></summary>

在源码目录执行。第一条命令只采集，不转写、不写表；后两条按需使用。请把示例文字替换为自己的链接和视频 ID。

```powershell
.\启动抖音入库.cmd collect --anonymous '替换为有权处理的公开视频链接'
.\启动抖音入库.cmd transcribe '替换为采集返回的视频ID'
.\启动抖音入库.cmd sync '替换为已转写的视频ID'
```

源码版文件位于 `data/videos/<视频ID>/`。`audio.wav` 是音频，`视频原文.txt` 是可直接复制的文本，`result.json` 保留作品资料和句段时间戳。安装版数据目录为 `%LOCALAPPDATA%\YuntuDouyin\data`。

</details>

## 常见问题

<details>
<summary>音频会传到云端吗？</summary>

语音识别在本机完成，程序不把音频作为附件上传。采集需要访问视频平台，写入时会把配置的资料、链接和完整原文发往你的飞书表格。请检查表格的共享范围。

</details>

<details>
<summary>为什么播放量是 0，其他数字却有值？</summary>

工具保留接口返回的数字 `0`，没有返回的字段留空。匿名接口给出的 `0` 不代表视频实际无人观看。再次提交默认复用本地结果，不是实时数据监控。

</details>

<details>
<summary>为什么有些视频不能下载？</summary>

作品权限、链接有效期和平台接口都可能影响采集。工具不绕过登录或观看权限。封面保存为链接，原站地址可能失效。

</details>

<details>
<summary>逐字稿可以直接引用吗？</summary>

识别可能听错人名、术语、数字或方言。正式引用前请对照原音，使用他人作品前请确认授权。

</details>

<details>
<summary>开发者怎样运行测试并构建 Windows 安装程序？</summary>

在独立源码副本中使用上面的虚拟环境，准备 Node.js 22 Windows x64 官方发行目录（含 `node.exe` 和 `LICENSE`）及 Inno Setup 6.7.3。把命令中的路径改成实际路径。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.16.0
.\.venv\Scripts\python.exe -X utf8 build_windows.py --node 'C:\Node22\node.exe' --iscc "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
```

`dist` 下是完整运行目录，不能只复制其中的主程序。`release` 下是安装程序。安装器简体中文翻译来自 [Inno Setup 上游](https://github.com/jrsoftware/issrc/blob/main/Files/Languages/ChineseSimplified.isl)。再分发前请核实 [第三方组件许可及源码义务](THIRD_PARTY.md)。

</details>

## 反馈与许可

[报告故障](https://github.com/yuntu2026/yt-douyin-archive/issues/new?template=bug.yml) · [提出功能建议](https://github.com/yuntu2026/yt-douyin-archive/issues/new?template=feature.yml) · [安全问题](SECURITY.md)

反馈问题时，请附上 Windows 版本、失败阶段和脱敏错误信息。**不要上传 App Secret、Cookies、真实表格链接、私人音频或整个数据目录。**

本工具由 [云途 · yuntu2026](https://github.com/yuntu2026) 维护，不是抖音或飞书官方产品。`yt-douyin-archive` 专注于音频下载、口播转写与作品归档，其他抖音工具独立发布。

## 使用与分享

这个项目采用 [MIT 协议](LICENSE.txt)，你可以免费使用、修改，也可以用它接单赚钱。

如果它真的帮你赚到了钱，欢迎回来告诉我一声。我也挺想知道，大家用它做出了什么有意思的东西。

如果觉得好用，欢迎给项目点个 Star。

## 素材与第三方权利

[第三方组件和模型](THIRD_PARTY.md)按各自许可使用。

---

想学 AI，欢迎来社群一起做项目。想聊工具开发或企业培训，可以加微信 `TQwendao`（云途本人）。

<p align="center"><a href="https://www.yuntuagi.cn/learning"><picture><source media="(max-width: 740px)" srcset="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/study-small.q90.webp"><img src="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/study.q90.webp" width="24%" alt="免费AI学习"></picture></a> <a href="https://www.yuntuagi.cn/software/skills"><picture><source media="(max-width: 740px)" srcset="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/download-small.q90.webp"><img src="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/download.q90.webp" width="24%" alt="开源项目下载"></picture></a> <a href="https://www.yuntuagi.cn/enterprise?tab=services"><picture><source media="(max-width: 740px)" srcset="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/services-small.q90.webp"><img src="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/services.q90.webp" width="24%" alt="企业服务"></picture></a> <a href="https://www.yuntuagi.cn/community"><picture><source media="(max-width: 740px)" srcset="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/join-small.q90.webp"><img src="https://raw.githubusercontent.com/YuntuTech/.github/main/profile/links/join.q90.webp" width="24%" alt="加入云途"></picture></a></p>
