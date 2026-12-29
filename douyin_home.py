"""List a Douyin author's videos with yt-dlp (5, 10, or all).

Examples:
    python douyin_home.py "https://www.douyin.com/user/MS4w..." --count 5
    python douyin_home.py "https://www.douyin.com/user/MS4w..." --count 10
    python douyin_home.py "https://www.douyin.com/user/MS4w..." --count all

The heavy lifting is done by the local yt-dlp extractor in
``yt_dlp_plugins/extractor/douyin_user.py``. Cookies are read from a browser
that is already logged in to Douyin, or from a Netscape cookies.txt file.
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
DEDICATED_PROFILE_NAME = "douyin-browser-profile"
DEDICATED_STATE_NAME = "douyin-browser-profile.json"
LOGIN_URL = "https://www.douyin.com/"
UIFID_NAMES = ("UIFID", "UIFID_TEMP", "uifid", "uifid_temp", "uifidtemp", "UIFIDTEMP")
SESSION_NAMES = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard", "passport_auth_status")

NO_LOGIN_MESSAGE = (
    "没有找到已登录的抖音会话。\n"
    "方式一（推荐）：运行 `python douyin_home.py --login`，在弹出的独立窗口里用抖音 App 扫码登录，"
    "登录后关闭窗口。之后读取列表不受你平时使用的 Chrome 影响。\n"
    "方式二：在 Chrome 或 Edge 打开 https://www.douyin.com/ 登录后重试。\n"
    "如果登录在其他浏览器配置：--browser \"chrome:Profile 1\"；已有导出的 Cookies 文件：--cookies cookies.txt。"
)
LOCKED_COOKIE_MESSAGE = (
    "Chrome 正在运行，Windows 锁定了它的 Cookie 数据库，无法读取抖音登录会话。\n"
    "请运行 `python douyin_home.py --login` 使用本工具的独立登录窗口（推荐，登录一次后不受主浏览器影响），"
    "或者完全退出 Chrome 后重试，或用 --cookies cookies.txt 指定导出的 Cookies 文件。"
)


class _QuietLogger:
    """Keep yt-dlp's own error log from duplicating our localized message."""

    def debug(self, message):
        pass

    def info(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


def _project_root():
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return PROJECT_ROOT


def _load_plugins():
    """Make yt-dlp discover the ``yt_dlp_plugins`` package shipped here."""
    from yt_dlp.globals import all_plugins_loaded, plugin_dirs
    from yt_dlp.plugins import load_all_plugins

    root = str(_project_root())
    current = list(plugin_dirs.value or [])
    wanted = [root] + [item for item in current if item != root]
    if wanted != current:
        plugin_dirs.value = wanted
        all_plugins_loaded.value = False
    if not all_plugins_loaded.value:
        load_all_plugins()


def _data_dir():
    if getattr(sys, "frozen", False):
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) / "YuntuDouyin" if local else Path.home() / ".yuntu-douyin"
        return base / "data"
    return PROJECT_ROOT / "data"


def _dedicated_root():
    return _data_dir() / DEDICATED_PROFILE_NAME


def _dedicated_default_dir():
    return _dedicated_root() / "Default"


def _dedicated_state_path():
    return _data_dir() / DEDICATED_STATE_NAME


def _read_browser_state():
    try:
        state = json.loads(_dedicated_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_browser_state(browser):
    target = _dedicated_state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"browser": browser}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def dedicated_browser():
    browser = _read_browser_state().get("browser")
    if browser not in ("chrome", "edge") or not _dedicated_default_dir().is_dir():
        raise DouyinListError("请先在设置中登录抖音，登录完成后关闭独立窗口。", needs_login=True)
    return f"{browser}:{_dedicated_default_dir()}"


def _browser_tuple(spec):
    """Parse ``chrome`` / ``chrome:Profile 1`` into yt-dlp's option tuple."""
    if not spec:
        return None
    browser, separator, profile = spec.partition(":")
    return browser.strip(), (profile if separator else None), None, None


def _candidate_specs(browser):
    if browser and str(browser).strip().lower() != "auto":
        return [browser]
    return [dedicated_browser()]


def _entry_value(entry, key, default=""):
    value = entry.get(key)
    return default if value is None else value


def _extract_once(url, limit, browser=None, cookie_file=None, quiet=True):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    opts = {
        "quiet": quiet,
        "no_warnings": quiet,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "socket_timeout": 30,
        "noplaylist": False,
        "logger": _QuietLogger(),
    }
    if limit is not None:
        opts["playlistend"] = limit
    if cookie_file:
        opts["cookiefile"] = str(cookie_file)
    else:
        cookiesfrombrowser = _browser_tuple(browser)
        if cookiesfrombrowser:
            opts["cookiesfrombrowser"] = cookiesfrombrowser
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info)
    except DownloadError as exc:
        raise _classify_download_error(exc, browser) from None
    if not isinstance(info, dict) or not isinstance(info.get("entries"), list):
        raise DouyinListError("yt-dlp 没有返回作者视频列表。请确认链接能在浏览器打开。")
    return info


def _classify_download_error(exc, browser):
    raw = str(exc)
    lower = raw.lower()
    if "could not copy" in lower and "cookie database" in lower:
        return DouyinListError(LOCKED_COOKIE_MESSAGE, kind="cookie_locked", needs_login=True)
    if (
        "failed to decrypt" in lower
        or "could not decrypt" in lower
        or "dpapi" in lower
        or "keyring" in lower
    ):
        return DouyinListError(
            "无法解密浏览器的 Cookies。请尝试在浏览器里重新登录抖音，"
            "或运行 `python douyin_home.py --login` 使用独立登录窗口。",
            kind="cookie_problem",
        )
    if "could not find" in lower and "cookies database" in lower:
        return DouyinListError(
            f"找不到浏览器 {browser or ''} 的 Cookies 数据库。"
            "请确认已安装 Chrome 或 Edge，或运行 `python douyin_home.py --login` 使用独立登录窗口。",
            kind="cookie_problem",
        )
    if any(
        marker in raw
        for marker in (
            "需要登录",
            "UIFID",
            "登录 Cookie",
            "登录状态可能已过期",
            "请确认浏览器已登录",
            "空的作者作品列表",
            "Fresh cookies",
            "Sign in",
            "log in",
        )
    ) or any(marker in lower for marker in ("login", "sign in")):
        return DouyinListError(NO_LOGIN_MESSAGE, kind="login", needs_login=True)
    if "unsupported url" in lower:
        return DouyinListError("链接不是抖音作者主页。请粘贴 https://www.douyin.com/user/... 链接。")
    return DouyinListError(f"yt-dlp 读取作者主页失败：{raw.splitlines()[-1]}")


def _aggregate_cookie_error(errors):
    kinds = {error.kind for _, error in errors}
    if "cookie_locked" in kinds:
        return DouyinListError(LOCKED_COOKIE_MESSAGE, kind="cookie_locked", needs_login=True)
    if "login" in kinds:
        return DouyinListError(NO_LOGIN_MESSAGE, kind="login", needs_login=True)
    return DouyinListError(
        "无法从 Chrome/Edge 读取抖音登录状态。\n"
        "请运行 `python douyin_home.py --login` 使用本工具的独立登录窗口，"
        "或在 Chrome/Edge 登录抖音后重试；也可以用 --browser 指定浏览器配置。\n"
        + "\n".join(str(error) for _, error in errors),
        kind="cookie_problem",
        needs_login=True,
    )


def extract_author_videos(url, count="10", browser="auto", cookie_file=None, quiet=True):
    """Return the yt-dlp playlist info for an author homepage.

    ``count`` is an int (or numeric string) for a limited list, or ``"all"``
    for every public video. Raises ``DouyinListError`` with a user-facing
    message when the homepage cannot be read.
    """
    count_text = str(count).strip().lower()
    if count_text in ("all", "全部", ""):
        limit = None
    else:
        try:
            limit = int(count_text)
        except ValueError:
            raise DouyinListError("数量只能是 5、10 或 all。")
        if limit < 1:
            raise DouyinListError("数量必须大于 0。")

    _load_plugins()
    if cookie_file:
        return _extract_once(url, limit, cookie_file=cookie_file, quiet=quiet)
    specs = _candidate_specs(browser)
    if len(specs) == 1:
        return _extract_once(url, limit, browser=specs[0], quiet=quiet)
    errors = []
    for spec in specs:
        try:
            return _extract_once(url, limit, browser=spec, quiet=quiet)
        except DouyinListError as exc:
            if exc.kind == "generic":
                raise
            errors.append((spec, exc))
    raise _aggregate_cookie_error(errors)


class DouyinListError(RuntimeError):
    def __init__(self, message, needs_login=False, kind="generic"):
        super().__init__(message)
        self.needs_login = needs_login
        self.kind = kind


def _print_table(info, limit_label):
    entries = info.get("entries") or []
    print(f"作者：{info.get('uploader') or info.get('title') or '未知'}")
    print(f"选择：{limit_label}")
    print(f"总数量：{len(entries)} 条\n")
    if not entries:
        print("没有读取到视频。")
        return
    rows = []
    for index, entry in enumerate(entries, 1):
        title = str(_entry_value(entry, "title", "")).replace("\r", " ").replace("\n", " ").strip()
        link = _entry_value(entry, "webpage_url") or _entry_value(entry, "url")
        rows.append((index, title or "（无标题）", link))
    index_width = max(len(str(len(rows))), 1)
    for index, title, link in rows:
        print(f"{index:>{index_width}}. {title}\n   {link}")
    print(f"\n共 {len(rows)} 条")


def _write_json(info, path):
    import json

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _write_csv(info, path):
    entries = info.get("entries") or []
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "序号",
        "视频ID",
        "标题",
        "视频链接",
        "作者",
        "发布时间",
        "点赞数",
        "评论数",
        "收藏数",
        "分享数",
        "时长秒",
        "封面链接",
    ]
    from datetime import datetime

    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index, entry in enumerate(entries, 1):
            timestamp = entry.get("timestamp")
            published = ""
            if timestamp:
                try:
                    published = datetime.fromtimestamp(int(timestamp)).strftime("%Y-%m-%d %H:%M:%S")
                except (TypeError, ValueError, OSError):
                    published = ""
            writer.writerow(
                {
                    "序号": index,
                    "视频ID": _entry_value(entry, "id"),
                    "标题": _entry_value(entry, "title"),
                    "视频链接": _entry_value(entry, "webpage_url") or _entry_value(entry, "url"),
                    "作者": _entry_value(entry, "uploader"),
                    "发布时间": published,
                    "点赞数": _entry_value(entry, "like_count"),
                    "评论数": _entry_value(entry, "comment_count"),
                    "收藏数": _entry_value(entry, "save_count"),
                    "分享数": _entry_value(entry, "share_count"),
                    "时长秒": _entry_value(entry, "duration"),
                    "封面链接": _entry_value(entry, "thumbnail"),
                }
            )
    return target


def _browser_candidates():
    """Yield installed Chromium browsers, Chrome first."""
    local = os.environ.get("LOCALAPPDATA")
    program = os.environ.get("PROGRAMFILES")
    program_x86 = os.environ.get("PROGRAMFILES(X86)")
    for browser, roots, relative in (
        ("chrome", (local, program, program_x86), ("Google", "Chrome", "Application", "chrome.exe")),
        ("edge", (program_x86, program, local), ("Microsoft", "Edge", "Application", "msedge.exe")),
    ):
        for root in roots:
            if root:
                yield browser, Path(root).joinpath(*relative)


def _find_browser_for_login():
    for browser, executable in _browser_candidates():
        if executable.is_file():
            return browser, executable
    raise DouyinListError(
        "没有找到 Chrome 或 Edge，无法打开独立登录窗口。请先安装 Chrome 或 Edge。",
        kind="cookie_problem",
    )


def _profile_has_login(browser, profile_dir):
    from yt_dlp.cookies import extract_cookies_from_browser

    try:
        jar = extract_cookies_from_browser(
            browser,
            profile=str(profile_dir),
            logger=_QuietLogger(),
            keyring=None,
        )
    except Exception:
        return False
    cookies = {cookie.name: cookie.value for cookie in jar if cookie.value}
    return any(cookies.get(name) for name in UIFID_NAMES) and any(
        cookies.get(name) for name in SESSION_NAMES
    )


def login_douyin(wait_timeout=1800, *, quiet=False):
    """Open a dedicated Chromium window and save its Douyin login state."""
    def announce(message, **kwargs):
        if not quiet and sys.stdout:
            print(message, **kwargs)

    browser, executable = _find_browser_for_login()
    root = _dedicated_root()
    profile_dir = _dedicated_default_dir()
    root.mkdir(parents=True, exist_ok=True)
    command = [
        str(executable),
        f"--user-data-dir={root}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        LOGIN_URL,
    ]
    announce(f"正在打开独立登录窗口（{browser}）……", flush=True)
    announce("请用抖音 App 扫码或手机号登录。登录成功后，关闭这个浏览器窗口，工具会自动读取登录状态。", flush=True)
    announce("这个窗口和你平时使用的 Chrome 互不影响。", flush=True)
    try:
        process = subprocess.Popen(command)
    except OSError as exc:
        raise DouyinListError(f"无法启动浏览器：{exc}", kind="cookie_problem") from None
    announce("等待登录窗口关闭……", flush=True)
    try:
        process.wait(timeout=wait_timeout)
    except subprocess.TimeoutExpired:
        raise DouyinListError(
            "登录窗口超过 30 分钟仍未关闭。请关闭登录窗口后重新运行 --login。",
            kind="login",
            needs_login=True,
        ) from None

    for _ in range(12):
        if _profile_has_login(browser, profile_dir):
            _write_browser_state(browser)
            announce("登录状态已保存。现在可以回去读取作者主页视频列表了。", flush=True)
            return
        time.sleep(1)
    raise DouyinListError(
        "登录窗口已关闭，但没有检测到抖音登录会话。请重新运行 --login，"
        "确认扫码登录成功并等待抖音主页出现后再关闭窗口。",
        kind="login",
        needs_login=True,
    )


def _build_parser():
    parser = argparse.ArgumentParser(
        description="用 yt-dlp 读取抖音作者主页的视频列表（5 条、10 条或全部）。",
    )
    parser.add_argument("url", nargs="?", help="抖音作者主页链接，例如 https://www.douyin.com/user/MS4w...")
    parser.add_argument(
        "--login",
        action="store_true",
        help="打开独立浏览器窗口登录抖音；登录后关闭窗口即可，不需要主页链接",
    )
    parser.add_argument(
        "--count",
        default="10",
        help="获取数量：5、10 或 all（默认 10）",
    )
    parser.add_argument(
        "--browser",
        default="auto",
        help="读取登录 Cookie 的浏览器：auto（默认，仅本工具独立登录）、chrome、edge、\"chrome:Profile 1\"",
    )
    parser.add_argument(
        "--cookies",
        help="Netscape 格式 Cookies 文件；设置后不再读取 --browser",
    )
    parser.add_argument("--json-out", help="把 yt-dlp 的完整结果保存为 JSON")
    parser.add_argument("--csv-out", help="把标题、链接、互动数据等保存为 CSV（Excel 可打开）")
    parser.add_argument("--quiet", action="store_true", help="不逐条打印标题和链接，只输出总数与文件路径")
    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = _build_parser().parse_args(argv)
    if args.login:
        try:
            login_douyin()
        except DouyinListError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2 if exc.needs_login else 1
        return 0
    if not args.url:
        print("错误：请提供抖音作者主页链接，或使用 --login 登录抖音。", file=sys.stderr)
        return 1
    try:
        info = extract_author_videos(
            args.url,
            count=args.count,
            browser=args.browser,
            cookie_file=args.cookies,
            quiet=True,
        )
    except DouyinListError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2 if exc.needs_login else 1
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    count_text = str(args.count).strip().lower()
    limit_label = "全部" if count_text in ("all", "全部", "") else f"前 {count_text} 条"
    if not args.quiet:
        _print_table(info, limit_label)
    else:
        print(f"总数量：{len(info.get('entries') or [])} 条")
    if args.json_out:
        target = _write_json(info, args.json_out)
        print(f"JSON：{target}")
    if args.csv_out:
        target = _write_csv(info, args.csv_out)
        print(f"CSV：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
