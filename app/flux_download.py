"""Download FLUX.2 [klein] 4B (Apache-2.0) from its official Hugging Face repository.

Only the parts the diffusers pipeline needs are fetched (about 15 GB); the repository's
second, single-file copy of the transformer is skipped.

Usage:
    python flux_download.py --out <dir>
"""

import argparse

from huggingface_hub import snapshot_download

REPO = "black-forest-labs/FLUX.2-klein-4B"
PARTS = ["model_index.json", "LICENSE.md", "scheduler/*", "text_encoder/*", "tokenizer/*", "transformer/*", "vae/*"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    path = snapshot_download(REPO, allow_patterns=PARTS, local_dir=args.out)
    print(f"DOWNLOADED {path}", flush=True)


if __name__ == "__main__":
    main()
