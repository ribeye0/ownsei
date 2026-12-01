"""Inference-only acoustic encoder and trained Q-Former projection."""

import json
import wave
import numpy as np
import torch
from torch import nn
from pathlib import Path
from onsei.s2tt_bundle import component, load_haas_modules

DTYPE = torch.bfloat16


class QFormerBridge(nn.Module):
    def __init__(self, output_dim):
        from transformers import Blip2QFormerConfig, Blip2QFormerModel

        super().__init__()
        config = Blip2QFormerConfig(
            encoder_hidden_size=1024,
            hidden_size=256,
            intermediate_size=1024,
            num_hidden_layers=4,
            num_attention_heads=4,
            cross_attention_frequency=1,
            hidden_dropout_prob=0.0,
            attention_probs_dropout_prob=0.0,
        )
        self.queries = nn.Parameter(torch.randn(1, 80, 256) * 0.02)
        self.encoder = Blip2QFormerModel(config)
        self.output = nn.Sequential(nn.LayerNorm(256), nn.Linear(256, output_dim))
        nn.init.normal_(self.output[-1].weight, std=0.002)
        nn.init.zeros_(self.output[-1].bias)

    def forward(self, frames):
        lengths = torch.tensor([len(x) for x in frames], device="cuda")
        padded = nn.utils.rnn.pad_sequence(frames, batch_first=True).to("cuda", DTYPE)
        valid = torch.arange(padded.size(1), device="cuda")[None, :] < lengths[:, None]
        hidden = self.encoder(
            query_embeds=self.queries.expand(len(frames), -1, -1),
            encoder_hidden_states=padded,
            encoder_attention_mask=valid,
        ).last_hidden_state
        return self.output(hidden)


def waveform(row):
    with wave.open(row["audio"], "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected normalized project PCM")
        wav.setpos(row["start_ms"] * 16)
        count = (row["end_ms"] - row["start_ms"]) * 16
        samples = np.frombuffer(wav.readframes(count), dtype="<i2")
        if not len(samples) or len(samples) + 32 < count:
            raise ValueError("Audio ended before the subtitle interval")
    return torch.from_numpy(samples.astype(np.float32) / 32768).cuda()[None, :]


def extract(haas_path, rows):
    preprocessor, encoder = load_haas_modules(Path(haas_path))

    features = []
    with torch.no_grad(), torch.autocast("cuda", dtype=DTYPE):
        for row in rows:
            audio = waveform(row)
            length = torch.tensor([audio.size(1)], device="cuda")
            mel, length = preprocessor(input_signal=audio, length=length)
            encoded, length = encoder(audio_signal=mel, length=length)
            frames = encoded[0, :, : length.item()].T.contiguous().to("cpu", DTYPE)
            if not len(frames) or not torch.isfinite(frames).all():
                raise ValueError("invalid Haas encoder output")
            features.append(frames)
    return features


def load_bridge(path, width, qformer="hant-a"):
    from onsei.s2tt_bundle import qformer_weights

    bridge = QFormerBridge(width).cuda().eval()
    bridge.load_state_dict(component(qformer_weights(path, qformer), "bridge."))
    return bridge


@torch.inference_mode()
def project(bridge, frame):
    with torch.autocast("cuda", dtype=DTYPE):
        return bridge([frame])[0].to(DTYPE).cpu().contiguous()


def project_track(path, directory, qformer="hant-a"):
    # Run in a short-lived process so CUDA allocations end before llama.cpp starts.
    spans = json.loads((directory / "spans.json").read_text())
    frames = torch.load(directory / "features.pt", map_location="cpu", weights_only=True, mmap=True)
    if len(frames) != spans[-1][1]:
        raise ValueError("Haas-ja 特徵數與音段數不符")
    manifest = json.loads((path / "bundle.json").read_text())
    bridge = load_bridge(path, manifest["text"]["hidden_size"], qformer)
    for index, (first, end) in enumerate(spans):
        if end > first:
            frame = frames[first] if end == first + 1 else torch.cat(frames[first:end])
            torch.save(project(bridge, frame), directory / f"cue-{index}.pt")
