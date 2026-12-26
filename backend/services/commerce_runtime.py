"""Own and supervise an isolated scraper process with bounded shutdown."""
from logging.handlers import RotatingFileHandler
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


BACKEND = Path(__file__).resolve().parents[1]


def terminate_tree(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=10)


def log_reader(process, filename):
    logger = logging.Logger('commerce-child-' + filename.stem)
    handler = RotatingFileHandler(filename, maxBytes=2 * 1024 * 1024, backupCount=2, encoding='utf-8')
    logger.addHandler(handler)
    secrets = [v for k, v in os.environ.items() if len(v) > 3 and any(s in k for s in ('PASSWORD', 'SECRET', 'TOKEN'))]
    try:
        for line in iter(lambda: process.stdout.readline(8192), ''):
            line = line[:8192].rstrip()
            for secret in secrets:
                line = line.replace(secret, '[redacted]')
            logger.info('%s', line)
    finally:
        handler.close()
        process.stdout.close()


def supervise(run, owner, store, settings, *, popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic):
    """Tests inject an owned synthetic process; no scraper is launched by import."""
    run_id = run['run_id']
    runtime_limit = max(60, min(int(settings.get('HBD_COMMERCE_RUNTIME_SECONDS', 7200)), 21600))
    idle_limit = max(60, min(int(settings.get('HBD_COMMERCE_IDLE_SECONDS', 900)), runtime_limit))
    grace = max(5, min(int(settings.get('HBD_COMMERCE_STOP_GRACE_SECONDS', 30)), 120))
    directory = Path(settings.get('HBD_COMMERCE_LOG_DIR') or BACKEND / 'logs' / 'commerce')
    directory.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment.update(HBD_COMMERCE_RUN_OWNER=owner, PYTHONUNBUFFERED='1', PYTHONUTF8='1')
    command = [sys.executable, '-u', '-m', 'services.commerce_child', '--run-id', run_id]
    options = dict(cwd=BACKEND, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   text=True, encoding='utf-8', errors='replace', bufsize=1)
    if os.name == 'nt':
        options['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options['start_new_session'] = True
    process = None
    started, stopping_at, stop_reason, last_heartbeat = clock(), None, None, -10.0
    try:
        process = popen(command, **options)
        reader = threading.Thread(target=log_reader, args=(process, directory / (run_id + '.log')), daemon=True)
        reader.start()
        while process.poll() is None:
            elapsed = clock() - started
            record = store.run(run_id)
            if record is None:
                stop_reason = 'Run state was lost; execution stopped'
                break
            if clock() - last_heartbeat >= 5:
                record = store.heartbeat(run_id, owner)
                last_heartbeat = clock()
                if record is None:
                    stop_reason = 'Worker ownership was lost; execution stopped'
                    break
            activity_age = store.clock() - record.get('activity_epoch', record.get('heartbeat_epoch', store.clock()))
            if record['stop_requested'] or elapsed >= runtime_limit or activity_age >= idle_limit:
                if stopping_at is None:
                    stopping_at = clock()
                    stop_reason = ('Stopped by an administrator' if record['stop_requested']
                        else 'Runtime limit reached' if elapsed >= runtime_limit else 'No scraping progress within the inactivity limit')
                    store.mutate(run_id, lambda r: r.update(stop_requested=True, status='STOPPING', reason=stop_reason), owner=owner)
                if clock() - stopping_at >= grace:
                    break
            sleep(1)
        if process.poll() is None:
            terminate_tree(process)
        reader.join(timeout=3)
        current = store.run(run_id) or {}
        if stop_reason:
            state = 'TIMED_OUT' if ('limit' in stop_reason) else 'STOPPED' if 'administrator' in stop_reason else 'INTERRUPTED'
            return state, stop_reason
        if current.get('child_result'):
            outcome = current['child_result']
            return outcome['status'], outcome.get('reason')
        return 'FAILED', 'Scraper process exited without a verified completion result'
    except Exception:
        return 'FAILED', 'Scraper supervisor failed; inspect the restricted operator log'
    finally:
        if process is not None and process.poll() is None:
            try:
                terminate_tree(process)
            except Exception:
                # Do not release ownership while the child could still write.
                logging.getLogger(__name__).critical('Scraper process tree did not confirm shutdown for run %s', run_id)
                raise RuntimeError('Scraper process shutdown could not be confirmed') from None
