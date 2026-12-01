"""CPU limits shared by the transcription dialog and worker."""
import os


def available_cpus():
    if hasattr(os, "sched_getaffinity"):
        return sorted(os.sched_getaffinity(0))
    return list(range(os.cpu_count() or 1))


def max_transcription_threads():
    return max(1, len(available_cpus()) - 1)


def speech_threads():
    available = len(available_cpus())
    return max(1, min(available, int(os.environ.get("MEETING2TXT_WORKER_THREADS", min(4, available)))))


def limit_transcription(requested):
    cpus = available_cpus()
    threads = max(1, min(requested, max(1, len(cpus) - 1)))
    os.nice(10)
    if hasattr(os, "sched_setaffinity") and threads < len(cpus):
        os.sched_setaffinity(0, cpus[:threads])
    for name in ("MEETING2TXT_WORKER_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                 "OPENBLAS_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[name] = str(threads)
