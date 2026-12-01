import hashlib
import json
from zipfile import ZipFile

import pytest

from onsei import s2tt_install


def make_pack(tmp_path, monkeypatch, *, bad="", extra=None):
    files = {name: name.encode() for name in s2tt_install.BUNDLE_FILES if name != "bundle.json"}
    hashes = {name: hashlib.sha256(blob).hexdigest() for name, blob in files.items()}
    files["bundle.json"] = json.dumps({"sha256": hashes}).encode()
    monkeypatch.setattr(s2tt_install, "S2TT_REVISION", hashlib.sha256(files["bundle.json"]).hexdigest())
    monkeypatch.setattr(s2tt_install, "GGUF_REVISION", hashes[s2tt_install.GGUF_FILENAME])
    archive = tmp_path / "pack.zip"
    with ZipFile(archive, "w") as output:
        for name, blob in files.items():
            output.writestr(name, b"broken" if bad == name else blob)
        if extra:
            output.writestr(extra, b"unexpected")
    return archive, files


def test_verified_pack(tmp_path, monkeypatch):
    archive, files = make_pack(tmp_path, monkeypatch)
    directory = tmp_path / "models" / "Q5"
    updates = []
    receipt = s2tt_install.install_pack(archive, directory, updates.append)
    assert all((directory / name).read_bytes() == data for name, data in files.items())
    assert set(receipt) == set(files)
    assert updates[-1]["bytes_done"] == updates[-1]["bytes_total"]


@pytest.mark.parametrize(("bad", "extra"), [("model.safetensors", None), ("", "../other"), ("", "bundle.json")])
def test_failed_import_preserves_installed_files(tmp_path, monkeypatch, bad, extra):
    archive, _ = make_pack(tmp_path, monkeypatch, bad=bad, extra=extra)
    directory = tmp_path / "model"
    directory.mkdir()
    (directory / "model.safetensors").write_bytes(b"old")
    with pytest.raises(ValueError):
        s2tt_install.install_pack(archive, directory, None)
    assert (directory / "model.safetensors").read_bytes() == b"old"
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("damaged", [False, True])
@pytest.mark.parametrize("include_v2", [False, True])
def test_pack_verifies_included_sidecars(tmp_path, monkeypatch, damaged, include_v2):
    archive, _ = make_pack(tmp_path, monkeypatch)
    contents = {name: name.encode() for name in s2tt_install.QFORMER_FILES}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}
    monkeypatch.setattr(s2tt_install, "QFORMER_FILES", hashes)
    with ZipFile(archive, "a") as output:
        for name, data in contents.items():
            if not include_v2 and name == "qformer-hant-v2-350.safetensors":
                continue
            output.writestr(name, b"wrong checkpoint" if damaged else data)
    directory = tmp_path / "models"
    if damaged:
        with pytest.raises(ValueError, match="校驗失敗"):
            s2tt_install.install_pack(archive, directory, None)
        assert not list(directory.iterdir())
    else:
        receipt = s2tt_install.install_pack(archive, directory, None)
        expected = dict(hashes)
        if not include_v2:
            expected.pop("qformer-hant-v2-350.safetensors")
        assert {name: sha for name, sha in receipt.items() if name in hashes} == expected


def test_hub_upgrade_reuses_common_files_and_verifies_before_installing(tmp_path, monkeypatch):
    from onsei import catalog, models

    _, files = make_pack(tmp_path, monkeypatch)
    directory = tmp_path / "library"
    directory.mkdir()
    for name, content in files.items():
        (directory / name).write_bytes(content)
    sidecars = {f"qformer-{choice}.safetensors": choice.encode()
                for choice in catalog.S2TT_DEFAULT_QFORMER.values()}
    sizes = {n: len(data) for n, data in (files | sidecars).items()}
    digests = {n: hashlib.sha256(data).hexdigest() for n, data in sidecars.items()}
    monkeypatch.setattr(catalog, "S2TT_HUB_SIZES", sizes)
    monkeypatch.setattr(s2tt_install, "QFORMER_FILES", digests)
    requests = []
    damage = True

    def snapshot(repo, revision, staging, patterns, progress):
        assert (repo, revision) == catalog.REGISTRY[catalog.S2TT_MODEL][:2]
        requests.append(set(patterns))
        for pattern in patterns:
            path = staging / pattern
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"damaged" if damage and "hans" in path.name else sidecars[path.name])

    monkeypatch.setattr(models, "download_snapshot", snapshot)
    args = (*catalog.REGISTRY[catalog.S2TT_MODEL][:2], directory, None)
    with pytest.raises(ValueError, match="SHA-256"):
        s2tt_install.install_hub(*args)
    assert all(not (directory / name).exists() for name in sidecars)
    assert all((directory / name).read_bytes() == content for name, content in files.items())
    damage = False
    receipt = s2tt_install.install_hub(*args)
    assert all((directory / name).read_bytes() == content for name, content in sidecars.items())
    assert requests == [{"model/" + name for name in sidecars}] * 2
    assert s2tt_install.install_hub(*args) == receipt  # Offline recheck of a complete installation.
    assert len(requests) == 2


def test_hub_receipt_requires_both_published_adapters_but_old_zip_stays_usable(tmp_path):
    from onsei import models
    from onsei.catalog import REGISTRY, S2TT_MODEL, S2TT_REVISION
    from onsei.util import atomic_json

    hashes = dict.fromkeys(s2tt_install.BUNDLE_FILES, "0" * 64)
    hashes["bundle.json"] = S2TT_REVISION
    for name in hashes:
        (tmp_path / name).touch()
    receipt = tmp_path / "onsei-model.json"
    atomic_json(receipt, {"repo": "IndexTeam/Index-Nailong-9B-GGUF", "revision": S2TT_REVISION, "sha256": hashes})
    assert models.check_manifest(S2TT_MODEL, directory=tmp_path, verify=False)
    repo, revision, _ = REGISTRY[S2TT_MODEL]
    atomic_json(receipt, {"repo": repo, "revision": revision, "sha256": hashes})
    assert not models.check_manifest(S2TT_MODEL, directory=tmp_path, verify=False)
    atomic_json(receipt, {"repo": repo, "revision": revision, "sha256": hashes, "source": "zip"})
    assert models.check_manifest(S2TT_MODEL, directory=tmp_path, verify=False)


@pytest.mark.parametrize("text_first", [False, True])
def test_shared_decoder_downloaded_once_in_either_order(tmp_path, monkeypatch, text_first):
    import shutil
    from onsei import catalog, models

    _, files = make_pack(tmp_path, monkeypatch)
    adapters = {f"qformer-{choice}.safetensors": choice.encode() for choice in catalog.S2TT_DEFAULT_QFORMER.values()}
    files.update(adapters)
    monkeypatch.setattr(s2tt_install, "QFORMER_FILES", {n: hashlib.sha256(b).hexdigest() for n, b in adapters.items()})
    monkeypatch.setattr(catalog, "S2TT_HUB_SIZES", {n: len(b) for n, b in files.items()})
    fetched = []

    def download(repo, revision, staging, patterns, progress):
        for pattern in patterns:
            target = staging / pattern
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(files[target.name])
            fetched.append(target.name)

    monkeypatch.setattr(models, "download_snapshot", download)
    order = [catalog.NAILONG_Q5, catalog.S2TT_MODEL]
    if not text_first:
        order.reverse()
    directories = [tmp_path / name for name in order]
    for name, directory in zip(order, directories):
        s2tt_install.install_hub(*catalog.REGISTRY[name][:2], directory, None, decoder_only=name == catalog.NAILONG_Q5)
    assert sorted(fetched) == sorted(files)
    first, second = directories
    assert all((first / n).samefile(second / n) for n in catalog.SHARED_Q5_FILES)
    shutil.rmtree(first)
    assert (second / catalog.NAILONG_Q5_FILE).read_bytes() == files[catalog.NAILONG_Q5_FILE]


def test_peer_reuse_verifies_content_and_copies_on_unsupported_filesystem(tmp_path, monkeypatch):
    import errno

    peer = tmp_path / "original"
    peer.mkdir()
    original = peer / "weights"
    original.write_bytes(b"verified weights")
    target = tmp_path / "second" / original.name
    assert not s2tt_install.reuse_peer_file(peer, target, "bad hash")

    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "unsupported")

    monkeypatch.setattr(s2tt_install.os, "link", unsupported)
    assert s2tt_install.reuse_peer_file(peer, target, hashlib.sha256(original.read_bytes()).hexdigest())
    assert not target.samefile(original) and target.read_bytes() == original.read_bytes()


@pytest.mark.parametrize("valid_f16", [True, False])
def test_recommended_install_fetches_only_adapters_and_rejects_damaged_haas(tmp_path, monkeypatch, valid_f16):
    from onsei import catalog, models, s2tt_shared

    _, files = make_pack(tmp_path, monkeypatch)
    adapters = {f"qformer-{choice}.safetensors": choice.encode() for choice in catalog.S2TT_DEFAULT_QFORMER.values()}
    files.update(adapters)
    def sha(b):
        return hashlib.sha256(b).hexdigest()
    monkeypatch.setattr(s2tt_install, "QFORMER_FILES", {n: sha(b) for n, b in adapters.items()})
    monkeypatch.setattr(catalog, "S2TT_HUB_SIZES", {n: len(b) for n, b in files.items()})
    decoder = tmp_path / catalog.NAILONG_Q5
    decoder.mkdir()
    for n in catalog.SHARED_Q5_FILES:
        (decoder / n).write_bytes(files[n])
    encoder = tmp_path / catalog.DEFAULT_ASR / s2tt_shared.HAAS_FILE
    encoder.parent.mkdir()
    encoder.write_bytes(b"haas-f16" if valid_f16 else b"damaged")
    monkeypatch.setattr(s2tt_shared, "HAAS_HASH", sha(b"haas-f16"))

    def restore(gguf, target):
        assert valid_f16 and gguf.samefile(decoder / catalog.NAILONG_Q5_FILE)
        for n in s2tt_shared.TOKENIZER_FILES:
            (target / n).write_bytes(files[n])

    fetched = []

    def download(repo, revision, stage, patterns, progress):
        for pattern in patterns:
            path = stage / pattern
            fetched.append(path.name)
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(files[path.name])

    monkeypatch.setattr(s2tt_shared, "write_tokenizer", restore)
    monkeypatch.setattr(models, "download_snapshot", download)
    directory = tmp_path / catalog.S2TT_MODEL
    args = (*catalog.REGISTRY[catalog.S2TT_MODEL][:2], directory, None)
    receipt = s2tt_install.install_hub(*args)
    assert set(fetched) == (set(adapters) if valid_f16 else files.keys() - set(catalog.SHARED_Q5_FILES))
    assert (directory / "model.safetensors").exists() != valid_f16
    if valid_f16:
        assert (directory / encoder.name).samefile(encoder)
        encoder.unlink()
        assert (directory / encoder.name).read_bytes() == b"haas-f16"
    fetched.clear()
    assert s2tt_install.install_hub(*args) == receipt
    assert not fetched
