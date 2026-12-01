"""Vulkan execution of the pinned Haas encoder and trained Q-Former."""

import os
import sys
from contextlib import ExitStack
from functools import lru_cache
import wave

import numpy as np

from onsei.s2tt_bundle import WEIGHTS, packaged_extension, qformer_weights
from onsei.util import STATE


@lru_cache(maxsize=1)
def extension():
    module = packaged_extension()
    directory = module.parent if module else STATE / "s2tt-native"
    sys.path.insert(0, str(directory))
    if os.name == "nt":
        # Keep the directory registered for delayed Vulkan backend loads as well.
        extension.dll_directory = os.add_dll_directory(str(directory))
    import _ownsei_vulkan

    return _ownsei_vulkan


def weight_spec(key, shape):
    # ggml linear and 1x1-conv kernels both use [out, in] on disk.
    if "pointwise_conv" in key and key.endswith("weight"):
        shape = shape[:2]
    elif "depthwise_conv.weight" in key:
        shape = [shape[0], shape[2]]
    elif key == "bridge.queries":
        shape = shape[1:]
    fp16 = key.endswith(".weight") and len(shape) > 1 and "depthwise_conv" not in key
    return shape, fp16


class AcousticModel:
    def __init__(self, bundle, library, device, qformer="hant-a"):
        from safetensors import safe_open
        import ml_dtypes  # noqa: F401 - register NumPy's BF16 dtype for safetensors

        self.native = extension().Acoustics(str(library), device)
        bridge_path = qformer_weights(bundle, qformer)
        with ExitStack() as stack:
            bridge = stack.enter_context(safe_open(bridge_path, framework="numpy"))
            if (bundle / WEIGHTS).is_file():
                weights = bridge if bridge_path == bundle / WEIGHTS else stack.enter_context(
                    safe_open(bundle / WEIGHTS, framework="numpy")
                )
                shapes = {k: weights.get_slice(k).get_shape() for k in weights.keys() if k.startswith("haas.")}
            else:
                from onsei.s2tt_shared import HAAS_FILE, HaasEncoder
                weights = HaasEncoder(bundle / HAAS_FILE)
                shapes = weights.shapes.copy()
            shapes.update({k: bridge.get_slice(k).get_shape() for k in bridge.keys() if k.startswith("bridge.")})
            specs = {k: weight_spec(k, shape) for k, shape in shapes.items()
                     if not k.startswith("haas.preprocessor.") and not k.endswith("num_batches_tracked")}
            for key, (shape, fp16) in specs.items():
                self.native.define(key, shape, fp16)
            window = np.pad(
                weights.get_tensor("haas.preprocessor.featurizer.window").astype(np.float32), (56, 56)
            )
            angles = (2 * np.pi / 512) * np.arange(257)[:, None] * np.arange(512)
            constants = {
                "batch_norm_eps": np.array([1e-5]),
                "log_guard": np.array([2**-24]),
                "dft_real": np.cos(angles) * window,
                "dft_imag": np.sin(angles) * window,
                "mel_filters": weights.get_tensor("haas.preprocessor.featurizer.fb")[0],
            }
            for key, value in constants.items():
                self.native.define(key, list(value.shape), False)
            self.native.allocate()
            for key, value in constants.items():
                self.native.upload(key, value.astype(np.float32))
            for key, (shape, fp16) in specs.items():
                archive = bridge if key.startswith("bridge.") else weights
                value = archive.get_tensor(key).astype(np.float16 if fp16 else np.float32)
                self.native.upload(key, value.reshape(shape))

    def encode(self, wav, row):
        wav.setpos(row["start_ms"] * 16)
        count = (row["end_ms"] - row["start_ms"]) * 16
        samples = np.frombuffer(wav.readframes(count), dtype="<i2").astype(np.float32) / 32768
        if not len(samples) or len(samples) + 32 < count:
            raise ValueError("Audio ended before the subtitle interval")
        valid = max(1, len(samples) // 160)
        frames = (valid + 7) // 8
        phase = np.arange(frames - 1, -frames, -1)[:, None] * np.exp(
            -np.log(10000.0) * np.arange(0, 1024, 2) / 1024
        )
        pos = np.empty((len(phase), 1024), dtype=np.float32)
        pos[:, ::2], pos[:, 1::2] = np.sin(phase), np.cos(phase)
        return self.native.encode(samples, pos)

    def project_track(self, audio, rows, spans, directory):
        with wave.open(str(audio), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
                raise ValueError("Expected normalized project PCM")
            for i, (first, end) in enumerate(spans):
                if end > first:
                    frames = [self.encode(wav, row) for row in rows[first:end]]
                    result = self.native.project(np.concatenate(frames))
                    if not np.isfinite(result).all():
                        raise ValueError("Non-finite Vulkan speech embeddings")
                    np.save(directory / f"cue-{i}.npy", result)


class BundleTokenizer:
    """Read the same pinned fast tokenizer and chat template without Transformers."""

    def __init__(self, path):
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from tokenizers import Tokenizer

        self.codec = Tokenizer.from_file(str(path / "tokenizer.json"))
        env = ImmutableSandboxedEnvironment(
            trim_blocks=True, lstrip_blocks=True, extensions=["jinja2.ext.loopcontrols"]
        )
        self.template = env.from_string((path / "chat_template.jinja").read_text(encoding="utf-8"))
        self.all_special_ids = [
            i for i, token in self.codec.get_added_tokens_decoder().items() if token.special
        ]

    def apply_chat_template(self, messages, *, tokenize, **options):
        assert not tokenize
        return self.template.render(messages=messages, **options)

    def __len__(self):
        return self.codec.get_vocab_size()

    def convert_tokens_to_ids(self, token):
        return self.codec.token_to_id(token)

    def encode(self, text, *, add_special_tokens):
        return self.codec.encode(text, add_special_tokens=add_special_tokens).ids

    def decode(self, ids, *, skip_special_tokens=False, clean_up_tokenization_spaces=False):
        return self.codec.decode(ids, skip_special_tokens=skip_special_tokens)

    def batch_decode(self, ids, *, clean_up_tokenization_spaces=False):
        return self.codec.decode_batch(ids, skip_special_tokens=False)
