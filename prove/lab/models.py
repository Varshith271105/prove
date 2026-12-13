"""Download the lab's open models once (about 4.3 GB): python -m prove.lab.models"""
import os
import time

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # plain HTTPS resumes after a dropped connection
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from .. import log  # noqa: E402
from . import MODEL_FILES, MODELS  # noqa: E402
from .ai_signal import DESKLIB, OBSERVER, PERFORMER, ROBERTA  # noqa: E402
from .overlap import EMBEDDER  # noqa: E402

ALL = (EMBEDDER, ROBERTA, OBSERVER, PERFORMER, DESKLIB)
# Each model pinned to the commit its results were calibrated on, so an upstream change cannot alter a measurement.
REVISIONS = {
    "sentence-transformers/all-MiniLM-L6-v2": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
    "openai-community/roberta-base-openai-detector": "6cba99c003b711c7fe94f8a3aa2be35a792cb6fa",
    "Qwen/Qwen2.5-0.5B": "060db6499f32faf8b98477b0a26969ef7d8b9987",
    "Qwen/Qwen2.5-0.5B-Instruct": "7ae557604adf67be50417f59c2c2f167def9a775",
    "desklib/ai-text-detector-v1.01": "5fdea974cd4287c61674951ec78803aa274e2fb7",
}


def main(tries=6):
    from huggingface_hub import snapshot_download

    for repo in ALL:
        for attempt in range(tries):
            try:
                snapshot_download(repo, cache_dir=MODELS, revision=REVISIONS[repo], **MODEL_FILES)
                # the detectors load "main" from the cache: point it at the pinned commit
                ref = MODELS / f"models--{repo.replace('/', '--')}" / "refs" / "main"
                ref.parent.mkdir(parents=True, exist_ok=True)
                ref.write_text(REVISIONS[repo], encoding="utf-8")
                log(f"{repo}: ready")
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == tries - 1:
                    raise
                log(f"{repo}: {str(exc)[:120]}; trying again")
                time.sleep(15)


if __name__ == "__main__":
    main()
