#!/usr/bin/env python3

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime

shutdown_event = threading.Event()
active_recordings: dict[str, subprocess.Popen] = {}
active_lock = threading.Lock()


def request_shutdown(signum, _frame):
    """Called on SIGTERM / SIGINT - ask every recording to finish cleanly."""
    name = signal.Signals(signum).name
    print(f"\n🛑 received {name}, shutting down gracefully …")
    shutdown_event.set()

    with active_lock:
        for username, proc in active_recordings.items():
            if proc is not None and proc.poll() is None:
                print(f"[{username}] sending SIGINT to streamlink (pid {proc.pid})")
                try:
                    proc.send_signal(signal.SIGINT)
                except OSError:
                    pass


def sanitize(text: str, max_len: int = 50) -> str:
    """Strip characters that are invalid in filenames and collapse whitespace."""
    if not text:
        return ""
    text = re.sub(r'[<>:"/\\|?*\'`]', "", text)
    text = re.sub(r"[-\s]+", "_", text).strip("_")
    return text[:max_len]


def stream_info(username: str) -> dict | None:
    """Return stream metadata if *username* is live, else None."""
    if shutdown_event.is_set():
        return None
    try:
        result = subprocess.run(
            ["streamlink", "--json", f"https://www.twitch.tv/{username}"],
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(f"[{username}] check failed: {exc}")
        return None

    if result.returncode != 0:
        return None

    try:
        data = json.loads(result.stdout)
        meta = data.get("metadata", {})
        return {
            "title": sanitize(meta.get("title", "")),
            "category": sanitize(meta.get("category", "")),
        }
    except (json.JSONDecodeError, KeyError):
        return {}


def build_filename(username: str, info: dict) -> str:
    """Build a descriptive .mp4 filename from stream metadata."""
    ts = datetime.now().strftime("%d_%m_%y-%H_%M")
    parts = [username]
    if info.get("category"):
        parts.append(info["category"])
    if info.get("title"):
        parts.append(info["title"])
    parts.append(ts)
    name = "_".join(parts) + ".mp4"
    if len(name) > 200:
        name = f"{username}_{ts}.mp4"
    return name


def record(username: str, output_dir: str):
    """Record a single live stream to *output_dir*/<username>/."""
    info = stream_info(username)
    if info is None:
        with active_lock:
            active_recordings.pop(username, None)
        return

    streamer_dir = os.path.join(output_dir, username)
    os.makedirs(streamer_dir, exist_ok=True)

    filename = build_filename(username, info)
    filepath = os.path.join(streamer_dir, filename)
    start = datetime.now()

    print(f"[{username}] 🎬 recording → {filepath}")

    cmd = [
        "streamlink",
        f"https://www.twitch.tv/{username}",
        "720p,best",
        "--output",
        filepath,
    ]

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
        )

        with active_lock:
            active_recordings[username] = proc

        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            if any(k in line.lower() for k in ("error", "critical")):
                print(f"[{username}] ❌ {line}")
            elif "warning" in line.lower():
                print(f"[{username}] ⚠️  {line}")

        proc.wait()
    except Exception as exc:
        print(f"[{username}] error: {exc}")
    finally:
        with active_lock:
            active_recordings.pop(username, None)

    if os.path.exists(filepath):
        size_mb = os.path.getsize(filepath) / (1024 * 1024)
        elapsed = str(datetime.now() - start).split(".")[0]
        print(f"[{username}] ✅ done — {size_mb:.1f} MB, {elapsed}")
    else:
        print(f"[{username}] ⚠️  no output file")


def main():
    # register signal handlers before anything else
    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)

    output_dir = os.environ.get("OUTPUT_DIR", "/recordings")
    streamers = [
        s.strip() for s in os.environ.get("STREAMERS", "").split(";") if s.strip()
    ]
    delay = int(os.environ.get("DELAY", "30"))

    if not streamers:
        sys.exit(
            "STREAMERS env var is empty — set it to a ;-separated list of Twitch usernames."
        )

    os.makedirs(output_dir, exist_ok=True)
    print(f"Watching {len(streamers)} streamer(s): {', '.join(streamers)}")
    print(f"Output dir: {output_dir}  |  Poll interval: {delay}s")

    threads: list[threading.Thread] = []

    try:
        while not shutdown_event.is_set():
            for username in streamers:
                if shutdown_event.is_set():
                    break

                with active_lock:
                    already_recording = username in active_recordings

                if already_recording:
                    continue

                if stream_info(username) is not None:
                    print(f"[{username}] is live!")
                    # pre-register so the next loop iteration won't double-start
                    with active_lock:
                        active_recordings[username] = None
                    t = threading.Thread(
                        target=record,
                        args=(username, output_dir),
                        daemon=False,
                    )
                    t.start()
                    threads.append(t)

                time.sleep(0.5)

            # interruptible sleep - wakes immediately on shutdown
            shutdown_event.wait(timeout=delay)

    except KeyboardInterrupt:
        request_shutdown(signal.SIGINT, None)

    # wait for every recording thread to finish (streamlink finalizes the mp4)
    alive = [t for t in threads if t.is_alive()]
    if alive:
        print(f"⏳ waiting for {len(alive)} recording(s) to finalize …")
        for t in alive:
            t.join(timeout=30)

    print("👋 all done")


if __name__ == "__main__":
    main()
