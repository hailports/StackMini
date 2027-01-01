"""Pick a published GGUF that fits the machine, and the matching llama.cpp binary."""

from __future__ import annotations

import re
from dataclasses import dataclass

from hailports_setup.detect import Hardware

# Portable vision weights for llama.cpp. Byte size matches the published file.
# The installer's 20 GB+ pick. The reference Mac mini has run Qwen3.6-35B-A3B on
# the Splash engine since 2026-11-19 (docs/MODEL.md); the installer does not set
# Splash up, and this build is also that machine's rollback.
VISION_URL = (
    "https://huggingface.co/openbmb/MiniCPM-V-4.7-35B-A3B-gguf/resolve/main/"
    "MiniCPM-V-4_7-35B-A3B-mix_q3gud_im.gguf"
)
VISION_MMPROJ = (
    "https://huggingface.co/openbmb/MiniCPM-V-4.7-35B-A3B-gguf/resolve/main/"
    "mmproj-model-f16-4x.gguf"
)
VISION_MMPROJ_BYTES = 910491648
TINY_URL = "https://huggingface.co/ggml-org/models-moved/resolve/main/tinyllamas/stories260K.gguf"
SMALL_URL = (
    "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/"
    "qwen2.5-1.5b-instruct-q4_k_m.gguf"
)
# Same model and quant as one file. The publisher's own repo only has it split in
# two, and the installer downloads a single file.
BALANCED_URL = (
    "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/"
    "Qwen2.5-7B-Instruct-Q4_K_M.gguf"
)

LLAMA_TAG = "b12078"
LLAMA_RELEASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}"

# Commit that built the reference Metal server. Installer prebuilts are newer.
REFERENCE_COMMIT = "f174553e1621c6a22a64e7bfcbb58d3a5c49e6fb"


@dataclass
class ModelChoice:
    name: str
    url: str
    mmproj_url: str
    quant: str
    reason: str
    ctx: int
    vision: bool
    size: int = 0
    sha256: str = ""
    mmproj_size: int = 0
    mmproj_sha256: str = ""


@dataclass
class BinaryChoice:
    tag: str
    url: str
    filename: str
    backend: str
    source_flags: list[str]
    size: int = 0
    sha256: str = ""
    runtime_filename: str = ""
    runtime_url: str = ""
    runtime_size: int = 0
    runtime_sha256: str = ""


# Published sizes and SHA-256 values from the publisher APIs.
# Hugging Face tree oid is the LFS SHA-256. GitHub release digest is sha256.
MODEL_PINS = {
    TINY_URL: (1185376, "270cba1bd5109f42d03350f60406024560464db173c0e387d91f0426d3bd256d"),
    SMALL_URL: (1117320736, "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"),
    BALANCED_URL: (4683074240, "65b8fcd92af6b4fefa935c625d1ac27ea29dcb6ee14589c55a8f115ceaaa1423"),
    VISION_URL: (15503944896, "9c18b44db370a72aefc3dc33dc8ab1bd004076829eac68a5d803ecbe3f7a69fc"),
    VISION_MMPROJ: (910491648, "30f4daac0f61c2ca28d68b5f901c0501cb7a269a1357a9e380d2c376c6ed6518"),
}

ENGINE_PINS = {
    "llama-b12078-bin-macos-arm64.tar.gz": (16551939, "a8b66d08c01b4853b96fe015ace5fca927b5a339298ba4a3d957ef5726255e19"),
    "llama-b12078-bin-macos-x64.tar.gz": (12288959, "5b0c057d2b08646493b6dff646b145279625bc2487ac594c9837eaa9efaa8db0"),
    "llama-b12078-bin-ubuntu-arm64.tar.gz": (18622266, "fe02a5adce56ec3b33206bd3c53d18c0c5ec32420effa498ae1e24b03a91e51d"),
    "llama-b12078-bin-ubuntu-x64.tar.gz": (22935062, "600059b6d20ece89e19a20c4e9ab8d23c54cc33e9132a692dffbcc10ed226003"),
    "llama-b12078-bin-ubuntu-cuda-12.8-x64.tar.gz": (187157233, "1b5dcedb42dac924293c551ee507a06967d29594589e38b65b8875c871091e19"),
    "llama-b12078-bin-ubuntu-rocm-10.0-x64.tar.gz": (255418293, "2d37dd20e27dd956a85241b30524c3a67ae2a819b845362dcd28b08c3868d820"),
    "llama-b12078-bin-ubuntu-vulkan-arm64.tar.gz": (29066790, "c2ac1939c8b2b5af52b9511b9330610bc3556f56dd569c236badc0c07a38166e"),
    "llama-b12078-bin-ubuntu-vulkan-x64.tar.gz": (35743003, "be9f3d3c24be61ad382fe7de03bf2065093609f2bafef6470a01a60fcbe3bda4"),
    "llama-b12078-bin-win-cpu-arm64.zip": (13100558, "9981363c376ecf00577f3d332720c9d12ce223dbb788bc49642c15e79b68270f"),
    "llama-b12078-bin-win-cpu-x64.zip": (24612113, "923baa2c55b45c7b312daf340e923d80f66faab36721aaf53313bb21c21baadd"),
    "llama-b12078-bin-win-cuda-12.4-x64.zip": (286852871, "be47cb0829cc229624e4f2fce2567fbaa9d8453adcced9f5f103862d20b2c33b"),
    "llama-b12078-bin-win-rocm-10.0-x64.zip": (267335306, "0c4e8846c46cc66da969c3a055a658bb7553813e418d0917dd66e0e4271da952"),
    "llama-b12078-bin-win-vulkan-arm64.zip": (25630480, "49e2f006953cc81e25faf912e5ef2f82e0c8872f7cb544a6d7a3fdd18f08395e"),
    "llama-b12078-bin-win-vulkan-x64.zip": (37557900, "321d9a56e54d5528e063277e32a456721d87c3a6330b80147d4ca87b6d0cf8e5"),
    "cudart-llama-bin-win-cuda-12.4-x64.zip": (391443627, "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"),
    "cudart-llama-b12078-bin-ubuntu-cuda-12.8-x64.tar.gz": (594373987, "167efa4dac9c85b4335c2207f7209bb191d8294dbde832ad4c8a9dd54898453d"),
}


def _cuda_runtime_name(hw: Hardware, tag: str) -> str:
    """CUDA builds ship NVIDIA runtime libraries in a second archive."""
    if hw.accel != "cuda" or hw.arch != "x64":
        return ""
    if hw.os_name == "windows":
        return "cudart-llama-bin-win-cuda-12.4-x64.zip"
    if hw.os_name != "darwin":
        return f"cudart-llama-{tag}-bin-ubuntu-cuda-12.8-x64.tar.gz"
    return ""


def _pin_model(choice: ModelChoice) -> ModelChoice:
    size, sha = MODEL_PINS.get(choice.url, (0, ""))
    choice.size = size
    choice.sha256 = sha
    if choice.mmproj_url:
        proj_size, proj_sha = MODEL_PINS.get(choice.mmproj_url, (0, ""))
        choice.mmproj_size = proj_size
        choice.mmproj_sha256 = proj_sha
    return choice


def lookup_engine_asset(tag: str, filename: str, opener=None) -> tuple[int, str]:
    """Read size and sha256 for one release file from the GitHub releases API."""
    import json
    import urllib.request

    pinned = ENGINE_PINS.get(filename)
    if pinned and tag == LLAMA_TAG:
        return pinned
    url = f"https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/{tag}"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "hailports-setup"})
    open_url = opener or urllib.request.urlopen
    with open_url(request, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for asset in data.get("assets") or []:
        if asset.get("name") != filename:
            continue
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            digest = digest.split(":", 1)[1]
        size = int(asset.get("size") or 0)
        if size and len(digest) == 64:
            return size, digest.lower()
    return 0, ""


def lookup_model_file(file_url: str, opener=None) -> tuple[int, str]:
    """Read size and SHA-256 for one Hugging Face file from the publisher tree API."""
    import json
    import urllib.request
    from urllib.parse import urlparse

    pinned = MODEL_PINS.get(file_url)
    if pinned:
        return pinned
    parsed = urlparse(file_url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc != "huggingface.co" or len(parts) < 5 or parts[2] != "resolve":
        return 0, ""
    repo = parts[0] + "/" + parts[1]
    revision = parts[3]
    path = "/".join(parts[4:])
    api = f"https://huggingface.co/api/models/{repo}/tree/{revision}?recursive=1"
    request = urllib.request.Request(api, headers={"User-Agent": "hailports-setup"})
    open_url = opener or urllib.request.urlopen
    with open_url(request, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for item in data:
        if item.get("path") != path:
            continue
        lfs = item.get("lfs") or {}
        size = int(lfs.get("size") or item.get("size") or 0)
        digest = str(lfs.get("oid") or "")
        if size and len(digest) == 64:
            return size, digest.lower()
    return 0, ""


def _gib(n: int) -> float:
    return n / (1024 ** 3)


def pick_model(hw: Hardware, preference: str = "auto") -> ModelChoice:
    if preference == "tiny":
        return _pin_model(ModelChoice("stories260K", TINY_URL, "", "f16", "explicit tiny model", 512, False))
    ram = _gib(hw.ram_bytes)
    vram = _gib(hw.vram_bytes)
    pool = max(ram, vram)
    if preference == "vision" or (preference == "auto" and pool >= 20 and hw.accel in ("metal", "cuda")):
        return _pin_model(ModelChoice(
            "MiniCPM-V-4.7-35B-A3B",
            VISION_URL,
            VISION_MMPROJ,
            "mix_q3gud_im",
            "unified or GPU memory can hold the 3-bit mix plus a vision projector",
            16384,
            True,
        ))
    if preference == "small" or pool < 8:
        return _pin_model(ModelChoice("Qwen2.5-1.5B-Instruct", SMALL_URL, "", "Q4_K_M", "under 8 GB", 4096, False))
    if preference == "balanced" or pool < 20:
        return _pin_model(ModelChoice("Qwen2.5-7B-Instruct", BALANCED_URL, "", "Q4_K_M", "8 to 20 GB, text model", 8192, False))
    return _pin_model(ModelChoice(
        "MiniCPM-V-4.7-35B-A3B",
        VISION_URL,
        VISION_MMPROJ,
        "mix_q3gud_im",
        "enough memory for the reference vision quant",
        16384,
        True,
    ))


def _asset(hw: Hardware) -> tuple[str, str]:
    os_name, arch, accel = hw.os_name, hw.arch, hw.accel
    if os_name == "darwin":
        name = f"llama-{LLAMA_TAG}-bin-macos-{'arm64' if arch == 'arm64' else 'x64'}.tar.gz"
        return name, "metal"
    if os_name == "windows":
        if accel == "cuda" and arch == "x64":
            return f"llama-{LLAMA_TAG}-bin-win-cuda-12.4-x64.zip", "cuda"
        if accel == "vulkan":
            suffix = "arm64" if arch == "arm64" else "x64"
            return f"llama-{LLAMA_TAG}-bin-win-vulkan-{suffix}.zip", "vulkan"
        if accel == "rocm" and arch == "x64":
            return f"llama-{LLAMA_TAG}-bin-win-rocm-10.0-x64.zip", "rocm"
        suffix = "arm64" if arch == "arm64" else "x64"
        return f"llama-{LLAMA_TAG}-bin-win-cpu-{suffix}.zip", "cpu"
    # linux family shares the ubuntu glibc builds
    if accel == "cuda" and arch == "x64":
        return f"llama-{LLAMA_TAG}-bin-ubuntu-cuda-12.8-x64.tar.gz", "cuda"
    if accel == "rocm" and arch == "x64":
        return f"llama-{LLAMA_TAG}-bin-ubuntu-rocm-10.0-x64.tar.gz", "rocm"
    if accel == "vulkan":
        suffix = "arm64" if arch == "arm64" else "x64"
        return f"llama-{LLAMA_TAG}-bin-ubuntu-vulkan-{suffix}.tar.gz", "vulkan"
    if arch == "arm64":
        return f"llama-{LLAMA_TAG}-bin-ubuntu-arm64.tar.gz", "cpu"
    return f"llama-{LLAMA_TAG}-bin-ubuntu-x64.tar.gz", "cpu"


def pick_binary(hw: Hardware, tag: str = LLAMA_TAG) -> BinaryChoice:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", tag or ""):
        raise ValueError("llama release tag must be a plain release name")
    filename, backend = _asset(hw)
    # Rebuild the name if the caller overrode the tag.
    filename = filename.replace(LLAMA_TAG, tag)
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{filename}"
    size, sha = lookup_engine_asset(tag, filename)
    runtime = _cuda_runtime_name(hw, tag)
    runtime_url = runtime_size = runtime_sha = ""
    runtime_bytes = 0
    if runtime:
        runtime_url = f"https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{runtime}"
        runtime_bytes, runtime_sha = lookup_engine_asset(tag, runtime)
    return BinaryChoice(
        tag=tag, url=url, filename=filename, backend=backend, source_flags=source_flags(hw),
        size=size, sha256=sha, runtime_filename=runtime, runtime_url=runtime_url,
        runtime_size=runtime_bytes, runtime_sha256=runtime_sha,
    )


def source_flags(hw: Hardware) -> list[str]:
    flags = ["-DGGML_NATIVE=ON", "-DLLAMA_BUILD_SERVER=ON", "-DCMAKE_BUILD_TYPE=Release"]
    if hw.os_name == "darwin":
        flags += ["-DGGML_METAL=ON", "-DGGML_METAL_EMBED_LIBRARY=ON", "-DGGML_BLAS=ON", "-DGGML_BLAS_VENDOR=Apple",
                  "-DGGML_CUDA=OFF", "-DGGML_VULKAN=OFF"]
    elif hw.accel == "cuda":
        flags += ["-DGGML_CUDA=ON", "-DGGML_METAL=OFF"]
    elif hw.accel == "rocm":
        flags += ["-DGGML_HIP=ON", "-DGGML_CUDA=OFF", "-DGGML_METAL=OFF"]
    elif hw.accel == "vulkan":
        flags += ["-DGGML_VULKAN=ON", "-DGGML_CUDA=OFF", "-DGGML_METAL=OFF"]
    else:
        flags += ["-DGGML_CUDA=OFF", "-DGGML_VULKAN=OFF", "-DGGML_METAL=OFF"]
    return flags


def embed_server_args(model_path: str, port: int = 8097) -> list[str]:
    """Flags for a local bge-small embeddings server.

    The weight file is bge-small-en-v1.5-q8_0.gguf. It is not shipped here.
    """
    return [
        "-m", model_path,
        "--embeddings",
        "--pooling", "mean",
        "-ngl", "99",
        "-c", "4096",
        "-np", "8",
        "-b", "4096",
        "-ub", "512",
        "-t", "8",
        "--host", "127.0.0.1",
        "--port", str(port),
    ]


def server_args(model_path: str, choice: ModelChoice, port: int = 18080, mmproj_path: str = "") -> list[str]:
    args = [
        "-m", model_path,
        "--host", "127.0.0.1",
        "--port", str(port),
        "-c", str(choice.ctx),
        "-np", "1",
        "--jinja",
    ]
    if choice.vision:
        args += ["-ngl", "99", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "--metrics", "--n-cpu-moe", "0",
                 "--cache-ram", "512", "--prio", "2"]
        if mmproj_path:
            args += ["--mmproj", mmproj_path]
    return args
