# 让 Agent 安装和调用

适用于 Windows 10 / 11 x64。手动安装和 Agent 安装使用同一份程序。桌面端与 CLI 共用配置和任务。已安装 1.1.0 时直接从「检查环境」开始。

## 安装

把下面这段发给有 Windows 终端权限的 Agent。

> 请从 https://github.com/yuntu2026/yt-douyin-archive/releases/tag/v1.1.0 获取 install-agent.ps1 和 Windows x64 安装包，核对 SHA256SUMS.txt，按仓库 docs/Agent.md 安装。先运行 doctor 和 plan，告诉我还缺哪些配置。不要读取凭据文件、登录账号或写入飞书。

脚本只为当前用户安装，默认不启动窗口，不改 PATH。退出运行中的桌面端和 CLI 后，在新目录里执行以下命令。安装器未签名，安全软件报警时请停止。下载命令需要已登录的 GitHub CLI。也可以从发行页手动下载这三个文件到同一目录，跳过第一行。

```powershell
gh release download v1.1.0 --repo yuntu2026/yt-douyin-archive --pattern install-agent.ps1 --pattern '*Setup.exe' --pattern SHA256SUMS.txt
$checks = Get-Content .\SHA256SUMS.txt
foreach ($file in 'install-agent.ps1','YuntuDouyin-1.1.0-Windows-x64-Setup.exe') {
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($checks -notcontains "$hash  $file") { throw "校验失败 $file" }
}
.\install-agent.ps1 -VerifyOnly
.\install-agent.ps1
```

脚本也会核对内置的安装包摘要。系统策略限制脚本时，请保留现有策略，完成上述校验后手动安装。安装程序也支持参数 `/CURRENTUSER /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCLOSEAPPLICATIONS /SP-`。

## 检查环境

脚本的 JSON 返回实际的 `cli` 路径。自选目录时，将路径改为安装目录内的 `yt-douyin.exe`。从源码运行时，用 `.\.venv\Scripts\python.exe -X utf8 agent_cli.py` 替代 `& $cli`，配置和任务位于源码目录。

```powershell
$cli = "$env:LOCALAPPDATA\Programs\YuntuDouyin\yt-douyin.exe"
& $cli doctor
& $cli plan --author 'https://www.douyin.com/user/MS4wDemoCreator' --count 5
& $cli plan --videos 'https://www.douyin.com/video/123456'
& $cli status
```

示例用虚构 ID，只检查输入，不访问抖音。最后一条只读查询当前或最近任务。没有任务时返回 `"task":null`。视频预览的输出如下。

```json
{"ok":true,"version":"1.1.0","plan":{"source":"videos","count":1},"write":false}
```

`doctor` 的 `ok` 表示检查成功，`ready` 表示四项本机配置均存在。它不验证网络、凭据有效期、模型能否加载或写入权限。按[首次配置](首次配置.md)在桌面设置中完成飞书应用、数据表和语音模型配置。采集作者主页还需本人通过「登录抖音」或 `& $cli login` 登录独立窗口。不要向 Agent 发送密钥或登录文件。

## 处理真实任务

先明确来源、数量和目标表。下面的变量由调用方填入获准处理的真实链接，按需选择一条命令。作者主页默认处理前 5 条，数量可选 5、10、all。多条视频用空格或换行合并成一个参数。短链接在正式任务中解析。列表解析失败时请检查链接，再次提交。

```powershell
& $cli local $videoUrl
& $cli run --author $authorUrl --count 5 --write
& $cli run --videos $videoLinks --write
```

- `local` 使用本机模型，只处理一条视频并返回本地 result.json 路径，可能复用已保存的转写结果。
- `run` 在前台等待完成，按视频 ID 新增或更新到配置的飞书表。加 `--cleanup` 会在写入成功后删除本地临时音视频，默认保留。只在用户明确要求清理时使用。
- 新建、继续和重试要求 `--write`。一次只能有一个写入进程，运行这些命令前先关闭桌面端。查询可以在另一终端与桌面端或 CLI 同时运行。中断后先核对目标表，打开桌面端会自动续跑，CLI 用 resume 继续。
- 成功项和失败项都计入完成数。按回执中的 `task.id` 和 `rows[].id` 指定任务或失败行，`--row` 填行 ID。每页默认 40 条，上限 200，按 `has_more` 翻页。失败原因可在桌面端双击对应行查看。写入结果不明时先在飞书核对视频 ID。

```powershell
& $cli status --task 1 --page 1 --limit 40
& $cli retry --task 1 --row 3 --write
& $cli retry --task 1 --write
& $cli resume --write
```

除帮助及版本号外，标准输出为一份 UTF-8 JSON。退出码 0 表示命令成功，2 为输入无效，3 为缺少配置，4 为已有进程或未完成任务，5 为操作失败或部分失败，130 为键盘中断。查询成功时仍应读取任务本身的 status。请勿将日志、用户目录、表格地址或原文随错误上报。
