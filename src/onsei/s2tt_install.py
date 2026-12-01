"""Install pinned Ownsei S2TT model files from the Hub or a local ZIP64 pack."""

from contextlib import nullcontext
import errno
import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from onsei.catalog import DEFAULT_ASR, NAILONG_Q5, S2TT_MODEL, SHARED_Q5_FILES
from onsei.util import file_hash
from onsei.diskspace import require_space
from onsei.s2tt_bundle import BUNDLE_FILES, QFORMER_FILES, GGUF_FILENAME, GGUF_REVISION, S2TT_REVISION


def reuse_peer_file(peer, target, checksum):
    """Publish an independently removable directory entry for verified sibling weights."""
    source = peer / target.name
    if (peer.is_symlink() or peer.is_junction() or not source.is_file() or source.is_symlink()
            or file_hash(source) != checksum):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / target.name
        try:
            os.link(source, staged)
        except OSError as error:
            if (error.errno not in (errno.EXDEV, errno.EACCES, errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EMLINK)
                    and getattr(error, "winerror", None) not in (1, 17, 50)):
                raise
            require_space([(target.parent, source.stat().st_size)])
            shutil.copyfile(source, staged)
            if file_hash(staged) != checksum:
                raise ValueError(f"共用模型複製校驗失敗：{target.name}")
        staged.replace(target)
    return True


def install_pack(source, directory, progress):
    from onsei.models import notify

    if directory.is_symlink():
        raise ValueError("模型目錄不可為符號連結")
    directory.mkdir(parents=True, exist_ok=True)
    # The model operation lock serializes writers. Reuse this private staging
    # directory so cancel/retry cannot accumulate abandoned multi-GB copies.
    staging = directory / ".q5-import"
    if staging.is_symlink():
        raise ValueError("模型暫存目錄不可為符號連結")
    staging.mkdir(exist_ok=True)
    with ZipFile(source) as archive:
        names = archive.namelist()
        full_pack = (*BUNDLE_FILES, *QFORMER_FILES)
        files = (*BUNDLE_FILES, *(name for name in QFORMER_FILES if name in names))
        if sorted(names) != sorted(files):
            raise ValueError("請選擇完整的 Ownsei S2TT Q5 模型 ZIP")
        total = sum(entry.file_size for entry in archive.infolist())
        if total > 8 * 1024**3 or archive.getinfo("bundle.json").file_size > 65536:
            raise ValueError("Q5 模型包大小不符")
        manifest = archive.read("bundle.json")
        if hashlib.sha256(manifest).hexdigest() != S2TT_REVISION:
            raise ValueError("Q5 模型包版本不符")
        hashes = {**json.loads(manifest)["sha256"], "bundle.json": S2TT_REVISION}
        if set(hashes) != set(BUNDLE_FILES) or hashes[GGUF_FILENAME] != GGUF_REVISION:
            raise ValueError("Q5 模型包清單不符")
        hashes.update({name: QFORMER_FILES[name] for name in files if name in QFORMER_FILES})
        try:
            for name in full_pack:
                (staging / name).unlink(missing_ok=True)
            shared = reuse_peer_file(directory.parent / NAILONG_Q5, staging / GGUF_FILENAME, GGUF_REVISION)
            require_space([(directory, total - (archive.getinfo(GGUF_FILENAME).file_size if shared else 0))])
            done = 0
            for index, name in enumerate(files):
                digest = hashlib.sha256()
                output = nullcontext() if shared and name == GGUF_FILENAME else (staging / name).open("xb")
                with archive.open(name) as src, output as dst:
                    while chunk := src.read(4 * 1024**2):
                        if dst is not None:
                            dst.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        notify(progress, "import", message="匯入並校驗 Q5 模型包", bytes_done=done,
                               bytes_total=total, files_done=index, files_total=len(names))
                if digest.hexdigest() != hashes[name]:
                    raise ValueError(f"Q5 模型包校驗失敗：{name}")
            for name in files:
                (staging / name).replace(directory / name)
        finally:
            for name in full_pack:
                (staging / name).unlink(missing_ok=True)
            staging.rmdir()
    return include_existing_adapters(directory, hashes)


def include_existing_adapters(directory, hashes):
    for name, digest in QFORMER_FILES.items():
        path = directory / name
        if name not in hashes and path.is_file() and file_hash(path) == digest:
            hashes[name] = digest
    return hashes


def hub_space_required(directory, names):
    from onsei.catalog import S2TT_HUB_SIZES

    staging = directory / ".q5-download"
    remaining = sum(S2TT_HUB_SIZES[name] for name in names
                    if not (staging / "model" / name).is_file())
    # Interrupted Hub transfers can already occupy most of the destination volume.
    partials = (staging / ".cache" / "huggingface" / "download").rglob("*.incomplete")
    for path in partials:
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        remaining -= stat.st_blocks * 512 if hasattr(stat, "st_blocks") else stat.st_size
    return max(0, remaining)


def install_hub(repo, revision, directory, progress, *, decoder_only=False):
    """Reuse verified flat-library files; stage missing model/ files on the destination volume."""
    from onsei.catalog import S2TT_HUB_SIZES
    from onsei.models import download_snapshot, notify

    directory.mkdir(parents=True, exist_ok=True)
    staging = directory / ".q5-download"
    incoming = staging / "model"
    peer = directory.parent / (S2TT_MODEL if decoder_only else NAILONG_Q5)
    if any(path.is_symlink() or path.is_junction() for path in (directory, staging, incoming)):
        raise ValueError("模型與暫存目錄不可為連結")

    def fetch(names):
        download_snapshot(repo, revision, staging, ["model/" + name for name in names], progress)

    def matches(path, checksum):
        return path.is_file() and file_hash(path) == checksum

    def verify_staged(name, checksum):
        path = incoming / name
        if not matches(path, checksum):
            path.unlink(missing_ok=True)
            raise ValueError(f"Q5 模型包 SHA-256 校驗失敗：{name}")
        return path

    manifest = directory / "bundle.json"
    if not matches(manifest, S2TT_REVISION):
        if not reuse_peer_file(peer, incoming / "bundle.json", S2TT_REVISION):
            fetch(["bundle.json"])
        manifest = verify_staged("bundle.json", S2TT_REVISION)
    hashes = {**json.loads(manifest.read_bytes())["sha256"], "bundle.json": S2TT_REVISION}
    hashes.update({name: QFORMER_FILES[name] for name in S2TT_HUB_SIZES if name in QFORMER_FILES})
    if hashes.keys() != S2TT_HUB_SIZES.keys():
        raise ValueError("Q5 模型包清單不符")
    if decoder_only:
        hashes = {name: hashes[name] for name in SHARED_Q5_FILES}
    from onsei.s2tt_shared import HAAS_FILE, HAAS_HASH, TOKENIZER_FILES, write_tokenizer
    from onsei.s2tt_bundle import WEIGHTS

    staged_names = []
    shared_haas = False
    if not decoder_only and not (directory / WEIGHTS).exists():
        shared_haas = matches(directory / HAAS_FILE, HAAS_HASH)
        if not shared_haas and reuse_peer_file(directory.parent / DEFAULT_ASR, incoming / HAAS_FILE, HAAS_HASH):
            staged_names.append(HAAS_FILE)
            shared_haas = True
        if shared_haas:
            del hashes[WEIGHTS]
            hashes[HAAS_FILE] = HAAS_HASH
    restore_tokenizer = False
    needed = []
    for i, (name, digest) in enumerate(hashes.items()):
        notify(progress, "verify", message=f"校驗 {name}", files_done=i, files_total=len(hashes))
        if name not in ("bundle.json", HAAS_FILE) and not matches(directory / name, digest):
            staged_names.append(name)
            if shared_haas and name in TOKENIZER_FILES:
                restore_tokenizer = True
            elif name not in SHARED_Q5_FILES or not reuse_peer_file(peer, incoming / name, digest):
                needed.append(name)
    if needed:
        require_space([(directory, hub_space_required(directory, needed))])
        fetch(needed)
        for i, name in enumerate(needed):
            notify(progress, "verify", message=f"校驗 {name}", files_done=i, files_total=len(needed))
            verify_staged(name, hashes[name])
    if restore_tokenizer:
        incoming.mkdir(parents=True, exist_ok=True)
        require_space([(directory, sum(S2TT_HUB_SIZES[n] for n in TOKENIZER_FILES))])
        gguf = (incoming if GGUF_FILENAME in staged_names else directory) / GGUF_FILENAME
        # Write to a private directory; never truncate an existing published hard link.
        with TemporaryDirectory(dir=staging) as temp:
            restored = Path(temp)
            write_tokenizer(gguf, restored)
            for name in TOKENIZER_FILES:
                if not matches(restored / name, hashes[name]):
                    raise ValueError(f"Q5 詞表還原校驗失敗：{name}")
                if name in staged_names:
                    (restored / name).replace(incoming / name)
    # Existing legacy sidecars are selectable after an upgrade and travel with the receipt.
    if not decoder_only:
        include_existing_adapters(directory, hashes)
    for name in staged_names:
        (incoming / name).replace(directory / name)
    if manifest.parent == incoming:
        manifest.replace(directory / "bundle.json")
    notify(progress, "verify", message="模型檔案校驗完成", files_done=len(hashes), files_total=len(hashes))
    return hashes
