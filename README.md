# 云途抖音入库工具

![抖音入库工具 · 把视频口播整理进飞书表格](readme-cover.png)

粘贴抖音作者主页或视频链接，工具在本机转写口播，把原文、封面和互动数据整理进飞书多维表格。

## [📖 查看文字版教程 ↗](https://www.yuntuagi.cn/learning/tools/yt-douyin-archive)

| 想做什么 | 从这里开始 |
| --- | --- |
| 自己安装 | [下载 Windows x64 安装包](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.1.0/YuntuDouyin-1.1.0-Windows-x64-Setup.exe) · [首次配置](docs/首次配置.md) |
| 让 Agent 安装并调用 | [复制安装指令](docs/Agent.md) · [下载安装脚本](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.1.0/install-agent.ps1) |
| 查看源码 | [下载 v1.1.0 源码](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.1.0/YuntuDouyin-1.1.0-Source.zip) · [MIT 许可](LICENSE.txt) |
| 核对文件 | [SHA-256 校验值](https://github.com/yuntu2026/yt-douyin-archive/releases/download/v1.1.0/SHA256SUMS.txt) · [安全说明](SECURITY.md) |

适用于 Windows 10 / 11 x64。安装包未签名，内含桌面程序、CLI、Node.js 和飞书 MCP。本机转写另需 Python 3.12 x64 和语音模型，建议预留 8 GB。只处理自己有权使用的作品。

<a id="quick-start"></a>
## 先用一条视频试试

1. 在「设置」中连接自己的飞书应用和多维表格，按[字段清单](docs/首次配置.md)准备 15 列。测试连接后，选择已有的 FunASR 环境，或安装 CPU 版模型。测试转写并保存设置。
2. 选择「视频链接」，粘贴一条作品链接或分享文案，点击「开始入库」。也可以一次粘贴多条链接。
3. 完成后打开「飞书表格」，在「视频原文」列搜索一句口播。新视频会写入封面附件和原文。再次提交同一视频时，只更新点赞、收藏、评论、分享和采集时间。

## 批量整理一个作者的作品

在「设置」中点「登录抖音」，本人登录后关闭独立窗口。回到「作者主页」，粘贴主页长链接，先选 5 条试跑，也可以选 10 条或全部。全量采集可能需要很长时间。

![新版作者主页入库窗口，五条演示记录中有一条失败，可单独重试](docs/展示/v1.1/board-1060.webp)

上图使用演示数据。进度 100% 表示每条都处理过。示例中有 4 条成功、1 条失败，点该行的「重试」即可。双击一行可以查看说明，已保存原文时可直接打开文本。

- **中断后继续**　关闭窗口后保留进度。再次打开会自动继续未完成的任务。批次开始后请勿切换目标表格。
- **已有多条同 ID 记录**　工具会跳过该视频并标为失败。先核对表格里的重复记录，再重试。
- **本机保存**　安装版的任务与原文位于 `%LOCALAPPDATA%\YuntuDouyin\data\auto`。默认保留音视频。勾选清理后，只有成功入库的作品才会清理临时音视频，封面和原文保留。

<details>
<summary>查看新版设置窗口</summary>

打开「设置」可以重新测试飞书和转写环境。登录作者主页的步骤可以单独完成。

![抖音独立登录、飞书应用与本机语音转写设置](docs/展示/v1.1/settings.webp)

</details>

## Agent 调用

安装后直接运行以下 PowerShell 示例。预览命令使用虚构视频 ID，不联网、不写表。

```powershell
$cli = "$env:LOCALAPPDATA\Programs\YuntuDouyin\yt-douyin.exe"
& $cli doctor
& $cli plan --videos 'https://www.douyin.com/video/123456'
& $cli status
```

```json
{"ok":true,"version":"1.1.0","plan":{"source":"videos","count":1},"write":false}
```

`local` 只在本机转写一条视频。批量入库、继续和重试需要显式传入 `--write`，请先关闭桌面端。只读查询可与桌面端同时运行。详见[命令、返回值与退出码](docs/Agent.md)。

## 从 1.0.0 升级

先关闭旧版，备份 `%LOCALAPPDATA%\YuntuDouyin`，再安装新版。原表和历史可从开始菜单的「云途抖音入库工具 · 旧版表格」继续访问。新旧界面共用设置，字段要求不同。建议给新版单独准备一张表，切换前确认目标链接。回退时保留新数据副本，卸载后重装[原版本](https://github.com/yuntu2026/yt-douyin-archive/releases/tag/v1.0.0)，再按需恢复备份。历史发行包沿用各自随附许可。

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

<details>
<summary><strong>只想下载音频？用命令行分步运行</strong></summary>

在源码目录执行。第一条只采集，第二条只转写。第三条 sync 会写入旧版飞书表，请先核对目标。请把示例文字替换为自己的链接和视频 ID。

```powershell
.\启动抖音入库.cmd collect --anonymous '替换为有权处理的公开视频链接'
.\启动抖音入库.cmd transcribe '替换为采集返回的视频ID'
.\启动抖音入库.cmd sync '替换为已转写的视频ID'
```

源码版文件位于 `data/videos/<视频ID>/`。`audio.wav` 是音频，`视频原文.txt` 是可直接复制的文本，`result.json` 保留作品资料和句段时间戳。安装版数据目录为 `%LOCALAPPDATA%\YuntuDouyin\data`。

</details>

## 常见问题

<details>
<summary>为什么测试飞书连接成功，入库仍然失败？</summary>

测试只读取字段。请确认表格应用有记录写入和封面上传权限，再核对 15 个字段的名称和类型。视频ID 需要使用文本列。

</details>

<details>
<summary>为什么没有读到作者的作品？</summary>

请粘贴浏览器地址栏中的作者主页长链接，并在「设置」中重新登录抖音，完成后关闭独立登录窗口。作品权限、登录状态和平台接口变化都会影响结果。

</details>

<details>
<summary>音频和原文会发送到哪里？</summary>

FunASR 在本机识别音频。入库时，飞书会收到原文、封面、作品信息和互动数据。只需要本地转写时使用 CLI 的 local 命令。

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
