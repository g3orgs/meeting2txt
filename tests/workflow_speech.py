"""Deterministic worker-side double. Decode real audio, then return a short transcript."""
import json
import os
import subprocess
import time
from pathlib import Path

from i18n import WorkerMessage


def trace(stage, paths):
    trace_dir = Path(os.environ['M2T_QA_DIR'])
    with (trace_dir / 'calls.jsonl').open('a', encoding='utf-8') as trace_file:
        trace_file.write(json.dumps({'stage': stage, 'files': [str(p) for p in paths]}) + '\n')
    return trace_dir


def wait_for_release(path):
    deadline = time.monotonic() + 10
    while path.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError(f'Test wartet auf {path.name}.')
        time.sleep(.02)


def transcribe(paths, progress, *, preview=None, percent=None):
    fixture = trace('asr', paths)
    progress(WorkerMessage('{track} · Sprache erkennen', track=WorkerMessage('Mikrofon')))
    if percent:
        percent('Spracherkennung', 0)
    for path in paths:
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-map', '0:a:0',
                        '-f', 'null', '-'], check=True)
    segments = [
        {'start': .014, 'end': .511, 'text': 'Prüfung beginnt.', 'speaker': 'Ich' if len(paths)==2 else '',
         'track': 0, 'words': [{'word': 'Prüfung', 'start': .014, 'end': .11},
                               {'word': 'beginnt.', 'start': .13, 'end': .511}]},
        {'start': .578, 'end': 1.22, 'text': 'Übernahme am Freitag.', 'speaker': 'Gespräch' if len(paths)==2 else '',
         'track': len(paths)-1, 'words': [{'word': 'Übernahme', 'start': .578, 'end': .9},
                                         {'word': 'am', 'start': .91, 'end': .95},
                                         {'word': 'Freitag.', 'start': .97, 'end': 1.22}]}
    ]
    if preview:
        for index, segment in enumerate(segments):
            preview(segment)
            if percent:
                percent('Spracherkennung', round((index + 1) / len(segments) * 100))
            wait_for_release(fixture / f'pause_preview_{index}')
    if percent:
        percent('Zeitstempel', 100)
    return segments


def diarize(paths, segments, progress, *, percent=None):
    fixture = trace('diar', paths)
    progress(WorkerMessage('Basistranskript gespeichert. Sprecherzuordnung läuft …'))
    if percent:
        percent('Sprecher erkennen', 45)
    wait_for_release(fixture / 'pause_diar')
    if (fixture/'fail_diar').exists():
        raise RuntimeError('Prüfung: Sprecherzuordnung unterbrochen.')
    return [
        {**part, 'speaker': 'Ich' if part['speaker']=='Ich' else 'Sprecher 1'}
        for part in segments
    ]
