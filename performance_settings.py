"""Global CPU settings and an explicitly requested, cancellable CPU test."""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QProgressBar, QSlider, QSpinBox, QVBoxLayout, QWidget

from cpu_benchmark import cpu_identity, valid_result
from cpu_limits import configured_threads, suggested_threads
from cyber_button import CyberButton
from i18n import tr


class PerformanceSettings(QWidget):
    def __init__(self, settings, parent=None, *, can_benchmark=lambda: True):
        super().__init__(parent)
        self.settings = settings
        self.can_benchmark = can_benchmark
        self.identity = cpu_identity()
        self.total = max(1, len(self.identity["cpus"]))
        self.result = None
        try:
            saved = json.loads(settings.value("performance/benchmark", "null", type=str))
            if valid_result(saved, self.identity):
                self.result = saved
        except (ValueError, TypeError):
            pass
        self.benchmark_process = None
        self.pending_result = None
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.setInterval(15000)
        self.timeout.timeout.connect(self.timed_out)
        if app := QApplication.instance():
            app.aboutToQuit.connect(self.stop_benchmark)
        layout = QVBoxLayout(self)
        title = QLabel(tr("CPU-Threads für lokale Transkription"))
        title.setWordWrap(True)
        layout.addWidget(title)
        detected = QLabel(tr("Verfügbar: {total} logische CPU-Threads", total=self.total))
        detected.setWordWrap(True)
        layout.addWidget(detected)
        row = QHBoxLayout()
        self.threads_slider = QSlider(Qt.Orientation.Horizontal)
        self.threads_slider.setObjectName("cpuThreads")
        self.threads_slider.setRange(1, self.total)
        self.threads_slider.setAccessibleName(tr("CPU-Threads für die Transkription"))
        self.threads_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.threads_slider.setTickInterval(max(1, self.total // 8))
        self.threads_value = QSpinBox()
        self.threads_value.setRange(1, self.total)
        self.threads_value.setAccessibleName(tr("CPU-Threads für die Transkription"))
        self.threads_slider.valueChanged.connect(self.threads_value.setValue)
        self.threads_value.valueChanged.connect(self.threads_slider.setValue)
        self.threads_value.setValue(configured_threads(settings))
        row.addWidget(self.threads_slider, 1)
        row.addWidget(self.threads_value)
        layout.addLayout(row)
        self.reserve = QLabel()
        self.reserve.setWordWrap(True)
        layout.addWidget(self.reserve)
        self.threads_value.valueChanged.connect(self.show_reserve)
        self.show_reserve()
        hint = QLabel(tr("Gilt für neue manuelle und automatische Aufträge. Laufende Aufträge behalten ihre Threadzahl. Cloud-Modelle werden auf dem Server ausgeführt."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.suggestion = QLabel()
        self.suggestion.setWordWrap(True)
        layout.addWidget(self.suggestion)
        self.use_recommendation = CyberButton(tr("Vorschlag übernehmen"))
        self.use_recommendation.clicked.connect(lambda: self.threads_value.setValue(self.recommendation()))
        layout.addWidget(self.use_recommendation)
        self.benchmark_button = CyberButton(tr("Kurzen CPU-Test starten"))
        self.benchmark_button.clicked.connect(self.toggle_benchmark)
        layout.addWidget(self.benchmark_button)
        hint = QLabel(tr("Der lokale CPU-Test dauert etwa 5 Sekunden und lässt rund ein Viertel der Threads frei. Er vergleicht mehrere Threadzahlen und empfiehlt die kleinste mit nahezu voller gemessener Leistung. Die Empfehlung ist ein Richtwert; Sprachmodelle und andere Programme können sich anders verhalten."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.show_suggestion()
        layout.addStretch()

    def recommendation(self):
        return self.result["recommended"] if self.result else suggested_threads(self.total)

    def show_reserve(self, *_):
        count = self.threads_value.value()
        text = (tr("Alle {total} Threads gewählt: keine CPU-Reserve für andere Programme.", total=self.total)
                if count == self.total else tr("{count} von {total} Threads; {reserve} logische CPUs bleiben außerhalb des Auftrags.",
                                             count=count, total=self.total, reserve=self.total-count))
        self.reserve.setText(text)

    def show_suggestion(self):
        source = tr("CPU-Test") if self.result else tr("Vorgabe mit CPU-Reserve")
        self.suggestion.setText(tr("Vorschlag: {threads} Threads · {source}", threads=self.recommendation(), source=source))

    def toggle_benchmark(self):
        if self.benchmark_process is not None:
            self.stop_benchmark()
            self.status.setText(tr("CPU-Test abgebrochen. Die Auswahl bleibt erhalten."))
            return
        if not self.can_benchmark():
            self.status.setText(tr("Den CPU-Test bitte nach Ende der Aufnahme oder Verarbeitung starten."))
            return
        process = QProcess(self)
        self.benchmark_process = process
        self.pending_result = None
        environment = QProcessEnvironment.systemEnvironment()
        for key in ("OPENAI_API_KEY", "MEETING2TXT_SERVER_API_KEY", "MEETING2TXT_TEXT_SERVER_API_KEY", "MEETING2TXT_WORKER_API_KEY"):
            environment.remove(key)
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(lambda: self.read_events(process))
        process.finished.connect(lambda code, *_: self.finished_benchmark(process, code))
        process.errorOccurred.connect(lambda error: self.finished_benchmark(process, -1)
                                      if error == QProcess.ProcessError.FailedToStart else None)
        self.benchmark_button.setText(tr("CPU-Test abbrechen"))
        self.use_recommendation.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.status.setText(tr("CPU-Test startet …"))
        self.timeout.start()
        process.start(sys.executable, ["-u", str(Path(__file__).with_name("cpu_benchmark.py"))])

    def read_events(self, process):
        if process is not self.benchmark_process:
            return
        while process.canReadLine():
            try:
                event = json.loads(bytes(process.readLine()))
                if event["event"] == "progress":
                    self.progress.setValue(max(0, min(100, int(event["percent"]))))
                    self.status.setText(tr("Teste {threads} CPU-Threads …", threads=event["threads"]))
                elif event["event"] == "result":
                    self.pending_result = event
            except (ValueError, TypeError, KeyError):
                pass

    def finished_benchmark(self, process, code):
        if process is not self.benchmark_process:
            return
        self.read_events(process)
        self.benchmark_process = None
        self.timeout.stop()
        detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()[-400:] if process.isOpen() else process.errorString()
        process.deleteLater()
        self.benchmark_button.setText(tr("Kurzen CPU-Test starten"))
        self.use_recommendation.setEnabled(True)
        if not code and valid_result(self.pending_result, self.identity):
            self.result = self.pending_result
            self.show_suggestion()
            self.progress.setValue(100)
            self.status.setText(tr("CPU-Test abgeschlossen. Der Vorschlag wird erst mit „Vorschlag übernehmen“ ausgewählt und mit „Speichern“ dauerhaft übernommen."))
        else:
            self.progress.hide()
            self.status.setText(tr("CPU-Test fehlgeschlagen. {detail}", detail=detail or tr("Kein gültiges Testergebnis.")))

    def stop_benchmark(self, *_):
        process, self.benchmark_process = self.benchmark_process, None
        self.timeout.stop()
        if process:
            process.kill()
            process.waitForFinished(1000)
            process.deleteLater()
        self.benchmark_button.setText(tr("Kurzen CPU-Test starten"))
        self.use_recommendation.setEnabled(True)
        self.progress.hide()

    def timed_out(self):
        self.stop_benchmark()
        self.status.setText(tr("Zeitlimit beim CPU-Test überschritten. Bitte später erneut versuchen."))

    def save(self):
        self.stop_benchmark()
        self.settings.setValue("transcript/threads", self.threads_value.value())
        if self.result:
            self.settings.setValue("performance/benchmark", json.dumps(self.result))
