"""Supported recording formats and their global quality choices."""
FORMATS = {
    "opus": {"24 kbit/s": ["-c:a", "libopus", "-b:a", "24k"],
             "32 kbit/s": ["-c:a", "libopus", "-b:a", "32k"],
             "48 kbit/s": ["-c:a", "libopus", "-b:a", "48k"]},
    "flac": {"Schnell": ["-c:a", "flac", "-compression_level", "0"],
             "Standard": ["-c:a", "flac", "-compression_level", "5"],
             "Kompakt": ["-c:a", "flac", "-compression_level", "8"]},
    "mp3": {"64 kbit/s": ["-c:a", "libmp3lame", "-b:a", "64k"],
            "96 kbit/s": ["-c:a", "libmp3lame", "-b:a", "96k"],
            "128 kbit/s": ["-c:a", "libmp3lame", "-b:a", "128k"]},
    "ogg": {"48 kbit/s": ["-c:a", "libvorbis", "-b:a", "48k"],
            "64 kbit/s": ["-c:a", "libvorbis", "-b:a", "64k"],
            "96 kbit/s": ["-c:a", "libvorbis", "-b:a", "96k"]},
}
DEFAULT_QUALITY = {"opus": "32 kbit/s", "flac": "Standard",
                   "mp3": "96 kbit/s", "ogg": "64 kbit/s"}


def selected_format(settings):
    fmt = settings.value("audio/format", "opus")
    return fmt if fmt in FORMATS else "opus"


def selected_quality(settings, fmt):
    quality = settings.value("audio/quality/" + fmt)
    return quality if quality in FORMATS[fmt] else DEFAULT_QUALITY[fmt]
