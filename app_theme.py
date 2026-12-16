"""Shared light and dark appearance for the desktop UI."""
from pathlib import Path
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


COLORS = {
    "light": dict(bg="#f5f7f8", surface="#ffffff", text="#1c2b33", muted="#52636c",
                  border="#bac8cd", hover="#e8f2f1", accent="#126c68", accent_hover="#0d5956",
                  accent_text="#ffffff", disabled="#e4e9eb", disabled_text="#65757d",
                  selected="#d8eeeb", selected_text="#123f3d", track="#e2e9eb"),
    "dark": dict(bg="#151e2b", surface="#1d2b3c", text="#edf4fb", muted="#a6b8ca",
                 border="#465a70", hover="#293e52", accent="#73dfcb", accent_hover="#9feedd",
                 accent_text="#0e3030", disabled="#243347", disabled_text="#a0afbf",
                 selected="#285453", selected_text="#ffffff", track="#2a3c50"),
    "cyberpunk": dict(bg="#000000", surface="#020617", text="#d1fae5", muted="#89c7d1",
                      border="#0e7490", hover="#092b38", accent="#22d3ee", accent_hover="#67e8f9",
                      accent_text="#001018", disabled="#13242d", disabled_text="#9bb3bb",
                      selected="#0e7490", selected_text="#ffffff", track="#06212d"),
}


def theme_name(settings):
    value = settings.value("appearance/theme", "cyberpunk")
    return value if value in COLORS else "cyberpunk"


def apply_theme(settings, app=None):
    app = app or QApplication.instance()
    if not app:
        return
    name = theme_name(settings)
    app.setProperty("meeting2txt_theme", name)
    c = COLORS[name]
    palette = app.palette()
    for role, color in (
        (QPalette.ColorRole.Window, c["bg"]),
        (QPalette.ColorRole.WindowText, c["text"]),
        (QPalette.ColorRole.Base, c["surface"]),
        (QPalette.ColorRole.AlternateBase, c["hover"]),
        (QPalette.ColorRole.Text, c["text"]),
        (QPalette.ColorRole.Button, c["surface"]),
        (QPalette.ColorRole.ButtonText, c["text"]),
        (QPalette.ColorRole.PlaceholderText, c["muted"]),
        (QPalette.ColorRole.Highlight, c["selected"]),
        (QPalette.ColorRole.HighlightedText, c["selected_text"]),
        (QPalette.ColorRole.Link, c["accent"]),
        (QPalette.ColorRole.LinkVisited, c["accent"]),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["disabled_text"]))
    app.setPalette(palette)
    app.setFont(QFont("DejaVu Sans Mono" if name == "cyberpunk" else "Noto Sans", 10))
    checkbox_border = "#ffffff" if name == "dark" else c["accent"] if name == "cyberpunk" else c["border"]
    check_icon = Path(__file__).with_name(
        "checkbox-check-dark.svg" if name == "cyberpunk" else "checkbox-check.svg").as_posix()
    radius = "2px" if name == "cyberpunk" else "6px"
    app.setStyleSheet("""
        QWidget { background: %(bg)s; color: %(text)s; font-size: 14px; }
        #recorderWindow, QDialog { border: 1px solid %(border)s;
            border-top: 2px solid %(accent)s; }
        QTabWidget::pane { border: 1px solid %(border)s; border-radius: %(radius)s; }
        QTabBar::tab { background: %(surface)s; color: %(muted)s;
            padding: 8px 12px; border-bottom: 2px solid %(border)s; }
        QTabBar::tab:selected { background: %(hover)s; color: %(text)s;
            border-bottom-color: %(accent)s; }
        QTabBar::tab:hover { color: %(text)s; }
        QLabel#heading { font-size: 25px; font-weight: 700; }
        QLabel#section { font-size: 16px; font-weight: 700; }
        QLabel#subtle { color: %(muted)s; }
        QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QListWidget, QTableWidget {
            background: %(surface)s; color: %(text)s; border: 1px solid %(border)s;
            border-radius: %(radius)s; padding: 6px; selection-background-color: %(selected)s;
            selection-color: %(selected_text)s; }
        QPlainTextEdit, QTableWidget { padding: 8px; }
        QComboBox QAbstractItemView { background: %(surface)s; color: %(text)s;
            selection-background-color: %(selected)s; selection-color: %(selected_text)s; }
        QToolButton#updateLink { color: %(accent)s; font-weight: bold; text-decoration: underline;
            border: 1px solid transparent; padding: 2px 4px; }
        QToolButton#updateLink:hover, QToolButton#updateLink:focus { border-color: %(accent)s; }
        QHeaderView::section { background: %(hover)s; color: %(text)s; padding: 6px;
            border: 0; border-bottom: 1px solid %(border)s; }
        QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid %(checkbox_border)s;
            border-radius: %(small_radius)s; background: %(surface)s; }
        QCheckBox::indicator:checked { background: %(accent)s; border-color: %(checkbox_border)s;
            image: url(%(check_icon)s); }
        QCheckBox::indicator:disabled { border-color: %(disabled_text)s; }
        QRadioButton { spacing: 8px; }
        QRadioButton::indicator { width: 14px; height: 14px; border: 2px solid %(muted)s;
            border-radius: 9px; background: %(surface)s; }
        QRadioButton::indicator:checked { border: 5px solid %(accent)s; width: 8px; height: 8px; }
        QRadioButton::indicator:hover, QRadioButton::indicator:focus { border-color: %(text)s; }
        QPushButton { background: %(surface)s; color: %(text)s; border: 1px solid %(border)s;
            border-radius: %(radius)s; padding: 8px 12px; min-height: 19px; }
        QPushButton:hover { background: %(hover)s; }
        QPushButton:checked { background: %(selected)s; color: %(selected_text)s; border-color: %(accent)s; }
        QPushButton:focus { border: 2px solid %(accent)s; padding: 7px 11px; }
        QPushButton#record, QPushButton#primary { background: %(accent)s;
            border-color: %(accent)s; color: %(accent_text)s; font-weight: 700; }
        QPushButton#record:hover, QPushButton#primary:hover { background: %(accent_hover)s; }
        QPushButton:disabled, QPushButton#record:disabled, QPushButton#primary:disabled {
            background: %(disabled)s; color: %(disabled_text)s; border-color: %(border)s; }
        QPushButton#recordActive { background: #b91c1c; border-color: #ef4444;
            color: #ffffff; font-weight: bold; }
        QPushButton#recordActive:hover { background: #a51616; }
        QPushButton#recordActive:disabled { background: #802626; color: #ffffff; }
        QListWidget::item { padding: 5px; border-radius: %(small_radius)s; }
        QListWidget::item:selected, QTableWidget::item:selected {
            background: %(selected)s; color: %(selected_text)s; }
        QProgressBar { background: %(track)s; color: %(text)s; border: 1px solid %(border)s;
            border-radius: %(small_radius)s; text-align: center; }
        QProgressBar::chunk { background: %(accent)s; border-radius: %(small_radius)s; }
        QSlider#playbackSeek, QSlider#cpuThreads { min-height: 28px; }
        QSlider#playbackSeek::groove:horizontal, QSlider#cpuThreads::groove:horizontal { height: 8px; background: %(track)s;
            border: 1px solid %(muted)s; border-radius: 4px; }
        QSlider#playbackSeek::sub-page:horizontal, QSlider#cpuThreads::sub-page:horizontal { background: %(accent)s; border-radius: 4px; }
        QSlider#playbackSeek::handle:horizontal, QSlider#cpuThreads::handle:horizontal { width: 16px; margin: -5px 0;
            background: %(accent)s; border: 1px solid %(text)s; border-radius: 8px; }
        QToolTip { background: %(surface)s; color: %(text)s; border: 1px solid %(border)s; padding: 5px; }
        QScrollBar:vertical { background: %(bg)s; width: 11px; }
        QScrollBar::handle:vertical { background: %(border)s; border-radius: %(small_radius)s; min-height: 25px; }
        QFrame[frameShape="4"] { color: %(border)s; }
        %(cyber_button_style)s
    """ % {**c, "checkbox_border": checkbox_border, "check_icon": check_icon,
           "radius": radius, "small_radius": "0px" if name == "cyberpunk" else "4px",
           "cyber_button_style": "CyberButton, CyberButton#record, CyberButton#recordActive, CyberButton#primary { "
                                  "background: transparent; border: 0; padding: 8px 12px; }"
                                  if name == "cyberpunk" else ""})
