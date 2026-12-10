"""Read the two checksum-pinned GGUFs already distributed with the recommended models."""

import json
import math
import struct
from pathlib import Path

from onsei.catalog import DEFAULT_ASR, SPEECH_FILES

HAAS_FILE, HAAS_HASH = SPEECH_FILES[DEFAULT_ASR]
TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja")


class GGUF:
    """Read little-endian GGUF v3 metadata and, for Haas, its F16/F32 tensor index."""

    def __init__(self, path, metadata, *, tensors=False):
        self.path = path
        self.fields = {}
        self.tensors = {}
        with path.open("rb") as stream:
            def number(fmt):
                return struct.unpack("<" + fmt, stream.read(struct.calcsize("<" + fmt)))[0]

            def string(keep):
                size = number("Q")
                if keep:
                    return stream.read(size).decode("utf-8")
                stream.seek(size, 1)

            def value(kind, keep):
                if kind == 8:
                    return string(keep)
                if kind == 9:
                    item, count = number("I"), number("Q")
                    if keep:
                        return [value(item, True) for _ in range(count)]
                    if item == 8:
                        for _ in range(count):
                            string(False)
                    else:
                        stream.seek(count * struct.calcsize("<" + formats[item]), 1)
                    return None
                return number(formats[kind])

            formats = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?",
                       10: "Q", 11: "q", 12: "d"}
            if stream.read(4) != b"GGUF" or number("I") != 3:
                raise ValueError("需要 GGUF v3 模型")
            count, fields = number("Q"), number("Q")
            for _ in range(fields):
                key = string(True)
                data = value(number("I"), key in metadata or key == "general.alignment")
                if key in metadata or key == "general.alignment":
                    self.fields[key] = data
            if tensors:
                for _ in range(count):
                    name = string(True)
                    shape = tuple(number("Q") for _ in range(number("I")))[::-1]
                    self.tensors[name] = (shape, number("I"), number("Q"))
                alignment = self.fields.get("general.alignment", 32)
                self.offset = (stream.tell() + alignment - 1) // alignment * alignment

    def array(self, name):
        import numpy as np

        shape, kind, offset = self.tensors[name]
        return np.memmap(self.path, mode="r", dtype={0: "<f4", 1: "<f2"}[kind],
                         offset=self.offset + offset, shape=shape)


def write_tokenizer(gguf, directory):
    """Restore the published tokenizer files; the installer checks their original SHA-256."""
    fields = GGUF(gguf, {"tokenizer.ggml.tokens", "tokenizer.ggml.merges", "tokenizer.chat_template"}).fields
    spec = json.loads(Path(__file__).with_name("s2tt_tokenizer.json").read_bytes())
    vocab = fields["tokenizer.ggml.tokens"][:spec["base_vocab_size"]]
    model = spec["tokenizer"]["model"]
    model["vocab"] = {token: i for i, token in enumerate(vocab)}
    model["merges"] = [pair.split(" ", 1) for pair in fields["tokenizer.ggml.merges"]]
    for filename, data in (("tokenizer.json", json.dumps(spec["tokenizer"], indent=2, ensure_ascii=False)),
                           ("tokenizer_config.json", spec["config"]), ("chat_template.jinja", fields["tokenizer.chat_template"])):
        (directory / filename).write_bytes(data.encode("utf-8"))


class HaasEncoder:
    """Adapt the speech.cpp names/layouts without loading the ASR decoder or writing weights."""

    def __init__(self, path):
        self.gguf = GGUF(path, {"general.architecture", "fastconformer.encoder.num_layers"}, tensors=True)
        if self.gguf.fields["general.architecture"] != "fastconformer":
            raise ValueError("需要 Haas-ja FastConformer 編碼器")
        self.sources = {}
        self.shapes = {}
        self.constants = {}

        def bind(key, *names, shape=None):
            self.sources[key] = names
            self.shapes[key] = shape or self.gguf.tensors[names[0]][0]

        bind("haas.preprocessor.featurizer.window", "frontend.window")
        bind("haas.preprocessor.featurizer.fb", "frontend.filterbank", shape=(1, 128, 257))
        for module, src in (("conv.0", "conv.0"), ("conv.2", "conv.1.dw"), ("conv.3", "conv.1.pw"),
                            ("conv.5", "conv.2.dw"), ("conv.6", "conv.2.pw"), ("out", "out")):
            for suffix in ("weight", "bias"):
                shape = (256, 256, 1, 1) if src.endswith(".pw") and suffix == "weight" else None
                bind(f"haas.encoder.pre_encode.{module}.{suffix}", f"sub.{src}.{suffix}", shape=shape)

        for i in range(self.gguf.fields["fastconformer.encoder.num_layers"]):
            target, src = f"haas.encoder.layers.{i}.", f"blk.{i}."
            for name, short in (("norm_self_att", "attn_norm"), ("norm_conv", "conv_norm"), ("norm_out", "out_norm"),
                                ("norm_feed_forward1", "ff1_norm"), ("norm_feed_forward2", "ff2_norm")):
                for suffix in ("weight", "bias"):
                    bind(target + name + "." + suffix, src + short + "." + suffix)
            for n in (1, 2):
                for linear, short in ((1, "up"), (2, "down")):
                    bind(target + f"feed_forward{n}.linear{linear}.weight", src + f"ff{n}_{short}.weight")
            for field in ("q", "k", "v", "out", "pos"):
                bind(target + f"self_attn.linear_{field}.weight", src + f"attn_{field}.weight")
            for field in ("u", "v"):
                bind(target + "self_attn.pos_bias_" + field, src + "attn_pos_bias_" + field)
            bind(target + "conv.pointwise_conv1.weight", src + "conv_pw1_a.weight", src + "conv_pw1_gate.weight",
                 shape=(2048, 1024, 1))
            bind(target + "conv.pointwise_conv2.weight", src + "conv_pw2.weight", shape=(1024, 1024, 1))
            bind(target + "conv.depthwise_conv.weight", src + "conv_dw.weight", shape=(1024, 1, 9))
            # speech.cpp folds batch norm into the depthwise filter and bias. Supply
            # identity normalization so the existing acoustic graph applies only that bias.
            bind(target + "conv.batch_norm.bias", src + "conv_dw.bias")
            for name, scalar in (("running_mean", 0), ("running_var", 1), ("weight", math.sqrt(1 + 1e-5))):
                key = target + "conv.batch_norm." + name
                self.constants[key] = scalar
                self.shapes[key] = (1024,)

    def get_tensor(self, key):
        import numpy as np

        if key in self.constants:
            return np.full(self.shapes[key], self.constants[key], dtype=np.float32)
        names = self.sources[key]
        arrays = [self.gguf.array(name) for name in names]
        return (arrays[0] if len(arrays) == 1 else np.concatenate(arrays)).reshape(self.shapes[key])
