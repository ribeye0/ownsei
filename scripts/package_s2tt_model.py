"""Create a version-checked, portable Q5 model pack for Model management."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from onsei.s2tt_bundle import BUNDLE_FILES, QFORMER_HASHES, qformer_weights, read_acoustic_bundle, verify_gguf

def pack(source, output, *, base_only=False):
    read_acoustic_bundle(source)
    verify_gguf(source)
    files = list(BUNDLE_FILES)
    if not base_only:
        for choice in QFORMER_HASHES:
            if choice in ("hant-v2-350", "hans-v2-579") and not (source / f"qformer-{choice}.safetensors").exists():
                continue  # Older installations may not include the v2 bridges.
            files.append(qformer_weights(source, choice).name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        staged = Path(work) / output.name
        with ZipFile(staged, "x", compression=ZIP_STORED, allowZip64=True) as archive:
            for name in files:
                archive.write(source / name, name)
        if output.exists():
            raise FileExistsError(output)
        staged.replace(output)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--base-only", action="store_true", help="Build the legacy pack with old A only")
    args = parser.parse_args()
    pack(args.source, args.output, base_only=args.base_only)
