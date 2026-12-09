"""Hold a temporary Linux sleep inhibitor without changing power preferences."""
import shutil
import sys

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, Signal

from i18n import tr

READY = b"meeting2txt-inhibitor-ready"
HOLD = "import sys; print('meeting2txt-inhibitor-ready', flush=True); sys.stdin.buffer.read()"


class SleepInhibitor(QObject):
    ready = Signal()
    changed = Signal()
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.active = False
        self.requested = False
        self.stopping = False
        self.error = ""
        self.startup_timer = QTimer(self)
        self.startup_timer.setSingleShot(True)
        self.startup_timer.setInterval(3000)
        self.startup_timer.timeout.connect(self.timed_out)
        if app := QCoreApplication.instance():
            app.aboutToQuit.connect(self.shutdown)

    def start(self):
        self.requested = True
        self.error = ""
        if self.process is not None:
            if self.active and not self.stopping:
                self.ready.emit()
            return
        command = shutil.which("systemd-inhibit") if sys.platform == "linux" else None
        if command is None:
            self.failure(tr("systemd-inhibit ist nicht verfügbar. Der Standby-Schutz konnte nicht aktiviert werden."))
            return
        process = QProcess(self)
        self.process = process
        self.stopping = False
        environment = QProcessEnvironment.systemEnvironment()
        for key in ("OPENAI_API_KEY", "MEETING2TXT_SERVER_API_KEY", "MEETING2TXT_TEXT_SERVER_API_KEY",
                    "MEETING2TXT_WORKER_API_KEY"):
            environment.remove(key)
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(lambda: self.read_ready(process))
        process.finished.connect(lambda *_: self.finished(process))
        process.errorOccurred.connect(lambda error: self.finished(process)
                                      if error == QProcess.ProcessError.FailedToStart else None)
        self.startup_timer.start()
        self.changed.emit()
        process.start(command, ["--what=sleep:idle", "--mode=block", "--who=meeting2txt", "--no-ask-password",
                                "--why=" + tr("Transkription läuft"), "--", sys.executable, "-I", "-u", "-c", HOLD])

    def read_ready(self, process):
        if process is not self.process or self.stopping:
            return
        while process.canReadLine():
            if bytes(process.readLine()).strip() == READY and not self.active:
                # The child is only launched after systemd-inhibit acquired its lock.
                self.startup_timer.stop()
                self.active = True
                self.changed.emit()
                self.ready.emit()

    def failure(self, message):
        self.requested = False
        self.active = False
        self.error = message
        self.changed.emit()
        self.failed.emit(message)

    def finished(self, process):
        if process is not self.process:
            return
        self.startup_timer.stop()
        message = (bytes(process.readAllStandardError()).decode("utf-8", errors="replace").strip()[-600:]
                   if process.isOpen() else "")
        self.process = None
        self.active = False
        stopping, self.stopping = self.stopping, False
        process.deleteLater()
        if self.requested and stopping:
            self.start()
        elif self.requested:
            self.failure(message or tr("Der Standby-Schutz konnte nicht gehalten werden."))
        else:
            self.changed.emit()

    def timed_out(self):
        self.stop()
        self.failure(tr("Zeitlimit beim Aktivieren des Standby-Schutzes überschritten."))

    def stop(self):
        self.requested = False
        self.startup_timer.stop()
        self.active = False
        if process := self.process:
            self.stopping = True
            # EOF ends the helper and lets systemd-inhibit release its lock.
            # The pipe also closes automatically if the application crashes.
            process.closeWriteChannel()
            QTimer.singleShot(500, self, lambda: process.terminate() if self.process is process and self.stopping else None)
            QTimer.singleShot(1000, self, lambda: process.kill() if self.process is process and self.stopping else None)
        self.changed.emit()

    def shutdown(self, *_):
        self.stop()
        if (process := self.process) is not None and not process.waitForFinished(800):
            process.kill()
            process.waitForFinished(500)
