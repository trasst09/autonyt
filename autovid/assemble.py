"""
Combines a background video + narration audio + .ass captions into the final MP4.
"""

import logging
import os
import shutil

import ffmpeg_util

log = logging.getLogger(__name__)


def _check_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Could not find the 'ffmpeg' command on PATH. Install it as a "
            "system package (e.g. `apt install ffmpeg`, `brew install "
            "ffmpeg`, or download from ffmpeg.org) -- `pip install` alone "
            "will not install it."
        )


def _escape_for_filtergraph(path: str) -> str:
    """Escape a filesystem path for safe use inside an ffmpeg -vf filtergraph.

    ffmpeg filtergraph syntax treats ':' , '\\', and "'" specially. This
    matters a lot on Windows, where paths look like 'C:\\Users\\me\\x.ass' --
    the drive-letter colon and backslashes would otherwise break filter
    option parsing. We convert to a forward-slash path and backslash-escape
    the characters the filtergraph parser treats as special.
    """
    p = path.replace("\\", "/")
    p = p.replace("\\", "\\\\")  # no-op after the line above, kept for clarity
    p = p.replace(":", "\\:")
    p = p.replace("'", "\\'")
    return p


def assemble(background_path: str, audio_path: str, ass_path: str, out_path: str,
             overlays=None):
    """Combine background + audio + captions into out_path.

    `overlays`: list of {"image": path, "start"?: sec, "end"?: sec, "pos"?: str,
    "width_frac"?: float}. Each image is scaled to `width_frac` of the frame
    (default CHARACTER_WIDTH_FRAC) and drawn at `pos` (default bottom-center);
    if start/end are given it's only visible in that window (used for dialogue --
    the current speaker shows). Omit for no overlays.
    """
    _check_ffmpeg()

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

    import config

    ass_f = f"ass='{_escape_for_filtergraph(ass_path)}'"
    overlays = [o for o in (overlays or []) if o.get("image") and os.path.exists(o["image"])]

    inputs = ["-i", background_path, "-i", audio_path]
    if overlays:
        bottom_center = f"(W-w)/2:H-h-{config.CHARACTER_MARGIN}"
        steps, prev = [], "0:v"
        for i, ov in enumerate(overlays):
            idx = 2 + i  # inputs 0=bg, 1=audio, then one per overlay image
            inputs += ["-i", ov["image"]]
            ow = int(config.VIDEO_WIDTH * ov.get("width_frac", config.CHARACTER_WIDTH_FRAC))
            pos = ov.get("pos", bottom_center)
            steps.append(f"[{idx}:v]scale={ow}:-1[c{i}]")
            enable = ""
            if ov.get("start") is not None and ov.get("end") is not None:
                enable = f":enable='between(t,{ov['start']},{ov['end']})'"
            steps.append(f"[{prev}][c{i}]overlay={pos}{enable}[v{i}]")
            prev = f"v{i}"
        steps.append(f"[{prev}]{ass_f}[v]")
        vmap = ["-filter_complex", ";".join(steps), "-map", "[v]"]
    else:
        vmap = ["-vf", ass_f, "-map", "0:v:0"]

    def _build(encoder):
        return [
            "ffmpeg", "-y",
            *inputs,
            *vmap,
            "-map", "1:a:0",
            *config.vcodec_args(encoder),
            "-c:a", "aac",
            "-t", str(config.MAX_SECONDS),  # hard cap on short-form length
            "-shortest",
            out_path,
        ]

    log.info("Assembling final video (%s) -> %s", config.VIDEO_ENCODER, out_path)
    ffmpeg_util.run_encode(_build, f"assembling '{out_path}'")

    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError(
            f"ffmpeg reported success but did not produce a non-empty file "
            f"at '{out_path}'."
        )

    return out_path


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    assemble("work/test_bg.mp4", "work/test.wav", "work/test.ass", "output/test_final.mp4")
    print("Wrote output/test_final.mp4")
