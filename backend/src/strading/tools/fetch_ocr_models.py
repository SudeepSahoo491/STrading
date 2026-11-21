"""Bake the PP-OCRv6 Medium models into the media image (build time only).

    python -m strading.tools.fetch_ocr_models /app/ocr-models

PaddleOCR downloads the two named models from its official source into its cache; they are
copied to the target directory and checked against the pinned SHA-256 values in
``strading.media.ocr``. Any difference fails the build, so the image never carries another model
and the running service never downloads one.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from strading.media.ocr import (
    DETECTION_MODEL,
    MODEL_SHA256,
    RECOGNITION_MODEL,
    verify_model_dir,
)


def fetch(target: Path) -> None:
    from paddleocr import PaddleOCR  # noqa: PLC0415 - build-time dependency

    PaddleOCR(  # constructing the pipeline downloads exactly these two models
        text_detection_model_name=DETECTION_MODEL,
        text_recognition_model_name=RECOGNITION_MODEL,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
    )
    cache = Path.home() / ".paddlex" / "official_models"
    target.mkdir(parents=True, exist_ok=True)
    for model in (DETECTION_MODEL, RECOGNITION_MODEL):
        destination = target / model
        destination.mkdir(exist_ok=True)
        for name in MODEL_SHA256[model]:
            shutil.copyfile(cache / model / name, destination / name)
        verify_model_dir(destination, model)
        sys.stdout.write(model + ": verified\n")


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
