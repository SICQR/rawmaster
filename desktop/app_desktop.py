#!/usr/bin/env python3
"""
RAWMASTER Desktop — Custom web UI powered by Stitch designs.
Serves at http://localhost:7860

Run: python desktop/app_desktop.py
"""

import json
import os
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
from flask import Flask, render_template, request, jsonify, send_file

# Add parent dir for rawmaster imports
sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.setdefault("RAWMASTER_SKIP_LICENSE", "1")

from rawmaster import (
    detect_info, detect_chords, remaster, remaster_with_reference,
    separate_stems, extract_midi, change_speed_pitch,
    convert_output_format, SUPPORTED_FORMATS,
)

app = Flask(__name__, template_folder="templates", static_folder="static")

# In-memory job tracking
jobs = {}

# Finished tracks are kept here, and the Library tab lists this folder
OUTPUT_ROOT = Path(os.environ.get("RAWMASTER_OUTPUT_DIR", str(Path.home() / "rawmaster_output")))


def new_track_dir(stem):
    """A fresh folder for this track, so an earlier result is never overwritten."""
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = OUTPUT_ROOT / (stem if n == 1 else f"{stem} ({n})")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            n += 1


def measure(path, bars=80):
    """Real left/right peak in dBFS, plus a small waveform outline for the display."""
    audio, _ = sf.read(str(path), dtype="float32", always_2d=True)
    peak = np.abs(audio).max(axis=0)
    db = [round(float(20 * np.log10(max(p, 1e-6))), 1) for p in peak]
    mono = np.abs(audio).max(axis=1)
    wave = [round(float(c.max()), 3) if len(c) else 0.0 for c in np.array_split(mono, bars)]
    return [db[0], db[-1]], wave


@app.route("/")
def index():
    return render_template("app.html")


@app.route("/library")
def library():
    return render_template("desktop_app_library.html")


@app.route("/export")
def export_wizard():
    return render_template("export_wizard.html")


@app.route("/api/upload", methods=["POST"])
def upload():
    """Upload an audio file and start processing."""
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "Empty filename"}), 400

    # Save to temp
    tmp_dir = Path(tempfile.mkdtemp(prefix="rawmaster_desktop_"))
    filename = Path(file.filename.replace("\\", "/")).name
    if Path(filename).suffix.lower() not in SUPPORTED_FORMATS:
        return jsonify({"error": f"{filename} is not a supported audio file"}), 400
    audio_path = tmp_dir / filename
    file.save(str(audio_path))

    # Optional reference track to match
    reference_path = None
    ref = request.files.get("reference")
    if ref and ref.filename:
        ref_dir = tmp_dir / "reference"
        ref_dir.mkdir()
        ref_name = Path(ref.filename.replace("\\", "/")).name
        if Path(ref_name).suffix.lower() not in SUPPORTED_FORMATS:
            return jsonify({"error": f"{ref_name} is not a supported audio file"}), 400
        reference_path = ref_dir / ref_name
        ref.save(str(reference_path))

    job_id = str(int(time.time() * 1000))
    jobs[job_id] = {
        "status": "uploaded",
        "audio_path": str(audio_path),
        "tmp_dir": str(tmp_dir),
        "reference_path": str(reference_path) if reference_path else None,
        "filename": filename,
        "progress": 0,
        "steps": [],
        "results": {},
    }

    return jsonify({"job_id": job_id, "filename": filename})


@app.route("/api/process", methods=["POST"])
def process():
    """Start processing a job. Runs in background thread."""
    data = request.json or {}
    job_id = data.get("job_id")
    if not job_id or job_id not in jobs:
        return jsonify({"error": "Invalid job_id"}), 400

    job = jobs[job_id]
    config = {
        "stems": data.get("stems", 4),
        "quality": data.get("quality", "good"),
        "midi": data.get("midi", True),
        "chords": data.get("chords", True),
        "speed": data.get("speed"),
        "pitch": data.get("pitch"),
        "format": data.get("format", "wav24"),
        "bpm_filename": data.get("bpm_filename", False),
    }

    def run_pipeline():
        try:
            audio_path = Path(job["audio_path"])
            output_dir = new_track_dir(audio_path.stem)
            job["output_dir"] = str(output_dir)

            # Step 1: BPM + Key
            job["status"] = "detecting"
            job["steps"].append({"name": "BPM + Key", "status": "running"})
            job["progress"] = 10
            info = detect_info(audio_path, output_dir)
            job["results"]["info"] = info
            job["steps"][-1]["status"] = "done"

            # Step 2: Chords
            if config["chords"]:
                job["steps"].append({"name": "Chords", "status": "running"})
                job["progress"] = 20
                chords = detect_chords(audio_path, output_dir, bpm=info.get("bpm", 120))
                job["results"]["chords"] = [(float(t), c) for t, c in chords[:12]]
                job["steps"][-1]["status"] = "done"

            # Step 3: Remaster
            job["status"] = "mastering"
            reference = job.get("reference_path")
            job["steps"].append({"name": "Remaster to reference" if reference else "Remaster",
                                 "status": "running"})
            job["progress"] = 30
            if reference:
                remaster_path = remaster_with_reference(audio_path, Path(reference), output_dir)
            else:
                remaster_path = remaster(audio_path, output_dir)
            job["results"]["peaks"], job["results"]["waveform"] = measure(remaster_path)
            job["results"]["remaster"] = str(remaster_path)
            job["steps"][-1]["status"] = "done"

            # Step 4: Speed/Pitch
            if config.get("speed") or config.get("pitch"):
                job["steps"].append({"name": "Speed/Pitch", "status": "running"})
                job["progress"] = 40
                sp = config.get("speed")
                pt = config.get("pitch")
                speed_path = change_speed_pitch(
                    remaster_path, output_dir,
                    speed=float(sp) if sp else None,
                    pitch_semitones=float(pt) if pt else None)
                job["results"]["speed"] = str(speed_path)
                job["steps"][-1]["status"] = "done"

            # Step 5: Stems
            stems_str = str(config["stems"])
            if stems_str and stems_str != "0":
                job["status"] = "separating"
                job["steps"].append({"name": "Stem Separation", "status": "running"})
                job["progress"] = 50

                max_stems = (stems_str.lower() == "max")
                six_stem = (stems_str == "6") or max_stems
                stem_paths = separate_stems(
                    audio_path, output_dir,
                    six_stem=six_stem,
                    quality=config["quality"],
                    max_stems=max_stems,
                )
                job["results"]["stems"] = {k: str(v) for k, v in stem_paths.items()}
                job["steps"][-1]["status"] = "done"
                job["progress"] = 85

                # Step 6: MIDI
                if config["midi"]:
                    job["steps"].append({"name": "MIDI", "status": "running"})
                    job["progress"] = 90
                    # The master and stems are already finished, so a MIDI problem must not lose them
                    try:
                        extract_midi(stem_paths, output_dir, midi_all=False)
                        job["results"]["midi"] = [str(f) for f in (output_dir / "midi").glob("*.mid")]
                        job["steps"][-1]["status"] = "done"
                    except Exception as e:
                        job["steps"][-1].update(name=f"MIDI skipped: {e}", status="failed")

            # Step 7: Format conversion
            if config["format"] != "wav24" or config["bpm_filename"]:
                job["steps"].append({"name": "Export", "status": "running"})
                converted = convert_output_format(output_dir, fmt=config["format"],
                                                  bpm_filename=config["bpm_filename"], info=info)
                new = {str(k): str(v) for k, v in converted.items()}
                res = job["results"]
                for key in ("remaster", "speed"):
                    if key in res:
                        res[key] = new.get(res[key], res[key])
                if "stems" in res:
                    res["stems"] = {k: new.get(v, v) for k, v in res["stems"].items()}
                job["steps"][-1]["status"] = "done"

            job["status"] = "done"
            job["progress"] = 100

        except Exception as e:
            job["status"] = "error"
            job["error"] = str(e)
            import traceback
            traceback.print_exc()

    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()

    return jsonify({"status": "processing", "job_id": job_id})


@app.route("/api/status/<job_id>")
def status(job_id):
    """Poll job status."""
    if job_id not in jobs:
        return jsonify({"error": "Unknown job"}), 404
    job = jobs[job_id]
    return jsonify({
        "status": job["status"],
        "progress": job["progress"],
        "steps": job["steps"],
        "results": job.get("results", {}),
        "error": job.get("error"),
        "filename": job.get("filename"),
    })


@app.route("/api/download/<job_id>/<asset>")
def download(job_id, asset):
    """Download a processed asset."""
    if job_id not in jobs:
        return jsonify({"error": "Unknown job"}), 404

    job = jobs[job_id]
    tmp_dir = Path(job["tmp_dir"])
    output_dir = Path(job.get("output_dir", tmp_dir))

    if asset in ("remaster", "speed"):
        path = job["results"].get(asset)
        if path and Path(path).exists():
            return send_file(path, as_attachment=True)

    elif asset == "stems":
        stems_dir = output_dir / "stems"
        if stems_dir.exists():
            zip_path = tmp_dir / "stems.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(stems_dir.iterdir()):
                    if f.suffix in (".wav", ".aiff", ".mp3"):
                        zf.write(f, f.name)
            return send_file(str(zip_path), as_attachment=True,
                             download_name="stems.zip")

    elif asset == "midi":
        midi_dir = output_dir / "midi"
        if midi_dir.exists():
            zip_path = tmp_dir / "midi.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in midi_dir.glob("*.mid"):
                    zf.write(f, f.name)
            return send_file(str(zip_path), as_attachment=True,
                             download_name="midi.zip")

    return jsonify({"error": "Asset not found"}), 404


@app.route("/api/library")
def library_data():
    """Scan rawmaster_output directories for processed tracks."""
    search_dirs = [OUTPUT_ROOT]

    tracks = []
    for search_dir in search_dirs:
        if not search_dir.exists():
            continue
        for track_dir in sorted(search_dir.iterdir()):
            if not track_dir.is_dir():
                continue
            track = {
                "name": track_dir.name,
                "path": str(track_dir),
                "has_stems": (track_dir / "stems").exists(),
                "has_midi": (track_dir / "midi").exists(),
                "has_remaster": any(track_dir.glob("*_RAWMASTER*")),
            }
            # Read info.txt if available
            info_file = track_dir / "info.txt"
            if info_file.exists():
                for line in info_file.read_text().splitlines():
                    if line.startswith("BPM:"):
                        track["bpm"] = line.split(":", 1)[1].strip()
                    elif line.startswith("Key:"):
                        track["key"] = line.split(":", 1)[1].strip()
            # Read chords if available
            chord_file = track_dir / "chords.txt"
            track["has_chords"] = chord_file.exists()

            tracks.append(track)

    return jsonify({"tracks": tracks})


if __name__ == "__main__":
    print("\n  RAWMASTER Desktop")
    print("  http://localhost:7860\n")
    threading.Timer(1.5, webbrowser.open, ["http://localhost:7860"]).start()
    app.run(host="127.0.0.1", port=7860, debug=False)
