"""Build with .runtime-envs/training/bin/python against Ownsei's matching b11541 headers/libraries."""

import os
from pathlib import Path
import subprocess
import sysconfig
import tempfile

import torch
from onsei.util import ROOT

source = ROOT / ".tools/llama-source-b11541"
library = ROOT / ".tools/llama/llama-b11541"
cuda = ROOT / ".tools/llama/cudart-llama-b11541-bin-ubuntu-cuda-12.8-x64"
target = ROOT / ".runtime-envs/s2tt-native" / ("_ownsei_llama" + sysconfig.get_config_var("EXT_SUFFIX"))
target.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=target.parent) as temp:
    binary = Path(temp) / target.name
    subprocess.run(
        [
            "c++",
            "-std=c++17",
            "-O2",
            "-fPIC",
            "-shared",
            "-fvisibility=hidden",
            "-I" + sysconfig.get_path("include"),
            "-I" + str(Path(torch.__file__).parent / "include"),
            "-I" + str(source / "include"),
            "-I" + str(source / "ggml/include"),
            str(ROOT / "src/onsei/native/s2tt_llama.cpp"),
            "-L" + str(library),
            "-lllama",
            "-lggml",
            "-Wl,--disable-new-dtags,-rpath," + os.pathsep.join(map(str, [library, cuda])),
            "-o",
            str(binary),
        ],
        check=True,
    )
    binary.replace(target)
print(target)
