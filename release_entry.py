"""Windowed executable entry; keep console-less libraries and subprocesses usable."""
import json
import os
import sys
from pathlib import Path

for name in ('stdout','stderr'):
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, 'w', encoding='utf-8'))


def main():
    if Path(sys.executable).stem.lower() == 'yt-douyin':
        import logging
        import agent_cli
        logging.disable(logging.CRITICAL)
        raise SystemExit(agent_cli.main())
    import app
    import auto_ui
    import dashboard
    import setup_ui
    if sys.argv[1:] == ['--self-test']:
        import asyncio
        import yt_dlp
        import feishu
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QIcon
        gui = QApplication([])
        assert not QIcon(dashboard.MARK).pixmap(32,32).isNull()
        assert (app.ROOT / 'node.exe').is_file()
        assert (app.ROOT / 'funasr_worker.py').is_file()
        assert (app.ROOT / 'asr_stream_worker.py').is_file()
        assert (app.ROOT / 'yt_dlp_plugins' / 'extractor' / 'douyin_user.py').is_file()
        cfg = app.config()
        # Tool discovery does not authenticate or write a record.
        cfg['mcp'] = {'node': str(app.ROOT/'node.exe'), 'env': {'APP_ID':'cli_test','APP_SECRET':'testonly'}}
        tool, keys = asyncio.run(feishu.check(cfg['mcp'], app.ROOT))
        with yt_dlp.YoutubeDL({'quiet':True}) as downloader:
            assert downloader.get_info_extractor('Douyin')
        (app.HOME_DIR/'self-test.json').write_text(json.dumps({'mcp': tool, 'keys':keys, 'ui':True, 'yt_dlp':True}), encoding='utf-8')
        return
    if sys.argv[1:] == ['--legacy']:
        dashboard.launch()
    else:
        auto_ui.launch()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        if Path(sys.executable).stem.lower() == 'yt-douyin':
            print('{"ok":false,"error":"startup_failed"}')
            sys.exit(5)
        import ctypes
        if sys.argv[1:] == ['--self-test']:
            import traceback
            (Path(os.environ['LOCALAPPDATA'])/'self-test-error.txt').write_text(traceback.format_exc(),encoding='utf-8')
        else:
            ctypes.windll.user32.MessageBoxW(0, '启动失败：' + type(exc).__name__ + '。请重新安装完整程序。', '云途抖音入库工具', 16)
        sys.exit(1)
