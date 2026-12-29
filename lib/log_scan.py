"""Read many session logs quickly: a few worker processes, and a byte filter for big files.

scan_files() runs one function per file and yields the results in file order, so a caller that
merges them ("first one wins") gets the same answer as a plain loop. A small log set stays in
this process: starting workers costs more than it saves there.

Workers are this file run as a script, spoken to over pipes. They are not multiprocessing's: its
workers import the standard library with the current directory on the path, and these commands
are normally run inside a project, whose signal.py must not be picked up.
Memory: at most MAX_WORKERS workers, each a Python process plus the results of the chunk it is
on; at most 2 * MAX_WORKERS chunks are being read or waiting for their turn in the parent.
Standard library only, Python 3.9+.
"""
import os
import re
import sys

MAX_WORKERS = 8
CHUNK_BYTES = 16 * 1024 * 1024  # files are handed to workers in runs of about this size
CHUNK_FILES = 256
BLOCK_BYTES = 1024 * 1024
EOL_RE = re.compile(r"\r\n|\r|\n")


def matching_lines(f, needles):
    """Yield the text lines of f that contain one of needles (ASCII byte strings).

    f is open in binary mode. The lines are the ones text mode (utf-8, errors="replace") gives,
    without their line ends, but only lines with a hit are cut out and decoded."""
    while True:
        block = f.read(BLOCK_BYTES)
        if not block:
            return
        if not block.endswith(b"\n"):
            block += f.readline()
        hits = [block.find(n) for n in needles]
        while max(hits) >= 0:
            at = min(h for h in hits if h >= 0)
            end = block.find(b"\n", at)
            if end < 0:
                end = len(block)
            yield from _decoded(block[block.rfind(b"\n", 0, at) + 1:end], needles)
            hits = [h if h < 0 or h >= end else block.find(n, end)
                    for h, n in zip(hits, needles)]


def _decoded(raw, needles):
    text = raw.decode("utf-8", "replace")
    if "\r" not in text:
        yield text
        return
    # Text mode also ends a line at "\r"; do the same.
    words = [n.decode("ascii") for n in needles]
    for line in EOL_RE.split(text):
        if any(w in line for w in words):
            yield line


def _cpus():
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # macOS
        return os.cpu_count() or 1


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _chunks(files, sizes):
    """Split files, in order, into runs of about CHUNK_BYTES."""
    out, cur, room = [], [], 0
    for f, n in zip(files, sizes):
        if cur and (room < n or len(cur) >= CHUNK_FILES):
            out.append(cur)
            cur = []
        if not cur:
            room = CHUNK_BYTES
        cur.append(f)
        room -= n
    if cur:
        out.append(cur)
    return out


def scan_files(fn, script, files, args, pool_bytes):
    """Yield fn(path, *args) for every path in files, in that order.

    fn is a top-level function of the file script. Logs under pool_bytes in total, a single file
    or a single CPU are read in this process. So is whatever a worker could not read or finish,
    which means an error in fn is raised here, as in a plain loop."""
    files = list(files)
    sizes = [_size(f) for f in files]
    chunks = _chunks(files, sizes)
    workers = min(MAX_WORKERS, _cpus(), len(chunks))
    if sum(sizes) < pool_bytes or workers < 2 or os.name != "posix" or not sys.executable:
        for f in files:
            yield fn(f, *args)
        return
    for chunk, results in zip(chunks, _pooled(fn.__name__, os.path.realpath(script), chunks, args, workers)):
        if results is not None:
            yield from results
            continue
        for f in chunk:
            yield fn(f, *args)


def _import(*names):
    """Import standard library modules from the standard library's own folders only.

    PYTHONPATH can put the current directory, or a project's, ahead of them."""
    saved = sys.path[:]
    std = os.path.realpath(os.path.dirname(os.__file__))
    sys.path[:] = [p for p in saved if os.path.basename(p) == "lib-dynload" or os.path.realpath(p) == std]
    try:
        import importlib  # not before the line above

        return [importlib.import_module(n) for n in names]
    finally:
        sys.path[:] = saved


def _worker_command(script, func):
    """This file as a script, under the same interpreter flags as this process."""
    f = sys.flags
    flags = [opt for opt, on in (("-I", f.isolated), ("-E", f.ignore_environment), ("-s", f.no_user_site),
                                 ("-S", f.no_site), ("-B", sys.dont_write_bytecode),
                                 ("-P", getattr(f, "safe_path", False))) if on]
    return [sys.executable, *flags, "-X", "utf8=%d" % f.utf8_mode, os.path.realpath(__file__), script, func]


def _pooled(func, script, chunks, args, workers):
    """Yield one result list per chunk, in order; None for a chunk no worker got through."""
    # Here, not on top: a small log set needs none of these.
    try:
        pickle, selectors, subprocess = _import("pickle", "selectors", "subprocess")
    except (ImportError, AttributeError, OSError):  # an unusual Python: go on without workers
        yield from [None] * len(chunks)
        return

    procs, idle, busy, ready, sent = [], [], {}, {}, 0
    sel = selectors.DefaultSelector()
    try:
        for _ in range(workers):
            try:
                # Its own session: Ctrl-C is for this process, which then kills the workers.
                p = subprocess.Popen(_worker_command(script, func), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, start_new_session=True)
            except OSError:
                break  # process limit: go on with the ones we have
            procs.append(p)
            idle.append(p)
            sel.register(p.stdout, selectors.EVENT_READ, p)
        for want in range(len(chunks)):
            while want not in ready:
                while idle and sent < min(len(chunks), want + 2 * workers):
                    p = idle.pop()
                    try:
                        pickle.dump((chunks[sent], args), p.stdin)
                        p.stdin.flush()
                    except OSError:  # it died while idle
                        sel.unregister(p.stdout)
                        continue
                    busy[p] = sent
                    sent += 1
                if not busy:  # no worker left
                    sent = max(sent, want + 1)
                    break
                for key, _ in sel.select():
                    p = key.data
                    at = busy.pop(p, None)
                    try:
                        results = pickle.load(p.stdout)
                    except Exception:  # it died: end of file, or half a message
                        results = None
                        sel.unregister(p.stdout)
                        if p in idle:
                            idle.remove(p)
                    else:
                        idle.append(p)
                    if at is not None:
                        ready[at] = results
            yield ready.pop(want, None)
    finally:
        sel.close()
        for p in procs:
            p.kill()  # workers only read, so there is nothing to finish
        for p in procs:
            p.wait()
            p.stdout.close()
            try:
                p.stdin.close()
            except OSError:
                pass


def _worker(script, func):
    """Answer each (files, args) on stdin with a pickled [fn(file, *args), ...], or None on an error.

    Ends when the parent closes the pipe or dies."""
    pickle, importlib_util = _import("pickle", "importlib.util")
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # a stray print must not land between the answers
    spec = importlib_util.spec_from_file_location("log_scan_worker", script)  # by path: skill-usage.py
    mod = importlib_util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, func)
    while True:
        try:
            files, args = pickle.load(sys.stdin.buffer)
        except EOFError:
            return
        try:
            answer = pickle.dumps([fn(f, *args) for f in files])
        except Exception:
            answer = pickle.dumps(None)  # the parent reads these files itself and meets the error there
        try:
            out.write(answer)
            out.flush()
        except OSError:
            os._exit(0)  # the parent is gone


if __name__ == "__main__":
    _worker(*sys.argv[1:])
