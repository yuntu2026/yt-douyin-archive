"""First-run settings dialog. Public API: open_settings(parent) -> bool."""
from pathlib import Path
import asyncio
import json

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QVBoxLayout,
    QWidget, QFileDialog)

import app
import feishu
import setup_support as support


class _Worker(QThread):
    progress = Signal(int, str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.result = None
        self.error = ''

    def run(self):
        try:
            self.result = self.task(self.progress.emit)
        except support.SetupError as exc:
            self.error = str(exc)
        except Exception:
            self.error = '操作未完成。请检查本机用户目录权限、磁盘空间和网络，再重试。'
        finally:
            self.task = None


def _label(text, heading=False):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setStyleSheet('color:#26221f;font-size:16px;font-weight:700' if heading else 'color:#70665e;font-size:13px;')
    return label


def _button(text, slot, primary=False):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedHeight(36)
    if primary:
        button.setObjectName('primary')
    button.clicked.connect(slot)
    return button


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.content_schema = getattr(parent, 'content_schema', False)
        self.setWindowTitle('首次配置与设置')
        self.cfg = support.load_settings()
        self.worker = None
        from theme import STYLE
        self.setStyleSheet(STYLE)
        screen = self.screen().availableGeometry()
        self.resize(min(760, screen.width()-40), min(768, screen.height()-60))
        main = QVBoxLayout(self)
        main.setContentsMargins(18, 14, 18, 15)
        main.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.body = QWidget(objectName='setupBody')
        content = QVBoxLayout(self.body)
        content.setContentsMargins(0,0,6,0)
        content.setSpacing(12)
        scroll.setWidget(self.body)
        main.addWidget(scroll, 1)

        def section(title, subtitle):
            panel = QFrame(objectName='section')
            form = QFormLayout(panel)
            form.setContentsMargins(16,13,16,14)
            form.setVerticalSpacing(9)
            form.setHorizontalSpacing(14)
            form.setLabelAlignment(Qt.AlignLeft|Qt.AlignVCenter)
            form.addRow(_label(title, True))
            form.addRow(_label(subtitle))
            content.addWidget(panel)
            return form

        login = section('抖音登录', '采集作者主页时需要登录。请在独立窗口中登录，完成后关闭窗口。仅导入视频链接可以跳过。')
        login.addRow(_button('登录抖音', self.login))
        form = section('飞书应用与多维表格', '使用已发布的企业自建应用，为应用开通多维表格读写权限，并在目标表添加该应用为可管理的文档应用。')
        self.identity = QLineEdit(placeholderText='cli_ 开头的应用 ID')
        self.secret = QLineEdit(placeholderText='仅保存在本机受限目录')
        self.secret.setEchoMode(QLineEdit.Password)
        self.base = QLineEdit(placeholderText='https://…feishu.cn/base/…?table=tbl…')
        source = feishu.credential_path(self.cfg['mcp'], app.ROOT)
        owned = support.own_credential(source)
        if owned:
            try:
                self.identity.setText(json.loads(owned.read_text(encoding='utf-8'))['app_id'])
            except (OSError, ValueError, KeyError):
                pass
        if source and source.is_file():
            self.secret.setPlaceholderText('已有应用凭据，留空则沿用')
            if not owned:
                self.identity.setPlaceholderText('已有本机应用；如要更换请同时填写两项')
        target = self.cfg['target']
        if target.get('app_token') and target.get('table_id'):
            self.base.setText(f"https://feishu.cn/base/{target['app_token']}?table={target['table_id']}")
            self.base.setCursorPosition(0)
        form.addRow('App ID', self.identity)
        form.addRow('App Secret', self.secret)
        form.addRow('数据表链接', self.base)
        links = QHBoxLayout()
        links.addWidget(_button('飞书开放平台 ↗', lambda: QDesktopServices.openUrl(QUrl('https://open.feishu.cn/app'))))
        links.addStretch()
        links.addWidget(_button('测试飞书连接', self.test_feishu))
        form.addRow(links)
        models = section('本机语音转写', '已有环境可手动选择。首次安装需 Windows x64 和官方 Python 3.12，模型约 2.2 GB，含依赖建议预留 8 GB。安装会联网，不会更改系统 Python。')
        raw = support.asr_paths(self.cfg['asr'])
        root = app.DATA / 'voice'
        managed = support.asr_paths({'python': str(root / 'cpu312/Scripts/python.exe'),
                                     **{key: str(root / 'models' / key) for key in support.MODELS}})
        self.paths = {}
        for key, title in [('python', 'Python'), *((key, data[0]) for key, data in support.MODELS.items())]:
            row = QHBoxLayout()
            row.setSpacing(12)
            entry = QLineEdit(raw.get(key) or managed.get(key, ''))
            entry.setPlaceholderText('已安装 FunASR 的 python.exe' if key=='python' else f'{title}模型目录')
            self.paths[key] = entry
            row.addWidget(entry, 1)
            row.addWidget(_button('浏览', lambda checked=False, k=key: self.choose(k)))
            models.addRow(title, row)
        tools = QHBoxLayout()
        tools.addWidget(_button('下载 Python ↗', lambda: QDesktopServices.openUrl(QUrl(support.PY_URL))))
        tools.addStretch()
        tools.addWidget(_button('测试转写环境', self.test_asr))
        tools.addWidget(_button('一键安装 CPU 环境及模型', self.install))
        models.addRow(tools)
        content.addStretch()
        self.status = _label('填写后点击保存。不会上传音频或在命令行显示密钥。')
        main.addWidget(self.status)
        self.meter = QProgressBar()
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(6)
        self.meter.hide()
        main.addWidget(self.meter)
        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel = _button('取消', self.reject)
        self.confirm = _button('保存设置', self.save, True)
        footer.addWidget(self.cancel)
        footer.addWidget(self.confirm)
        main.addLayout(footer)

    def choose(self, key):
        if key == 'python':
            value, _ = QFileDialog.getOpenFileName(self, '选择已安装 FunASR 的解释器', '', 'Python (python.exe)')
        else:
            value = QFileDialog.getExistingDirectory(self, '选择包含 config.yaml 和 model.pt 的模型目录')
        if value:
            self.paths[key].setText(value)

    def values(self):
        return {key: edit.text().strip().strip('"') for key, edit in self.paths.items()}

    def info(self, text, error=False):
        self.status.setStyleSheet('font-size:13px;color:' + ('#a53040' if error else '#70553e'))
        self.status.setText(text)

    def start(self, task, message, success):
        if self.worker:
            return
        self.info(message)
        self.meter.setRange(0,0)
        self.meter.show()
        for widget in (self.confirm, self.cancel, self.body):
            widget.setEnabled(False)
        worker = self.worker = _Worker(task, self)
        worker.progress.connect(self.progress)
        self.success = success
        worker.finished.connect(self.finished_work)
        worker.start()

    def progress(self, step, message):
        self.meter.setRange(0,8)
        self.meter.setValue(step-1)
        self.info(f'{step} / 8  ·  {message}')

    def finished_work(self):
        worker, self.worker = self.worker, None
        self.meter.hide()
        for widget in (self.confirm, self.cancel, self.body):
            widget.setEnabled(True)
        if worker.error:
            self.info(worker.error, True)
        else:
            self.success(worker.result)
        worker.deleteLater()

    def login(self):
        import douyin_home
        def sign_in(_):
            try:
                douyin_home.login_douyin(quiet=True)
            except douyin_home.DouyinListError:
                raise support.SetupError('未检测到登录状态。请确认已安装 Chrome 或 Edge，登录抖音后再关闭独立窗口。') from None
        self.start(sign_in, '请在浏览器中登录抖音，完成后关闭该窗口。', lambda _: self.info('已保存独立登录状态。'))

    def install(self):
        preferred = self.values()['python']
        def ready(paths):
            for key, path in paths.items():
                self.paths[key].setText(path)
            self.info('安装及试转写通过。请点击「保存设置」。')
        self.start(lambda progress: support.install(preferred, progress), '准备检查安装环境…', ready)

    def test_asr(self):
        asr = self.values()
        self.start(lambda _: support.verify_runtime(asr), '正在加载本机模型并试转写，请稍候…',
                   lambda _: self.info('本机模型已成功加载并通过试转写。'))

    def test_feishu(self):
        identity, secret, base = (x.text().strip() for x in (self.identity, self.secret, self.base))
        cfg = dict(self.cfg['mcp'])
        def check(_):
            try:
                target = app.parse_table_url(base)
            except ValueError:
                raise support.SetupError('请填写有效的飞书 /base/ 数据表链接，包含 table 参数。') from None
            dest = None
            try:
                if secret:
                    if not identity.startswith('cli_'):
                        raise support.SetupError('请填写正确的飞书 App ID。')
                    # The official MCP client needs a protected file, never a command argument.
                    dest = support.store_credentials(identity, secret)
                    cfg.update(command='', args=[], env={}, transport='stdio', credential_file=str(dest))
                elif identity:
                    own = support.own_credential(feishu.credential_path(cfg, app.ROOT))
                    if not own or json.loads(own.read_text(encoding='utf-8')).get('app_id') != identity:
                        raise support.SetupError('请同时填写该应用的 App Secret。')
                import feishu_content
                fields = asyncio.run(feishu.inspect_fields(cfg, target, app.ROOT))
                if self.content_schema:
                    wrong = [name for name, (kind, _) in feishu_content.FIELD_SCHEMA.items()
                             if fields.get(name) != kind]
                    if wrong:
                        raise support.SetupError('连接成功。新版表格需要补齐或调整字段类型：' + '、'.join(wrong))
                return len(fields)
            except support.SetupError:
                raise
            except Exception:
                raise support.SetupError('飞书读取失败。请核对 App ID、Secret、应用已发布的权限、数据表链接及文档应用授权。') from None
            finally:
                if dest:
                    dest.unlink(missing_ok=True)
                    dest.parent.rmdir()
        self.start(check, '正在通过飞书 MCP 只读测试连接…',
                   lambda n: self.info(f'连接成功，读到 {n} 个字段。未写入记录，写权限将在首次入库时验证。'))

    def save(self):
        try:
            support.save_settings(self.cfg, self.identity.text(), self.secret.text(), self.base.text(), self.values())
        except support.SetupError as exc:
            self.info(str(exc), True)
            return
        except Exception:
            self.info('未能保存设置，请检查本机目录权限与既有配置文件格式。', True)
            return
        self.secret.clear()
        self.accept()

    def reject(self):
        if self.worker:
            self.info('操作还在进行，完成后才能关闭。可以先最小化窗口。')
            return
        self.secret.clear()
        super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)


def open_settings(parent=None):
    """Open the modal dialog. True means settings were committed successfully."""
    try:
        dialog = SettingsDialog(parent)
    except support.SetupError as exc:
        QMessageBox.warning(parent, '无法打开设置', str(exc))
        return False
    try:
        return dialog.exec() == QDialog.Accepted
    finally:
        dialog.deleteLater()
