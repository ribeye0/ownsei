"""Build the CPython 3.12 Vulkan extension against the installed b11541 release."""

import argparse
import hashlib
import os
import re
import sys
from urllib.request import urlopen
from pathlib import Path
import subprocess
import sysconfig
import tempfile

import pybind11
from onsei.backend import binary
from onsei.util import ROOT, STATE

# Minimal public headers for the exact llama.cpp release shipped by Ownsei.
COMMIT = "f2918cabbffe8abf8e2a90c1c089085fa116c2cf"
HEADERS = {
    "include/llama.h": "4a1c7bb59123de3fa844f1edb3e4ffbed2dda22a017b212c44f919bf68795205",
    "include/llama-cpp.h": "26175c5711004432b5678d6b14ce711a79388ff96eeff46dab3c9f8a3694521d",
    "ggml/include/ggml.h": "12ee71f99db7db9b353bc02b1fbb57c344ee17c01ac5fb7952b41a637a747ea9",
    "ggml/include/ggml-cpu.h": "316279e004cdeb8e6ef78599acb602bf79a8abdf897fed9fd1914808c1518c6e",
    "ggml/include/ggml-opt.h": "3586de1bc8a934b5c72339e2b6937b0641e8f149b512231e666f67de0736eea2",
    "ggml/include/ggml-cpp.h": "bc15ba002c68685df23faae42df0d2b3d58032011f88b649021ab92485862c72",
    "ggml/include/ggml-backend.h": "6f10f2abca95dd3e7040c650b1bc005111a495c2f2d8ceea57dfe3a438b8b412",
    "ggml/include/ggml-alloc.h": "d114067f9099c4a0e2bbc0625c676d4894d9cf0ea27168ee072c7de0e71bb51d",
    "ggml/include/gguf.h": "e56714aab702e5ce62ee587a409643c08f7e93e8fbb77f48ef7cc85075f96fa4",
}


def prepare_headers(root):
    for name, expected in HEADERS.items():
        path = root / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        url = f"https://raw.githubusercontent.com/ggml-org/llama.cpp/{COMMIT}/{name}"
        with urlopen(url, timeout=45) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Header checksum mismatch: {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
            staged.write(data)
        Path(staged.name).replace(path)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--headers", type=Path, default=ROOT / ".tools/llama-source-b11541")
parser.add_argument("--library", type=Path, help="Directory of the staged b11541 Vulkan libraries")
parser.add_argument("--output", type=Path, help="Directory for the prebuilt extension")
args = parser.parse_args()
library = (args.library or binary("llama").parent).resolve()
windows = sys.platform == "win32"
if not (library / ("ggml-vulkan.dll" if windows else "libggml-vulkan.so")).is_file():
    parser.error("Install the llama.cpp Vulkan b11541 engine first")
if sys.version_info[:2] != (3, 12):
    parser.error("The release ABI is CPython 3.12")
prepare_headers(args.headers)
target = (args.output or STATE / "s2tt-native").resolve() / ("_ownsei_vulkan" + sysconfig.get_config_var("EXT_SUFFIX"))
target.parent.mkdir(parents=True, exist_ok=True)
native = ROOT / "src/onsei/native"
sources = [str(native / file) for file in ("s2tt_llama.cpp", "s2tt_acoustic.cpp")]
includes = [sysconfig.get_path("include"), pybind11.get_include(), args.headers / "include", args.headers / "ggml/include"]
with tempfile.TemporaryDirectory(dir=target.parent) as work:
    tmp = Path(work) / target.name
    if windows:
        # The upstream binary archive ships DLLs without MSVC import libraries.
        libs = []
        for name in ("llama", "ggml", "ggml-base"):
            dll = library / (name + ".dll")
            exports = subprocess.check_output(["dumpbin", "/nologo", "/exports", str(dll)], text=True)
            names = re.findall(r"^\s*\d+\s+[0-9A-Fa-f]+\s+[0-9A-Fa-f]+\s+([A-Za-z_]\w*)\s*$", exports, re.M)
            if not names:
                raise ValueError(f"No C exports in {dll}")
            definition = Path(work) / (name + ".def")
            definition.write_text(f"LIBRARY {dll.name}\nEXPORTS\n" + "\n".join(names), encoding="ascii")
            lib = definition.with_suffix(".lib")
            subprocess.run(["lib", "/nologo", "/machine:x64", "/def:" + str(definition), "/out:" + str(lib)], check=True)
            libs.append(str(lib))
        command = ["cl", "/nologo", "/LD", "/MD", "/O2", "/EHsc", "/std:c++17", "/utf-8",
                   "/DNOMINMAX", "/DOWNSEI_VULKAN", *["/I" + str(i) for i in includes], *sources,
                   "/link", "/LIBPATH:" + str(Path(sys.base_prefix) / "libs"), *libs, "/OUT:" + str(tmp)]
    else:
        # A distribution installs the module alongside llama.cpp. Dev builds use the local engine.
        rpath = "$ORIGIN" if args.output else str(library)
        command = [os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-fPIC", "-shared", "-fvisibility=hidden", "-DOWNSEI_VULKAN",
                   *["-I" + str(i) for i in includes], *sources, "-L"+str(library), "-lllama", "-lggml",
                   "-lggml-base", "-Wl,-rpath," + rpath, "-o", str(tmp)]
    subprocess.run(command, cwd=work, check=True)
    tmp.replace(target)
print(target)
