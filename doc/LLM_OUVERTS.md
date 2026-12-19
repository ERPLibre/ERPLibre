
# Open LLMs — the survey, and when it expires

This guide describes the open-weight models that can be run on a machine you
own, and the engines that serve them. It is the long form of what
`TODO › Assistant › IA › Open models` shows on one screen.

Its tables are not typed here: they are **generated** from
`script/todo/assistant/panorama.py`, which is the authority. A table copied by
hand drifts away from the data it claims to render, and documentation is where
that drift is least visible — nobody re-reads a table of numbers to check that
it is still true.

## 1. What this is, and when it expires

**This survey was taken on 2026-12-18.** That date is `DATE_RELEVE` in the
module, and it is the first thing to read, before any number below it.

A catalogue of models rots in weeks, not in years. The proof is in the survey
itself: `DeepSeek-V4.1-Flash-1214`, the build this guide lists, was published
**four days before** the survey was taken, and it is the third build to carry
that name in three months. Four days earlier, this guide would have listed a
different build under the same name, with different scores.

That is why the menu **shows the survey's age instead of hiding it**. The entry
carries the number of days, then a verdict:

| Age of the survey | What the menu says |
|---|---|
| 0 to 45 days | ✅ survey is fresh |
| 46 to 120 days | ⚠️ survey should be re-read |
| past 120 days | ⛔ survey is stale — check before trusting it |

The two thresholds are `AGE_TIEDE` and `AGE_FROID`, and they are short on
purpose: six weeks sometimes separate two generations of the same model.

**If you are reading this past those thresholds, trust the upstream sources
over these tables.** The publisher's own repository — its `config.json`, its
file sizes, its licence file — is the thing that is still true. A model card
says what a model is today; this guide says what it was on the day it was
surveyed. Where the two disagree, the guide is the one that is wrong.

Two more warnings belong here rather than further down.

**No official RAM or VRAM figure is published for any of these models**,
neither by the model cards nor by the project sites. Every hardware value in
this guide is *derived*: from verified file sizes, from the models' own
declared dimensions, and from a "quantization size plus one to two gigabytes of
margin" rule stated by a community quantizer. They are estimates, never vendor
specifications, and this guide says so each time it matters.

**The search-engine layer of the web is actively misleading on this subject.**
One widely-reproduced round-up consulted during the survey gives one model a 1 M
context where its own configuration says 262 144, invents a model that does not
exist, and quotes a 4-bit size off by a hundred gigabytes. Treat that kind of
overview as a lead to verify, never as data.

## 2. How to read the tables

Three ideas make the rest of this guide usable. Each of them is arithmetic, and
each of them contradicts something that people say about models.

### 2.1 The KV cache, and why it is the most useful column

Serving a model costs the weights **plus** a cache that grows with the
conversation. Nobody advertises it, and past a certain context length it is
larger than the model itself.

For a model with ordinary grouped-query attention, the cache costs, per token:

```text
2 (K and V)
  × the number of FULL-ATTENTION layers
  × kv_heads
  × head_dim
  × 2 bytes (fp16 or bf16)
```

Two traps live in that formula.

**Only full-attention layers count.** A hybrid model whose other layers are
linear-attention or state-space layers caches nothing in them. Multiplying by
the total layer count is the single most common way of being wrong here — for
one model in the table it would inflate the figure by a factor of eleven.

**A latent-attention (MLA) model does not have the factor of two.** Its cache
is one compressed latent vector per layer, plus the rotary dimensions, so:

```text
layers × (kv_lora_rank + qk_rope_head_dim) × 2 bytes
```

Applying the ordinary formula to an MLA model is wrong twice over: it doubles
the latent and it ignores the RoPE dimensions that must also be cached.

**A cache compressed along the sequence escapes both formulas.** One family
keeps one latent entry of 512 dimensions per four tokens in 21 of its layers,
one per 128 tokens in 20 others, plus a 128-dimension indexer entry per four
tokens; its first two layers keep only a sliding window of 128 tokens, a fixed
cost. Its cache is therefore (21 × 512 / 4 + 20 × 512 / 128 + 21 × 128 / 4) × 2
= 6 880 bytes, **6.7 KiB per token**, where reading it as ordinary latent
attention gives 48.4 — seven times too much. The same formula applied to the
family's larger sibling gives 9.62 GiB at a million tokens, the figure the vLLM
project publishes for it. The next generation of that family states 890 bytes
per token, with its main cache in FP4.

What that buys you, concretely: Apertus-8B costs 2 × 32 × 8 × 128 × 2 =
131 072 bytes, exactly **128 KiB per token**, so its native 65 536-token window
is **8 GiB of cache on top of the weights**. One latent-attention MoE in the
table costs 78 × 576 × 2 bytes, 87.8 KiB per token; a dense model with 88
layers costs **352 KiB per token**, four times as much, and its own
262 144-token window is 88 GiB of cache, more than its 4-bit weights.

The second trap is worth one figure. A 119 G mixture-of-experts in the table
has thirty-two attention heads. Counted with the ordinary formula it would cost
576 KiB per token, while its latent cache is 36 × (256 + 64) × 2 bytes =
**22.5 KiB**, more than twenty-five times less. An engine that stores the
values separately, as llama.cpp can, raises it to 40.5 KiB, still fourteen times
less.

**At a million tokens the cache can outgrow the weights.** The clearest case in
the table is a 4.7-billion-parameter model: 8.7 GiB of weights against 30.8 GiB
of cache at its 1 010 000 tokens. The cache is three and a half times the model.

### 2.2 Active parameters, not total, decide decode speed

Decoding one token means reading the parameters it activates out of memory.
The ceiling is therefore an arithmetic one:

```text
tokens per second ≤ memory bandwidth ÷ bytes read per token
```

On a machine with 273 GB/s of memory bandwidth, a **dense** 70-billion model
quantized to 4 bits reads about 40 GB per token, which caps it at 6.8 tokens
per second, and 4 to 5 in practice. A **sparse** mixture-of-experts of 229 G
total with only 10 G active reads a small fraction of itself, and its ceiling
is around 58 tokens per second — an order of magnitude apart, with the sparse
model being the *bigger* one on disk.

So: **filter on active parameters, never on the total, and never on "it
fits"**. The table's `Parameters` column gives both whenever they differ, and
the active figure is the one that predicts latency.

The ceilings in this guide are theoretical. One measurement anchors them: a
120-billion MoE with 5.1 G active was measured at **60.57 tokens per second**
decoding and 1 956 tokens per second in prefill, which is **61 % of its own
theoretical ceiling** of 99.4. Every throughput estimate here is the ceiling
scaled into that band, and is therefore derived — not a published figure.

### 2.3 Context length is not a function of model size

This is the idea that surprises people, and the table makes it visible.

A **4.7 G dense model** documents 1 010 000 tokens. A **70 G dense model** stops
at 65 536. The small one wins because only **8 of its 32 layers** are
full-attention, so its cache grows four times more slowly; the large one pays
all 80 of its layers on every token. Another model in the table keeps only
**6 attention layers out of 52** and pays 6 KiB per token, 6.0 GiB for its
1 048 576 tokens.

What actually sets a context length is (a) the positional encoding — the RoPE
base, YaRN or NTK interpolation, layers without positional encoding at all —
and (b) the attention layout, which decides whether the cache grows with the
tokens. Neither of them reads the parameter count.

### 2.4 The convention of the context column

The `Context` column carries no words, in either language, because the table is
generated once for both. A context described as "native" or "recommended"
would print in French to an English reader. The convention is therefore
made of symbols:

| What is printed | What it means |
|---|---|
| `65 536` | the native length, bare |
| `262 144 → 1,01 M YaRN` | native, then what an extrapolation reaches |
| `262 144 → 1,01 M` | native, then an extension whose method the card does not name |
| `1 048 576 (config) ⚑ 256 K` | the flag marks what the publisher actually recommends |
| `204 800 (config)` | only the configuration file asserts it |

The distinction is not cosmetic, and two facts justify it.

**An extrapolated context degrades well before its limit.** An independent
long-context benchmark evaluating 26 models across eight spans from 8 K to 1 M
measures a mean relative decline of **24.3 %** between the 8K-128K span and the
8K-1M span. The best model loses 8.5 %, the worst 60.5 %, and seven models out
of 26 change rank when the span widens — with confidence intervals of 1 to 2
points against gaps of 5 to 16, that is not noise.

**A configuration and a card can disagree, and the column says which one it
reads.** On one model family, the configuration files set 262 144 tokens while
the card announces up to a million, and explains the lower default by the
memory a longer window needs; its successor ships one build of the same model
with a configuration at 1 048 576 and another at 262 144. When a `(config)`
marker appears in the column, this is the class of situation it warns about:
read the card as well before sizing a machine.

One last consequence, worth stating plainly: **a million tokens is a capacity,
not a working window**. The same benchmark shows that dropping its entire 1 M
span saves 54.5 % of the token budget while preserving a Spearman correlation
of 0.997 against the full ranking. Secondary sources put the useful production
window between 200 and 400 K, and effective capacity is commonly cited at 60 to
70 % of the announced window.

## 3. The engines

An engine is the program that loads the weights and serves them over an HTTP
API. Seven are described here, from the easiest to install to the most
specialised.

| Name | Licence | Port | API | Formats | Platforms | Apertus minimum |
|---|---|---|---|---|---|---|
| Ollama | MIT | 11434 | /v1 + /api | GGUF + safetensors (MLX) | Linux, macOS, Windows | 0.12.6 |
| llama.cpp | MIT | 8080 | /v1 + /health | GGUF, NVFP4, MXFP4 | CPU, CUDA, Vulkan, Metal, SYCL, ROCm, OpenVINO | b6671 |
| llamafile | Apache-2.0 | 8080 | /v1 + /health | GGUF | Linux, macOS, Windows; CUDA, Metal, ROCm, Vulkan | 0.10.0 |
| mlx-lm (MLX) | MIT | 8080 | /v1 + /health | safetensors MLX INT2-INT8, MXFP4, NVFP4, MXFP8 | Apple Silicon | 0.27.1 |
| LocalAI | MIT | 8080 | /v1 + /api + /readyz | GGUF + safetensors (via backends) | Linux x86_64 + ARM64, macOS ARM64, Windows x86_64 | 3.6.0 |
| vLLM | Apache-2.0 | 8000 | /v1 + /health + /version | safetensors bf16, FP8, NVFP4, int4 | Linux + CUDA (x86_64, ARM64), ROCm; CPU avx512, ARM, Apple | 0.10.2 |
| SGLang | Apache-2.0 | 30000 | /v1 + /health | safetensors bf16, FP8, int4, GGUF | Linux + CUDA (x86_64, ARM64), ROCm; CPU | 0.5.3 |

**The `Formats` column is the decisive one.** It says which weight
repositories are usable at all, and it rules out a model far more often than
available memory does. An engine that eats only GGUF cannot load the official
safetensors; an engine that eats only safetensors cannot load a community GGUF.

### Why there is a minimum version at all: the xIELU activation

Apertus does not use the activation function everything else uses. It uses
**xIELU**, and that single fact dates support for it in every engine. An engine
released before xIELU landed in its sources does not become slow or approximate
on Apertus — it **cannot** run it. It either refuses the file with
`unknown model architecture: apertus`, or loads it and emits noise.

Below the minimum, **the download succeeds and only inference fails**. Check
the version before spending five gigabytes of traffic, not after.

The `Apertus minimum` column applies to the Apertus family only. For any other
model in section 4, the floor is whatever version added that architecture, and
the survey does not record it.

That minimum is for the v1 architecture. **Apertus v1.5 has later floors, for
text only**: llama.cpp from build `b12898`, which converts it under the same
`apertus` architecture name, and the main branch of mlx-lm, in no tag yet. vLLM
and SGLang have no v1.5 model upstream, and the publisher's card points to a
fork image of vLLM instead. No upstream engine serves its image and audio.

Three minimums in the table — Ollama's, LocalAI's and llamafile's — are
**derived from sources, not tested**: Ollama's from a diff of its tags, the two
others from the llama.cpp commit each release pins. None was confirmed by
running Apertus on that version.

### Ollama

Installs from the distribution package where one exists, and from the official
binary otherwise; there is no source package in the two largest Debian-family
distributions, so it is an archive or a third-party repository there. It
registers its own service. Its Linux archives cover x86_64 and ARM64, with a
JetPack 6 build; JetPack 5 is no longer published.

**GGUF, and safetensors through its MLX engine.** GGUF includes MXFP4 and
NVFP4. Its GGUF engine is now upstream `llama-server` itself: Ollama's own
runner and its vendored copy of the library were removed. Since 0.19, a second
engine built on MLX runs safetensors, NVFP4 included, on Apple Silicon.
Archives of that engine are also published for Linux and Windows on x86_64, but
the install script never fetches them, and none exists for Linux on ARM64.

**Minimum 0.12.6**, of 15 October 2025, and that number was established **by a
source diff, not by release notes**: the 0.12.5 tag contains no occurrence of
"apertus" or "xielu", 0.12.6 contains two and three, and it is the vendored
llama.cpp refresh that brings the activation. No release note between 0.12.3
and 0.34.0 mentions Apertus at all — searching the changelog tells you nothing.

*Strengths.* The shortest path: one command, and the
`hf.co/<repository>:<quant>` bridge opens every community GGUF with no catalogue
to maintain. It is also the engine in this list that **announces the most about
itself** — `POST /api/show` reports tools, vision and context length, where vLLM
gives only the context length — and the only one that exposes downloading over
HTTP (`POST /api/pull`), so it can be driven without a shell.

*Weaknesses and traps.* **`ollama pull apertus` returns 404.** Apertus is not
in the official library; the request to add it has been open since 2 September
2025, and the two pull requests beside it — the architecture, and Apertus 1.5
support — are still open, the second as a draft. Apertus's own guide points at a
community repository and warns, in as many words, that the team cannot support
community builds directly — and that repository's chat template is announced as
"intentionally basic", so it is not at parity with the official Jinja template
for tools and multilingual work. There is **no sharing of a model between
machines**: the two upstream issues are still open, and third-party wrappers
replicate whole models only. One last trap: its GGUF blobs for MoE models pack
experts in groups of four, and its own `llama-server` carries a compatibility
patch to read those Ollama-specific files. A stock llama.cpp, without that
patch, is the case to avoid when the two engines share one store. A dense
model such as Apertus is not affected.

**Apertus v1.5 is still out of reach by name.** Since 0.40.21, of 4 December
2026, the `llama-server` it ships is build `b12973`, past the build that added
v1.5 text support: loading an upstream-converted v1.5 text GGUF is therefore
plausible, but unverified. The parser and renderer pull request for v1.5 is a
draft that states it does not make the model runnable yet, so there is no v1.5
chat template on this side.

### llama.cpp

Installs from its upstream script — 235 lines of POSIX shell — which puts the
binary under your own account and a copy in `~/.local/bin`, **without root**,
provided that directory is on your `PATH`. The script downloads from a bucket
on the model hub and, on Linux, probes CUDA, then ROCm, then Vulkan, then the
CPU build, ARM64 included; on FreeBSD it installs the CPU build. Packages exist
in one rolling distribution and in the development and recent releases of the
Debian family.

**GGUF only**, but that now covers `NVFP4` and `MXFP4` alongside `Q2_K`…`Q8_0`
and `BF16`. No FP8 or NVFP4 safetensors.

**Minimum build `b6671`**, of 2 October 2025: `b6670`, from the same day, does
not have it, and the publishing team recommends `b6686` or newer. Below it the
message is `error loading model architecture: unknown model architecture:
apertus`.

**Apertus v1.5 needs build `b12898`**, of 1 December 2026, and for text only:
`b12897` does not have it. Image and audio are not upstream; that pull request
is open. The upstream converter keeps the full 266 752-entry input vocabulary
and records the 131 072-entry output vocabulary separately in the GGUF, under
the same `apertus` architecture name.

*Strengths.* It installs without administrative rights, as llamafile does, and
**a prebuilt CUDA binary for Linux on ARM64 exists**: every build since
`b10969`, of 14 September 2026, ships an Ubuntu CUDA 13.x archive for ARM64 with
its CUDA runtime archive beside it. The binary is unified — `llama serve`,
`llama cli`, `llama bench` — and `--jinja` is now on by default, so the chat
template embedded in the GGUF applies by itself, which is exactly the trap
Apertus sets. It is also the safest 4-bit path for a 70 G model: one `Q4_K_M`
file of 43.7 GB, where `Q6_K` at 57.9 GB arrives in pieces to reassemble.

*Weaknesses and traps.* **A distribution package is frequently older than the
minimum** — one release of a widely used distribution still ships `b5882`, which
predates Apertus support, and the failure arrives *after* five gigabytes have
been downloaded; another distribution's stable release has no package at all.
**xIELU is not on every backend from the minimum build**: CPU and CUDA got it on
2 October 2025, but WebGPU on 5 December 2025, Vulkan on 21 December 2025, Metal
on 14 April 2026, the Intel path on 15 July 2026 and OpenCL at `b12649`, on 23
November 2026 — an Intel or OpenCL target therefore needs far more than `b6671`;
check the build, not the calendar. Its **back-to-back networking is plain TCP,
with no RDMA, and gets slower as machines are added**: 20.4, then 17.2, then
15.2 tokens per second at one, two and four nodes on a large model. And **the
converter moved**: since `b12898` both Apertus model classes, v1 and v1.5, live
in `conversion/apertus.py`, no longer in `conversion/llama.py` and still less in
`convert_hf_to_gguf.py`, which has become a shell — a grep in the wrong file
concludes wrongly that the model is unsupported.

On recent NVIDIA silicon, building with `-DGGML_NATIVE=ON` and a `native` CUDA
architecture fails, and the project's own build file says so; pass the
architecture explicitly with a CUDA 13.x compiler. Its prebuilt builds also
cover OpenVINO, s390x with zDNN, Snapdragon Hexagon and OpenCL on Adreno. Two
version series coexist upstream — the `bNNNNN` builds and a semantic version —
and each semantic release carries a `nightly-tag.txt` naming its build:
`v1.0.0` is `b12359`, `v1.1.0` is `b12774`, `v1.1.1` is `b12977` and `v1.2.0`
is `b13368`. Apertus v1.5 text is therefore in `v1.1.1` and later, but not in
`v1.1.0`. **The hosting platform's "latest release" is not a build**: the
`bNNNNN` builds are flagged as pre-releases, so "latest" points to a semantic
release whose only asset is that text file. The upstream install script is not
affected.

### llamafile

A single executable, downloaded and run under your own account: no Python, no
CUDA toolkit, no administrative rights. A `.llamafile` can carry its GGUF
inside it, or the bare binary takes an external one with `-m`. Apache 2.0, with
its changes to llama.cpp and whisper.cpp under MIT.

**GGUF only**, through the llama.cpp it embeds.

**Minimum 0.10.0**, of 19 March 2026, and that number is **derived, not
tested**: the 0.10.0 notes name two llama.cpp commits, and both contain the
`apertus` architecture and xIELU on CPU and CUDA. The 0.9 line, of 2025,
predates Apertus. On Metal the activation reached llama.cpp on 14 April 2026,
after the commit 0.10.1 bundles: on a Mac, take a later release. With an older
one, that operation may fall back to the processor; this is not tested.

*Strengths.* Nothing to install. It speaks the OpenAI `/v1` routes and the
Anthropic `/v1/messages`, and answers `GET /health` (alias `/v1/health`),
`/props` and, with `--metrics`, `/metrics`. It runs on Linux, macOS, Windows 10
or later on x86_64, and FreeBSD, NetBSD and OpenBSD; x86_64 needs AVX, ARM64
needs ARMv8. The GPU paths are CUDA, Metal, ROCm with its runtime installed
separately, and Vulkan; there is no SYCL path.

*Weaknesses and traps.* **Model support is frozen per release**: a new
architecture in llama.cpp does nothing for it until a llamafile release bundles
it. Read the bundled commit in the release notes, not in the README badge,
which can lag a release. **Windows runs only executables under 4 GB**, so a
large model needs the bare binary plus an external GGUF. The bundled CUDA
library needs compute capability 7.5 or newer and leaves out the IQ
quantization kernels, whose layers then run on the processor. Linux on ARM64
with CUDA is not documented, and the 0.10 series is best-effort on AMD and on
Windows.

### mlx-lm (MLX)

Installs with `pip install mlx-lm`, or from a pinned git commit.

**MLX-quantized safetensors only** — affine INT2 to INT8, and the MXFP4, NVFP4
and MXFP8 modes — produced by `mlx_lm.convert`. This matters for Apertus more
than anywhere else: the publisher officially ships MLX INT3/INT4/INT6 for the
whole Mini family, at 2.2 / 2.6 / 3.4 GB for the 4 B, 1.0 / 1.1 / 1.3 GB for the
1.5 B and 0.3 / 0.3 / 0.4 GB for the 0.5 B.

**Minimum mlx-lm 0.27.1**, of 4 September 2025 — Apertus ran here *one day
after* its public release, because xIELU was already in the model file.

**Apertus v1.5 text is only on the main branch**: its support was merged on 15
December 2026, in a new model package that discards the vision and audio
weights, and no tag carries it — the last published release, 0.32.2, dates from
16 October 2026. Install from git and pin a commit.

*Strengths.* It is Apple's own framework, the one Ollama's second engine is
also built on. Eleven tool-call parsers ship with it and are chosen
automatically, with no flag to pass. **Tensor parallelism is the default
sharing mode** — the one that actually speeds up decoding, unlike pipeline
parallelism — over a Thunderbolt 5 RDMA transport with an announced latency
under 50 µs. Measured on a 16 GB laptop of that platform: Apertus 1.0 8B at
21.5 tokens per second for a 4.7 GB peak, and Apertus v1.1 4B at 32.1 tokens
per second for 2.9 GB.

*Weaknesses and traps.* **Its own documentation states that the server "is not
recommended for production as it only implements basic security checks"**, and
`--allowed-origins` defaults to `*`: never bind it to a public address without
a proxy in front. **The last published tag is older than the features you
want** — the tool parsers, the recent architectures and Apertus v1.5 text
support are only on the main branch — so you install from git and pin a
commit. On main each model is a package, so looking for `models/apertus.py`
there finds nothing although support is intact. Main also ships an
experimental second server, `mlx_lm.server_v2`, speaking the OpenAI and
Anthropic shapes with a `/health` that answers 503 when stalled, under the same
production warning. Tensor parallelism is
**per model**: it requires a `shard()` method in the model file, and the fix
for uneven sharding is not merged, so a number of machines that does not divide
the dimensions silently falls back to pipeline, with no speed gain. And there
is **no MLX build of Apertus 70B** from the community organisation: the only
one in existence is a third-party fine-tune of 39.7 GB, not the publisher's
original — otherwise you convert it yourself, which is straightforward since
xIELU is in place.

MLX now has a CUDA backend on Linux, but the entire served and measured path of
this survey remains the Apple one.

### LocalAI

Installs from a script that puts the binary in a system directory with `sudo`
or under your own account, or from a container image. Binaries exist for Linux
on x86_64 and ARM64, macOS on ARM64 and Windows on x86_64, with Jetson images
for CUDA 12 and CUDA 13. The script **writes no systemd unit for the server**:
it writes one only for `--worker` mode, as a systemd unit on Linux or a launchd
daemon on macOS.

**GGUF through its llama.cpp backend**, and safetensors in bf16, FP8 and NVFP4
when it delegates to its vLLM or SGLang backends, which returned in 4.3.0 for
ARM64 machines on CUDA 13 wheels.

**Minimum 3.6.0**, of 3 October 2025, and that number is **derived, not
tested**: 3.6.0 pins the llama.cpp commit of 2 October 2025, whose sources
contain the `apertus` architecture and xIELU, and 3.5.4 pins an earlier commit
with neither. Backends are separate images downloaded at run time, so the core
version alone does not guarantee the backend version: check the backend
actually pulled.

*Strengths.* One core that speaks both the OpenAI and the Anthropic API shapes,
and that can put either llama.cpp or a real vLLM behind itself depending on
what the model needs. It downloads by URI — `huggingface://`, `hf://`,
`hf.co/`, `oci://`, `ollama://`, `github://`, `http(s)://`, `file` — so any
community GGUF is reachable without a catalogue. And `GET /healthz` and
`GET /readyz` separate "started" from "ready". Since 4.9.0, authentication is
deny-by-default once API keys or database authentication are configured, with
the health routes left public.

*Weaknesses and traps.* **Its gallery contains zero Apertus entries**: the
index on the main branch is 3.7 MB, and it yields no match for "apertus" and
none for "swiss". `local-ai run apertus` therefore fails, and the
`huggingface://` form is mandatory, not a preference. Worse for a step-by-step
installer: **each backend is its own image, pulled only when a model needs
it** — a multi-gigabyte container image, a slow and fallible step that must be
counted on its own and not folded into "start the server". Whether the pull
happens when the model is installed or at its first inference is not
established. One identification
trap: it re-emits the whole of Ollama's native API and literally answers
"Ollama is running" on `/`, so in a probe ladder it must be tested **before**
Ollama; what separates them is `GET /readyz`, where Ollama returns 404.

### vLLM

Installs from a Python wheel or a container image. The CUDA wheels on the
package index cover x86_64 and ARM64. The CPU wheels (x86_64, ARM64, macOS on
ARM64) and the Intel XPU wheel are release assets of the project, not on the
index. Apple GPUs go through a separate plugin.

**safetensors**: bf16/fp16, FP8 W8A8, NVFP4 compressed-tensors, int4 w4a16,
MXFP4, and an FP8 KV cache. No GGUF in practice for these models.

**Minimum 0.10.2**, of 13 September 2025, from the pull request that added
"Apertus and XIELU" — day-zero support, shipped before the model was public.
The `apertus` tool-call parser is upstream too, with its template and its
tests.

*Strengths.* With SGLang, it **consumes the publisher's official weights
directly**. Every GGUF or MLX path depends on a community quantizer, because
the Apertus organisation publishes no GGUF at all. And batching
recovers everything a single stream loses: 20.5 tokens per second at one stream
against 368 at thirty-two on an 8 B in FP8, and 5.79 against 695 aggregated
tokens per second from 1 to 256 streams on a 49 B in NVFP4.

*Weaknesses and traps.* **It announces neither tools nor vision**: `GET
/v1/models` gives the context length as `max_model_len`, and nothing else a
client could use to choose — for the rest you assume or you try. In bf16 the 8
B weighs 16.1 GB and does not fit a 16 GB card: 24 GB is the real floor,
otherwise you want an FP8 build at 9.1 GB, which is itself only fast from
compute capability 8.9 upward. **The x86 CPU path is unusable for a beginner**:
`avx512f` is recommended and `avx2` gives only a limited feature set, prebuilt
wheels for both exist since 0.17.0, an `LD_PRELOAD` has to be found by hand,
and the torch tree weighs several gigabytes — and a virtual machine with the
default CPU model does not even expose `avx512` to the guest, so test the
processor flags before offering vLLM on a target without a GPU. On ARM the CPU
path needs only NEON, with prebuilt wheels since 0.11.2.

> ⚠️ **The optional fused xIELU CUDA kernel is not to be installed.** It lives
> in a repository with **no licence at all** — no `LICENSE` file, the hosting
> platform reports `license: None`, and there is no package on the index. A
> free-software project cannot ship it. The pure-PyTorch fallback is automatic
> and correct; it costs speed and nothing else.

Three more facts about this engine. **Apertus v1.5 is not upstream**: the model
registry of 0.35.0, of 8 December 2026, and of the main branch knows only the
v1 class; the model pull request, open since 31 July 2026, is approved and
labelled ready but missed that release; and the claim to the contrary that
circulates in research summaries is false — what is upstream is the *tool
parser*, not the model. The official path remains the publisher's container
image of a pinned fork, published for amd64 and arm64.

**`--dtype float16` crashes on Apertus 1.0** at the MLP down-projection, with
`expected m1 and m2 to have the same dtype`: the xIELU parameters are created
in bf16 whatever type is requested, and `float32` silently loads them
truncated. The fix was merged on the main branch on 17 December 2026 and is in
no release yet; keep the default type, bf16 for these weights, or a quantized
build.

And on the ARM64 wheel, one quantization extension carries cubins for one
compute capability only; both of the load-time guards pass anyway, so the
failure arrives late, at kernel launch. A compressed-tensors NVFP4 checkpoint
without a transform scheme escapes that hole, its matrix kernels coming from a
library that does carry the right target.

### SGLang

Installs with `pip install sglang`: Python 3.11 or newer, and a CUDA 13 driver
and toolkit, `nvcc` included. CUDA wheels exist for x86_64 and ARM64. Its
documentation also covers ROCm, Intel XPU, Ascend NPU, TPU, Jetson, Apple Metal
and server processors. It listens on 127.0.0.1, port 30000, by default.

**safetensors** in bf16, FP8 and AWQ/GPTQ int4, and GGUF. Its code marks MXFP4
as MoE-only, so it does not apply to a dense model such as Apertus. The code
also lists NVFP4 (`modelopt_fp4`), but two earlier versions refused to serve an
NVFP4 build and 1.0 is not re-tested: the table leaves NVFP4 out until it is.

**Minimum 0.5.3**, of 6 October 2025, whose notes carry the pull request that
added Apertus with its xIELU activation. There is no v1.5 model: the SGLang
block on the Apertus v1.5 card is the hub's generic snippet, not a publisher
recipe.

*Strengths.* Batching and speculative decoding are one flag away: batching
takes it from 20.5 to 368 tokens per second on an 8 B in FP8. Beside the OpenAI
routes (`/v1/chat/completions`, `/v1/completions`, `/v1/models`,
`/v1/responses`) it serves the Anthropic `/v1/messages`, and it exposes
`/health`, `/health_generate`, `/ready` and `/get_model_info`.

*Weaknesses and traps.* **CUDA 13 with its compiler is a hard requirement.**
**1.0 breaks 0.5 command lines**: the options deprecated during the 0.5 series
are gone, a setting it cannot honour now stops startup, and the admin routes
need `--admin-api-key`.

## 4. The open models

Twenty-nine entries. The order answers the question a reader asks, not a
ranking: Apertus first, because it is this repository's subject; then what
**runs** on a modest machine, from the smallest up by total parameters; then
what **does not fit**, from the least oversized to the most, so that the wall is
visible instead of being guessed at.

| Name | Publisher | Parameters | Context | Licence | Weights | KV cache/token |
|---|---|---|---|---|---|---|
| Apertus-8B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 8.05 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | bf16 16.1 GB · FP8 9.1 GB · NVFP4 6.1 GB | 128.0 KiB (2·32·8·128·2) |
| Apertus-70B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 70.6 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | 4 bits 39.9 GB · FP8 72.8 GB · bf16 141.2 GB | 320.0 KiB (2·80·8·128·2) |
| Apertus v1.1 Mini (0.5B, 1.5B, 4B) | Swiss AI Initiative (EPFL / ETH / CSCS) | 0.5 / 1.5 / 4 G dense | 4 096 (x3) | Apache-2.0 + USAGE_POLICY | 4B 7.7 GB · 1.5B 3.0 GB · 0.5B 1.1 GB | 96.0 / 32.0 / 20.0 KiB (4B / 1.5B / 0.5B) |
| Apertus-v1.5-8B | Swiss AI Initiative (EPFL / ETH / CSCS) | 8.90 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | bf16 18.4 GB · FP8 11.4 GB · NVFP4 9.0 GB | 128.0 KiB (2·32·8·128·2) |
| Apertus-v1.5-70B | Swiss AI Initiative (EPFL / ETH / CSCS) | 72.0 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | W4A16 43.0 GB · FP8 76.2 GB · bf16 144.6 GB | 320.0 KiB (2·80·8·128·2) |
| Qwen3.5-4B | Alibaba (Qwen) | 4.66 G dense (multimodal) | 262 144 → 1.01 M YaRN | Apache-2.0 | bf16 9.3 GB (8.7 GiB) | 32.0 KiB (2·8·4·256·2) |
| gpt-oss-20b | OpenAI | 20.9 G · act. 3.6 G (MoE) | 131 072 | Apache-2.0 | MXFP4 13.8 GB · GGUF 12.1 GB | 48.0 KiB (2·24·8·64·2) |
| Qwen3.8-27B | Alibaba (Qwen) | 27.8 G dense (multimodal) | 262 144 → 1 M YaRN | Apache-2.0 | Q4 17.6 GB · NVFP4 21.9 GB · FP8 30.9 GB · bf16 55.6 GB | 64.0 KiB (2·16·4·256·2) calc. |
| Nemotron 3.5 Lightning 30B-A3B | NVIDIA | 31.6 G · act. 3.5 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 18.9 GB · NVFP4 21.6 GB · Q8_0 33.6 GB · bf16 65.8 GB | 6.0 KiB (2·6·2·128·2) |
| Kimi-Linear-48B-A3B-Instruct | Moonshot AI | 49.1 G · act. ~3 G (MoE) | 1 048 576 | MIT | bf16 98.3 GB · Q8_0 52.2 GB · Q4_K_M 30.1 GB | 7.9 KiB (MLA 7·576·2) |
| Qwen4-35B-A3B | Alibaba (Qwen) | 35 G · act. 3 G (MoE) · 56.8 G | 1 048 576 | Apache-2.0 | Q4_K_M 32.9 GB · NVFP4 46.9 GB · FP8 60.2 GB · bf16 113.6 GB | 20.0 KiB (2·10·2·256·2) |
| Nemotron 3.5 Bolt 74B-A9B (24GB) | NVIDIA | 74.9 G · act. ~9 G (MoE) | 262 144 | OpenMDW-1.1 | 2 bits 24.1 GB · GGUF 22.0 GB · bf16 149.8 GB | 8.0 KiB (2·8·2·128·2) |
| Mistral 5 Nano (NemoChonk-Nano-95B-A7B-Preview) | Mistral AI | 95.2 G · act. 6.7 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | IQ2_M 37.0 GB · MXFP4 59.9 GB · MXFP4+FP8 63.3 GB | 8.0 KiB (2·8·1·256·2) |
| gpt-oss-120b | OpenAI | 116.8 G · act. 5.1 G (MoE) | 131 072 | Apache-2.0 | MXFP4 65.2 GB · GGUF 63.4 GB | 72.0 KiB (2·36·8·64·2) |
| Mistral-Small-4-119B-2603 | Mistral AI | 119 G · act. 6.5 G (MoE) | 8 192 → 1 048 576 YaRN (config) ⚑ 256 K | Apache-2.0 | IQ4_XS 58.1 GB · NVFP4 70.8 GB · FP8 120.9 GB | 22.5 KiB (MLA 36·320·2) |
| Nemotron 3.5 Super VL 120B-A12B | NVIDIA | 124.5 G · act. ~12 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 72.1 GB · NVFP4 75.0 GB · Q8_0 128.5 GB · bf16 248.9 GB | 8.0 KiB (2·8·2·128·2) |
| Mistral-Medium-3.5-128B | Mistral AI | 127.7 G dense (Devstral Small 2: 24 G dense) | 262 144 | Modified MIT | Q4_K_M 74.9 GB · FP8 133.6 GB · Devstral Small 2 Q4 15 GB | 352.0 KiB (2·88·8·128·2) |
| Qwen3.8-Flash-Next | Alibaba (Qwen) | 125 G · act. 6 G (MoE) · 180 G | 262 144 → 1 M YaRN | qwen-community-1.0 | IQ4_XS 93.7 GB · NVFP4 132.7 GB · FP8 185.5 GB · bf16 360.0 GB | 24.0 KiB (2·12·2·256·2) |
| MiniMax-M2.7 | MiniMax | 228.7 G · act. 10 G (MoE) | 204 800 (config) | MiniMax M2.7 Non-Commercial License | UD-IQ4_XS 108.4 GB · NVFP4 139.9 GB · FP8 230.1 GB | 248.0 KiB (2·62·8·128·2) |
| DeepSeek-V4-Flash-0731 | DeepSeek | 304.2 G · act. ~13 G (MoE) | 65 536 → 1 M YaRN | MIT | FP4+FP8 166.9 GB · NVFP4 175.6 GB · IQ3_XXS 104.2 GB · IQ2_XXS 90.9 GB | 6.7 KiB ((21·512/4 + 20·512/128 + 21·128/4)·2) |
| GLM-5.3-Flash | Z.ai / Zhipu (zai-org) | 321.3 G · act. 18 G (MoE) | 1 048 576 | MIT | FP8 328.3 GB · NVFP4 204.4 GB · IQ3_XXS 120.4 GB · IQ2_XXS 101.8 GB | 11.0 KiB (MLA 11·512·2) |
| Mistral 5 Flash (NemoChonk-Flash-422B-A24B-Preview) | Mistral AI | 422.1 G · act. 24.1 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | Q3_K_M 210.6 GB · MXFP4_MOE 233.5 GB · MXFP4+FP8 258.3 GB | 12.0 KiB (2·12·1·256·2) |
| MiniMax-M3.1-Flash | MiniMax | ~428 G · act. ~23 G (MoE) | 1 048 576 | minimax-community | UD-IQ3_XXS 160.0 GB · UD-Q3_K_XL 194.0 GB · NVFP4 250.1 GB | 120.0 KiB (2·60·4·128·2) + 15.0 KiB (60·128·2, inf.) |
| GLM-5.3 | Z.ai / Zhipu (zai-org) | 744 G · act. 40 G (MoE) | 1 048 576 | license:other « glm-5.3 » | IQ1_S 216.7 GB · IQ3_XXS 281.7 GB · IQ4_XS 365.3 GB · FP8 755.6 GB | 87.8 KiB (MLA 78·576·2) |
| DeepSeek-V4.1-Flash-1214 | DeepSeek | 763.2 G · act. 16 G (MoE) | 65 536 → 1 M YaRN | MIT | IQ1_S 233.0 GB · IQ2_XXS 300.5 GB · FP4+FP8 510.3 GB | 0.87 KiB (890 B, FP4) |
| Kimi K2.7-Code | Moonshot AI | 1 000 G · act. 32 G (MoE) | 262 144 | Modified MIT | 595.2 GB (INT4) · UD-IQ1_M 303.9 GB | 68.6 KiB (MLA 61·576·2) |
| Mistral-Large-4-1T-A52B | Mistral AI | ~1 000 G · act. 49 G (MoE) | 512 → 1 048 576 YaRN (config) | Mistral Ecosystem Open-Weight License | IQ1_S 233.0 GB · NVFP4 610.0 GB · Q4_K_M 634.8 GB | 70.9 KiB (MLA 63·576·2, inf.) |
| Qwen3.8-2.4T-A95B | Alibaba (Qwen) | 2 446 G · act. 95 G (MoE) | 262 144 → 1.01 M | qwen3.8-max | UD-Q1_0 397.3 GB · UD-IQ4_XS 1 310.9 GB · FP8 2 496.1 GB | 92.0 KiB (2·23·4·256·2) |
| Kimi K3.1 Pro | Moonshot AI | 2 800 G · act. 104 G (MoE) | 1 048 576 | Kimi K3.1-Pro License (Modified MIT +) | MXFP4 1 561.3 GB · NVFP4 1 605.1 GB · IQ1_S 592.7 GB | 27.0 KiB (MLA 24·576·2) + 3.1 KiB (24·132, inf.) |

### 4.1 The Apertus family

Five entries, one publisher, and a clean split between what runs today and what
does not.

**Apertus-8B-Instruct-2509 is the one to pin for this repository.** It is 8 053
338 176 parameters, dense, 32 layers, 65 536 tokens of context, Apache-2.0 and
not gated. It is the only Apertus that is genuinely comfortable: 15.0 GiB in
bf16, its full window on one machine, and **every surveyed engine serves it
unpatched**. In bf16 it does not fit a 16 GB card — 16.1 GB of weights alone —
so the realistic floor is a 24 GB card, or the FP8 build at 9.1 GB, which is
only fast from compute capability 8.9. Its chat template is the trap: unusual
special tokens plus a mandatory developer block, and when it is misapplied the
raw control tokens leak into the visible answers.

Its licence deserves one careful sentence. It is Apache-2.0, but a usage policy
ships beside the licence file, carrying an indemnification obligation and a
recommendation to re-download a fingerprint filter twice a year. "Apache-2.0,
nothing else to read" would be wrong.

**Apertus-70B-Instruct-2509 is a different kind of machine.** Same family, 80
layers, same 65 536-token window, 320 KiB of KV per token — so its full window
costs 20 GiB of cache on top of the weights. A 4-bit quantization fits one
machine with room to spare at 39.9 GB, but being dense it rereads all of it per
token: a 6.8 tokens per second ceiling, 4 to 5 in practice. In bf16 it fits no
single 128 GB machine at all — 131.5 GiB of weights against a usable budget of
about 115 GiB — and fails even at zero context; two machines carry it
comfortably at about 75.8 GiB per node.

Three warnings about its builds, and all three are about community
quantizations. **No quantization of any Apertus is official** — the publisher
ships no FP8 and no quantized checkpoint for either size — so everything usable
on recent hardware is community-made and not validated by the publishing
institutions. One widely-downloaded "dynamic 4-bit" build **weighs 114.4 GB and
not 40**: its dynamic scheme left 52.5 G of parameters in bf16 against only
18.6 GB of 4-bit payload, and the name misleads. And two repositories from the
same author, one labelled NVFP4 and one NVFP4A16, are **the same model to the
byte** at 42.80 GB each: do not download both.

**The Apertus v1.1 Mini family — 0.5 B, 1.5 B, 4 B — is the small-machine
answer, and its context is the wall.** All three declare **4 096 tokens**, and
nothing in their configuration scales that: the 4 B and the 1.5 B use a default
rotary type with no scaling at all. For a coding assistant, 4 096 tokens is
fatal. What you get in exchange is that the whole family, six repositories of
full weights, is resident together in 21.8 GiB, the cache is a non-issue at
96 / 32 / 20 KiB per token, and the ceilings are 35.7, 90 and beyond 150 tokens
per second going down the sizes.

Their quantizations carry a platform trap: **nine of the ten official ones are
MLX builds**, hence Apple-only and useless on an ARM machine with an NVIDIA
GPU; the tenth, the only NVFP4, covers the 1.5-billion model alone. And the
largest Mini has **no NVFP4 build at all**, official or community.

One curiosity that looks like a packaging error and is not: the 0.5 B base
repository (0.9 GB) is *smaller* than its instruction-tuned sibling (1.1 GB).
The instructed one declares tied word embeddings in its configuration but ships
an untied output head, and the 131 072 × 1024 table is the 0.3 GB of
difference. For every other pair in the family, base and instructed are
identical to the byte.

**Apertus v1.5, in both sizes, is gated, and served upstream for text only.**

First, **the repositories are gated**. Approval is automatic on a click, but an
account is required, along with accepting the acceptable-use and privacy
policies and filling in a company field and an institutional email address. An
anonymous fetch of the configuration returns "Access to model … is restricted"
— which is a 401 that nobody expects on a remote machine part-way through an
install. Ungated mirrors exist, and they bypass the policy the official
repository requires.

Second, **the multimodal model still needs a fork**. vLLM's registry knows only
the v1 class: the upstream model pull request has been open since 31 July 2026,
its predecessor was closed without merging, and it missed the 0.35.0 release
although approved, so the official serving path remains a pinned fork shipped
as a container image for amd64 and arm64. The transformers library, on the
other hand, carries the architecture since 5.24.0, of 21 November 2026 — the
model card still says the opposite. The Ollama issue is open.

Third, **text now has upstream paths**. llama.cpp converts and serves v1.5 text
from build `b12898`, under the same `apertus` architecture, and mlx-lm has it
on its main branch since 15 December 2026, in no release yet. Both drop the
image and audio towers, which no upstream engine serves.

**Not every v1.5 GGUF is equal.** The upstream converter keeps the full 266
752-entry input vocabulary and stores the 131 072-entry output vocabulary
separately; the earlier `-text-` GGUFs, made before it existed, truncate the
input vocabulary to 131 072. None of the large community quantizers has
published a GGUF of the official, gated repositories, so converting it yourself
is the normal path — though a v1.5 fine-tune converted upstream by one of them
shows that the pipeline works.

What v1.5 buys: 262 144 tokens instead of 65 536, a full slot at 49.1 GiB for
the 8 B, and Apertus's only multimodal path. For the 70 B, the full 262 144 fits
on one machine only with an fp8 cache, 40 GiB of it. The one community build
that ships calibrated fp8 cache scales adds 40 GiB of weights, leaving about 35
GiB of the 115 GiB budget; the NVFP4 build fits with about 27 GiB to spare and
the FP8 build with 4, on an uncalibrated cache. The irony worth seeing before
committing is that the calibrated build sits on the *least* supported software
path of all. Also note that one of its NVFP4 builds is not uniform: its own
configuration declares a mixed-precision scheme, NVFP4 on the feed-forward
projections and FP8 on attention, which is why it weighs 51.5 GB instead of
about 43. The technical report explains the choice: partners' tests it cites
found that NVFP4 on attention gives NaN logits on the 8 B, attributed to the
quadratic term of xIELU, while FP8 W8A8 is near-lossless.

**The technical report now exists**: arXiv:2610.15542, submitted on 11 October
2026, and every figure in it is self-reported. Code, at pass@1 with thinking
disabled: HumanEval 68.8 and MBPP 51.8 for the 8 B, 70.3 and 61.4 for the 70 B
(section 6.4). Long context: RULER at 256 K gives 50.5 for the 8 B and 45.6 for
the 70 B, HELMET at 128 K gives 23.1 and 42.1 — the full window is reachable,
not equally usable. Thinking is a chat-template flag, not a separate model. The
released 8 B is the output of a final charter-alignment stage; the released 70
B stops one stage earlier, after preference alignment. Pre-training added 4 T
tokens for the 8 B and 2 T for the 70 B. Base checkpoints of both sizes, gated
likewise, have been published since 23 September 2026.

### 4.2 What runs on a modest machine

"Modest" here means three tiers, and the honest way to read them is by the
memory you actually have, not by the parameter count.

**A laptop or a small server — under 24 GB.** The Apertus Minis, the Apertus 8B
in a 4-bit GGUF, and one dense 4.7 G model that is in this catalogue for what
it proves rather than for what it does. That model documents 1 010 000 tokens
at under five billion parameters under Apache-2.0 — the same window as a model
five hundred times its size — because only 8 of its 32 layers are
full-attention. The inversion to look at is that its 8.7 GiB of weights carry
30.8 GiB of cache at that window, three and a half times the model, and
being dense it tops out near 34 tokens per second, with no coding benchmark
published. Keep it for the demonstration.

Also in this tier, the small sibling of a code-specialized family: 14 to 15 GB
in 4-bit for roughly 12 to 14 tokens per second at 0.680 on a self-reported
patch benchmark, under Apache-2.0, with 160 KiB of cache per token. Its
publisher has released no small successor, so it remains the defensible fallback
when you want a small dedicated coding model and a clean licence.

Two more entries sit at the top of this tier. One is a 20.9 G / 3.6 G-active MoE
under plain Apache-2.0, shipped in MXFP4 at 13.8 GB (12.8 GiB): its full 131
072-token window adds 6.0 GiB of cache, 3.0 GiB on an engine that honours its
sliding window, so it holds that whole window on a 24 GB card, and vLLM,
llama.cpp, Ollama and LocalAI all serve it. Its publisher reports 0.607 on a
patch benchmark at maximum reasoning effort; a competitor's harness gives it
0.152 on Terminal-Bench 2.1, against 0.246 for the million-token hybrid of the
next tier. The other is a 74.9 G / ~9 G-active hybrid whose experts are
quantized to 2 bits, so that it ships at 24.1 GB, 22.0 GB as GGUF: its publisher
measures 0.510 on Terminal-Bench 2.1 for that build against 0.539 in bf16, the
only sub-4-bit task score in this guide and a self-reported one (section 6.3).
On a 24 GB card its GGUF leaves under 2 GiB for the cache; on a 128 GB machine
the 124.5 G hybrid of the next tier dominates it.

**A single large machine — roughly 117 GiB usable.** This is where the
catalogue becomes interesting, and where the active-parameter rule does all the
work.

A comfortable Apache-2.0 fit is a 119 G mixture-of-experts with only 6.5 G
active: 65.9 GiB on one machine in NVFP4, about 45 GiB genuinely free after
overhead, and an arithmetic ceiling near 70 tokens per second. Its card
recommends 256 K; its configuration declares 1 048 576 through a factor-128
YaRN from 8 192. Its cache is latent, 22.5 KiB per token, so the recommended
window costs 5.6 GiB and the configuration's million costs 22.5 GiB. The whole
declared window fits in the memory left free, but it is an extrapolation, to be
measured before it is trusted. Its weak points are elsewhere: no usable coding
score, because its cards render their figures as images, and no entry in the
Ollama library, so vLLM or llama.cpp it is.

A newer mixture-of-experts from the same publisher, 95.2 G with 6.7 G active
and shipped as a preview, takes the cache rule further. Of its 72 sub-layers,
only 8 are sparse-attention layers with a single key-value head; 32 are
linear-attention layers with a fixed state. A token therefore costs 8 KiB and a
million tokens 8 GiB, on top of 55.8 GiB for its 59.9 GB MXFP4 build. A third
party measured 36.14 tokens per second decoding and about 1 046 in prefill on
this class of hardware, with 52.6 GiB resident at 262 144 tokens and three
needles out of three retrieved at 253 K. That run used a fork of llama.cpp and
a smaller MXFP4_MOE build without the image projector or the multi-token head.
Its costs are those of a preview. No released engine version loads it:
llama.cpp only on its development branch, and vLLM only through the publisher's
fork, which does not list this silicon. Nothing has been measured beyond 253 K.
Its coding figure, 31.1 on an agentic index, comes from the publisher's card
and is not on the index author's own page. And its licence, a modified MIT,
requires a separate licence for a hosted model service or above 1 billion
dollars of revenue over twelve months. Pin the repository and the revision.

The fastest thing actually verified on this class of hardware is a 116.8 G MoE
with 5.1 G active, shipped natively in MXFP4 at 65.2 GB (60.8 GiB): 1 956 tokens
per second in prefill, 60.57 decoding, Apache-2.0, and its announced window fits
with room to spare. Half of its 36 layers use a 128-token sliding window, so its
full 131 072 tokens cost 9.0 GiB of cache on an engine that ignores the window
and 4.5 GiB on one that honours it, about 70 GiB all told at worst. Its weakness
is that same window: 131 072 tokens is half of what an agent working across a
repository asks for, and its publisher has released no open general-purpose
model since 5 August 2025, only safety classifiers and research releases. Its
publisher reports 0.624 on a patch benchmark at maximum reasoning effort, and a
competitor running another harness measured 0.419: section 6.1 in two numbers.
Superseded as a main agent, excellent as fast local completion and as a tool
caller.

Two hybrid models make long context nearly free in memory. One keeps 6 attention
layers out of 52 and costs 6 KiB per token — 6.0 GiB for its 1 048 576 tokens —
and its publisher validates that million on this class of hardware: 26.1 GiB all
told with NVFP4 weights and a bf16 cache, under a permissive licence. The other
is the first open Qwen4. It keeps 10 full-attention layers out of 40 at 20 KiB
per token, and its 1 048 576 tokens are **native**: its configuration carries no
YaRN entry at all. The whole window costs 20.0 GiB of bf16 cache, 76 GiB all
told with its FP8 weights. Its 20 KiB is a floor: the sparse-attention indexer
keeps a small key cache of its own, which the publisher does not cost. Both come
with a caveat. The first is a modest coder, 0.24 on an independent terminal
benchmark, and on this hardware its NVFP4 weights run through weight-only W4A16
kernels rather than native FP4; it replaces a predecessor of identical geometry,
which the same independent run puts at 0.07 and which has left the table. The
second is called 35B and weighs 56.8 G, because a 20 G n-gram table comes on top
of the experts, and serving it with vLLM needs a build that is not yet released
at this survey; llama.cpp and Ollama already load it.

On a GB10-class machine, the vLLM recipe for that Qwen4 runs the FP8 checkpoint
with `--gpu-memory-utilization 0.75` and an fp8 KV cache, which halves the
cache to 10 GiB at a million tokens. It also needs an R595 or later driver for
the vision encoder. The recipe places 39.7 GB of weights on the GPU and the
20.5 GB n-gram table in host memory. On unified memory both draw from the same
pool, so the totals above still hold. Its reference tokenizer needs
`trust_remote_code`, and its reasoning is preserved across turns by default:
pass `reasoning_content` back, as section 4.3 explains for another model.

The largest Qwen that fits one machine is a 125 G / 6 G-active hybrid: 87.3 GiB
of weights in a 4-bit GGUF, plus 12.0 GiB of fp8 cache at 1 048 576 tokens. A
bf16 cache brings the total to 111.3 GiB, too tight once activations and graphs
are counted, so switch the cache to fp8. It carries **the best independent
terminal score of anything that fits one machine**, 0.861. Its first cost is a
house licence. Unlike its Apache-2.0 siblings, it requires a separate agreement
for any commercial model-serving or AI-assistant business, whatever the revenue;
internal use is exempt. Its second cost is that its million tokens is a YaRN
extrapolation from 262 144, which the 35 G Qwen4 above no longer needs.

A 124.5 G / ~12 G-active hybrid also holds a million tokens on one machine,
natively: its configuration declares 1 048 576 and its publisher validates that
span on this class of hardware. NVFP4 weights of 75.0 GB plus 8.0 GiB of bf16
cache come to 77.8 GiB all told, and it reads text, images and video. Every
coding figure is the publisher's (0.628 on Terminal-Bench 2.1 for the NVFP4
build), and the publisher's own comparison table, in bf16, puts the 125 G hybrid
above at 0.858 against 0.607 on that benchmark. Its recipe for this hardware
asks for a nightly engine image, a single sequence and `--gpu-memory-utilization
0.75`. It replaces the previous generation of the same language geometry,
heavier in NVFP4 at 80.3 GB.

The 125 G Qwen's dense 27 G sibling is worth its own sentence, because it
teaches the rule. It punches far above its size: 0.798 on the independent
terminal benchmark, where its own card reports 0.730. Every one of its
quantizations fits easily. Its attention is hybrid too: only 16 of its 64 layers
are full-attention, so its whole native window costs 16 GiB of cache. And it is
**disqualified on throughput anyway**. Its near-twin was measured at 12.63
tokens per second on one node, below comfortable interactive speed, because
dense means all 27.8 G are read for every token. Its best use is as a quality
reviewer in bf16 while a fast sparse model does the bulk of the work.

One 49 G research model fits comfortably at 98.3 GB in bf16, with about 3 G
active and a ceiling near 90 tokens per second. Only 7 of its 27 layers are
latent attention; the other 20 are linear (KDA) and keep a fixed-size state
instead of a growing cache. Its million-token context is therefore native: the
latent layers carry no positional encoding, so there is no YaRN stretch. That
million costs 7.9 GiB of cache, plus a constant recurrent state of about 40 MiB
per sequence. All its figures are self-reported: 45.7 on LiveCodeBench v6 for
coding, and 94.8 on RULER at a million tokens. llama.cpp loads it, and
community GGUFs bring it down to 30.1 GB in 4-bit. Keep it for what it
demonstrates: linear attention degrades *gracefully*, gaining ranks as the
evaluated span widens.

One 229 G MoE with 10 G active fits one machine **for its weights only**. Its
4-bit build weighs 108.4 GB. The roughly 14 GiB left of the 115 GiB budget buy
about 59 K tokens of a cache that costs 248 KiB per token. That is under a third
of its own 204 800-token window, whose full cost is 48.4 GiB in bf16 and 24.2
GiB in fp8. Two more facts weigh on it. First, its licence is
**non-commercial**: any commercial use needs the publisher's prior written
authorization. The "Modified MIT" label that circulates comes from a community
quantization's card, not from the publisher. Second, the 0.802 SWE-bench
Verified often quoted under its name is its predecessor's self-reported figure.
On the independent terminal benchmark it scores 0.487.

**No model whose publisher names a successor remains in the table, apart from
Apertus 2509, kept on purpose.** Two earlier 35 G Qwen mixtures-of-experts have
left it: the Qwen4 model above has exactly their attention geometry — 40 layers,
10 full, 2 KV heads of 256 — hence the same 20 KiB per token, and their context
arithmetic carries over unchanged, with a native million in place of a YaRN one.
A 123 G dense coding model has left it too, replaced by its publisher's
successor.

That successor, a 128 G *dense* multimodal model, is now the coding line of its
publisher, which names it the successor of all its earlier code-specialized
models: 0.776 on a self-reported patch benchmark against 0.722 for the 123 G
dense model it replaces, built on the same 88-layer frame. It is the perfect
illustration of the rule: it fits on one machine at 74.9 GB in 4-bit, and it is
disqualified anyway by a 3.6 tokens per second arithmetic ceiling. One community
measurement on this class of hardware, with NVFP4 weights and a
speculative-decoding head at a 16 K context, ranges from about 2.8 tokens per
second on mathematics to 9.1 on long code. Its cache is the dearest in the
catalogue, 352 KiB per token: the full 262 144-token window costs 88 GiB in
bf16, more than the weights. After a 4-bit build, the roughly 47 GiB left on one
machine buy about 140 K tokens in bf16; only an fp8 cache holds the full window.
Its licence is a modified MIT that grants no rights above 20 million dollars of
consolidated monthly revenue. GGUF builds made before a fix to its configuration
degrade long context, so check the date of the file. **"It fits" is not a
criterion.**

**Two machines — about 251 GB.** Four models earn this tier, and the first two
now reach a single machine below four bits. One is a 304 G / 13 G-active MoE
under MIT, and it is **the only entry measured across two directly linked
machines of this class**: 52.87 tokens per second decoding. An independent
evaluator measures it at 0.670 on a terminal benchmark where its card says
0.827. Its cache is compressed along the sequence (section 2.1), 6.7 KiB per
token, so its 3-bit build at 97.1 GiB holds the full million-token window on one
machine, 103.8 GiB all told — at a quality nobody has measured. Its other costs
are honest: its time-to-first-token at 131 K was measured at 89.36 s, and its
million tokens is a factor-16 YaRN stretch of a base trained at 64 K, so aim at
128 to 256 K as a working window.

The other is a 321 G / 18 G-active multimodal MoE, also MIT, and it is the
clearest illustration of section 6.1: the same independent evaluator puts it 4.1
points **below** the previous model on one version of the terminal benchmark
(0.629 against 0.670), and twice as high on the next version (0.374 against
0.187). Its configuration gives 11 latent-attention layers out of 45, the other
34 being linear layers with a fixed state, hence 11.0 KiB per token. Its 3-bit
build at 112.1 GiB leaves about 2.9 GiB of the 115 GiB budget, roughly 275 K
tokens of bf16 cache; its 2-bit build at 94.9 GiB holds the full million. One
published single-machine measurement gives 17.72 tokens per second decoding at
concurrency 1, in a 2-bit build with a 65 536-token context. Read section 6.3
before taking either road.

A third, at ~428 G with ~23 G active, is the first checkpoint of its family
whose experts are *trained* in NVFP4 rather than quantized after the fact. The
official build weighs 250.1 GB, which fills two machines and leaves nothing for
the cache. Even its 1-bit build, at 129.4 GB, exceeds one machine. Only
community 3-bit builds leave room on two machines:
- At 160.0 GB, a full million-token window fits in an fp8 cache. That cache
  takes about 72.5 GB at roughly 67.5 KiB per token in fp8 (135 KiB in bf16, of
  which 15 KiB is an index key inferred from the configuration).
- At 194.0 GB, the build fits two machines but not that window.

Both builds are on the unmeasured road of section 6.3. The model is **not
recommended**, for two reasons:
- With 23 G active, it should decode about half as fast as the 10 G sibling
  above.
- Its coding figures do not hold up. It reports 0.381 itself on version 4.0 of
  the terminal benchmark, in a harness of the publisher's choosing, against
  0.253 measured independently on that same version (0.258 on 4.1).

Despite the "Flash" in its name, it is not a small model. It is its predecessor
retrained in NVFP4, with the same 60 layers, 4 KV heads and 128 experts, and the
predecessor's card now names it as successor. Its licence permits commercial use
with a "Built with" notice, and requires written authorization above 20 M USD of
annual revenue.

A fourth, the large sibling of the 95.2 G preview above at 422.1 G with 24.1 G
active, sits in the same place for the same reason. It fits two machines only
through a community GGUF, 233.5 GB against 251 GB; the official 258.3 GB build
and the reference MXFP4 conversion at 255.1 GB both overflow, and the image
projector adds 3.4 GB. Its cache is tiny for its size, 12 KiB per token and 12
GiB for a million tokens, and its agentic coding score of 43 is confirmed by an
independent index. No throughput has been published for it on any class of
hardware. Not recommended either, and a preview: pin the revision.

### 4.3 What does not fit at all

Six entries, and they are in the table on purpose: the wall should be visible,
not guessed at. All six are strong, all six are open, and none of them runs on
two machines — except, for three of them, in 1- or 2-bit builds whose quality
nobody has measured.

A 744 G model with 40 G active needs **365.3 GB in its 4-bit build** against a
251 GB ceiling for two machines, and its 3-bit build at 281.7 GB still
overflows; only a 1-bit build at 216.7 GB and a 2-bit one at 238.6 GB pass, at
a quality nobody has measured. Its card gives 0.882 on a terminal benchmark
inside one coding agent; an independent evaluator measures 0.715 in another
harness, and 0.389 on the benchmark's next version, ahead of the 0731 and 1017
DeepSeek Flash builds (0.187 and 0.318). Its licence is the MIT text plus one
clause: an operator of a hosted model service with more than 10 billion US
dollars of revenue over twelve months must pass the publisher's security review
before commercial use. Its predecessor and its own smaller sibling are plain
MIT — if licence purity matters, pin the older version or take the sibling.

The DeepSeek model of this wall, 763.2 G with 16 G active when decoding and 8 G
in prefill, is **MIT-licensed and does not fit in memory**: its native weights,
with the experts already in FP4, weigh 510.3 GB, and its smallest build, 1-bit
at 233.0 GB, is the one that fits two machines. It also carries the smallest
cache in the catalogue: its publisher states 890 bytes per token, so a million
tokens costs 0.87 GiB. 196 G of its parameters form a conditional-memory table,
and a community quantizer's guide reads that table and part of the experts from
disk, announcing about 92 GB of memory for its 2- and 3-bit builds and 64 GB for
its 1-bit build — with no throughput published for that mode. An independent
evaluator measures it at 0.450 on the newest version of the terminal benchmark,
where its card says 0.611; that card reports Terminal-Bench 4.1, whose scores
compare only with the table's other 4.1 figures. Its family's runnable branch is
the 304 G model of section 4.2.

A code-specialized trillion-parameter model at 595.2 GB is 2.37 times over the
two-machine ceiling, needs five machines for the weights alone, and is
**already in native INT4**. Community GGUFs go lower, but even the 1-bit build
weighs 303.9 GB, still more than two machines hold, and no official checkpoint
exists below INT4. Beyond vLLM and SGLang, its card also lists KTransformers,
which offloads experts to the CPU. Its licence is a near-MIT with a single
display obligation above very large usage thresholds and, notably, no
internal-use restriction at all. Its only independent coding figure is 0.670 on
the terminal benchmark; the 62.0 on the publisher's own code benchmark is
self-reported. And a high-speed variant quoted for its speed **has no published
weights**, so those numbers are not reproducible when self-hosting.

A trillion-parameter multimodal mixture-of-experts with 49 G active, the
largest model its publisher has opened, weighs 634.8 GB in Q4_K_M and 610.0 GB
in its official NVFP4 build. Only a 1-bit build at 233.0 GB would squeeze into
two machines, and no benchmark exists at that level. Its cache shows the latent
rule at scale: of its 72 layers, 9 reuse another layer's cache, so 63 × 576 × 2
bytes = 70.9 KiB per token, inferred from its configuration rather than
measured. Its million tokens is a factor-2048 YaRN from 512 positions, an
unusual recipe not to be read as native. Its 48 on an independent agentic
coding index belongs to version 2.0 of that index; the scores of the two
previews in section 4.2 belong to version 2.1 and do not compare with it. Its
licence, a modified MIT, requires a commercial licence only from operators of a
model-as-a-service.

The first Max-class Qwen with open weights is 2 446 G with 95 G active, and it
stops at the door even in its smallest build. That build is 397.3 GB in 1 bit,
1.6 times two machines; the 4-bit GGUF is 1 310.9 GB, about eleven machines for
the weights alone. Its cache is the instructive part: 23 of its 92 layers are
full-attention, so it costs 92 KiB per token. Its coding figures are
self-reported: 0.866 on the terminal benchmark, run inside a coding agent and
averaged over ten runs. The card heads that column with the name of the hosted
version, so it does not say whether they were measured on the open checkpoint.
The independent 0.888 belongs to that hosted API, which adds vision and a
default million tokens; it is not a figure for the open weights. Its licence
requires a separate agreement for a model-serving or AI-assistant business
above US$50 million of annual revenue, and its thinking mode cannot be
disabled.

Finally, a 2 800 G model with 104 G active weighs 1 561.3 GB across the 96
weight files of its repository. That is 6.22 times two machines, and thirteen
machines for the weights alone. Even with that many machines, about 57 GB would
be read per decoded token, which gives 4.8 tokens per second at 273 GB/s. It is
nonetheless the catalogue's best demonstration of the cache rule at scale. Only
24 of its 93 layers keep a growing cache, so a million tokens costs about 32 GB
of KV, indexer included, for 2 800 billion parameters: the *cache* would fit on
your desk.

It replaces the previous generation, whose card now points to it. The weights
are the same, post-trained further, with gated sparse attention (DSA) in place
of gated latent attention. It ranks fifth, at 0.641, on the independent version
4.1 of the terminal benchmark.

One integration trap from that model is worth knowing even if you never run it,
because it applies to any model of its kind: it always returns a separate
reasoning field that **must be passed back verbatim** in the following turns,
tool calls included. An agent that passes back only the visible content loses
the thread silently — no error, and therefore no diagnosis. The repository's
encoding file has been corrected since publication: download it again before
serving the model.

### Two cross-cutting warnings about identity

**Pin the repository identifier and the revision, not the name.** One publisher
ships eight distinct repositories whose names differ by a version, a date or a
suffix, and the word "Flash" designates a small distilled model at one vendor
and a 300 G+ mixture-of-experts at four others. A configuration pinned by name
will one day resolve to something else.

**Do not trust a leaderboard's "open weights" column.** The one used for this
survey is wrong in at least two places: it marks as closed a model that is
publicly downloadable at 755 GB, and it marks two others as closed although
their publisher ships both. Check that status on the weight repository itself.

## 5. Resources — what a class of machine actually holds

### 5.1 Nameplate memory is not usable memory

The number on the box is not the number a model gets.

**On a unified-memory Linux machine, a 128 GB nameplate reports about
117 GiB**, and the survey budgets **115 GiB** once activations, the accelerator
context, fragmentation and the prefill buffer are counted. The difference is
not academic: one model's FP8 build measures **116.1 GiB against 117 usable**,
which leaves not one gigabyte for any of those four, and it must be treated as
**not fitting** even though the arithmetic says it does by a hair.

**On macOS, the system reserves about a quarter of the unified memory.** A
256 GB machine offers roughly 192 GB to a model until `sudo sysctl
iogpu.wired_limit_mb=237568` raises it to about 232 GB. One more constraint on
that platform: its matrix accelerators cover FP16 and INT8 but **not BF16** —
convert to 4-bit or 8-bit, never to bf16.

**On a discrete GPU, the card is the budget and there is no borrowing.** The
Apertus 8B in bf16 is 16.1 GB of weights alone, so it does not fit a 16 GB
card; 24 GB is the real floor, or an FP8 build at 9.1 GB.

### 5.2 What each class holds

| Machine | Usable budget | What it holds |
|---|---|---|
| Laptop, 16 GB unified | ~12 GB | the Apertus Minis, and the Apertus 8B in 4-bit — measured at 21.5 tok/s for a 4.7 GB peak, and 32.1 tok/s for 2.9 GB on the 4 B |
| GPU card, 16 GB | 16 GB | an 8 B in FP8 (9.1 GB), not in bf16 |
| GPU card, 24 GB | 24 GB | an 8 B in bf16, the real floor for full-precision serving; a 20.9 G MXFP4 MoE with its full 131 072-token window |
| One unified machine, 128 GB | ~115-117 GiB | a 65.2 GB MXFP4 MoE with its full window; a 70.8 GB NVFP4 MoE with ~45 GiB free; a 75.0 GB NVFP4 hybrid with a million tokens of bf16 cache; a 93.7 GB build with a million tokens of fp8 cache; a 3-bit 304 G MoE with its full million-token window (103.8 GiB); a 4-bit 70 B with its full window |
| Two linked machines | ~251 GB | a 175.6 GB NVFP4 MoE; a 4-bit build of a 321 G model; 1-bit builds of the 744 G, 763 G and ~1 000 G multimodal models (216.7, 233.0 and 233.0 GB), quality unmeasured; and nothing at 365 GB or above in 4 bits |

Every figure in that table is derived from verified file sizes plus the
measured overheads above. **None of it is a vendor specification.**

### 5.3 Linking two machines aggregates capacity, not bandwidth

This is the part that disappoints people.

Two machines hold twice the weights. They do **not** decode twice as fast, and
under some engines they decode *more slowly*.

What is measured: one MoE decodes at **52.87 tokens per second across two
directly linked machines**, which is about 73 % of what carrying the
single-machine estimate over would predict. The interconnect between them moves
about 10.2 GB/s, and how a large mixture-of-experts with expert parallelism
scales across it is **not measured** at all.

What is measured on the other side: llama.cpp's back-to-back transport is plain
TCP with no RDMA, and it **gets slower as nodes are added** — 20.4, then 17.2,
then 15.2 tokens per second at one, two and four nodes. The opposite was also
observed, 1.8 rising to 12.5 tokens per second going from one ARM box to two —
but there the single node was out of memory, so the second machine was buying
capacity, not speed.

**Nothing in the survey settles the case that actually decides**: the model
fits on one machine, and you add a second. Until someone measures that, treat a
second machine as capacity.

On Apple hardware the sharing story is better in kind: tensor parallelism —
the mode that genuinely speeds decoding, unlike pipeline parallelism — is the
default over a Thunderbolt 5 RDMA transport with an announced latency under
50 µs. It is still per-model, and it silently falls back to pipeline when the
machine count does not divide the model's dimensions.

### 5.4 Disk, and the margin

Disk is the easy half, and the rule is the one a community quantizer states:
**the size of the quantization, plus one to two gigabytes of margin.** A
download writes intermediate files and an engine writes a service file.

One conversion case is much worse than that rule, and the menu warns before
starting: converting a 70 B to a 4-bit Apple build downloads the
full-precision weights first, so it asks for about 175 GB of free space to
produce 41 GB.

### 5.5 Before concluding that a model is slow

The one measurement that anchors every throughput estimate in this guide — 61 %
of the theoretical ceiling — was taken with a specific kernel, driver and CUDA
version. Without the right kernel option, the same model's **load time goes
from 22 s to 104 s**. Before concluding that a model is slow on your machine,
check that the kernel, the driver and the toolkit match the ones the published
measurements used.

## 6. Strengths and weaknesses, honestly

### 6.1 A benchmark score is inseparable from its harness

This is the single most important caveat about every coding number in this
guide, and it is not a hedge.

**One publisher measured a 3.6-point spread for one unchanged model across two
harnesses** — 79.7 against 76.1 — and published both. That spread is as large
as the gap that separates the top open models from each other. Nothing about
the model changed; the scaffolding around it did.

The harnesses in play are not comparable either. One publisher measures inside
a specific coding agent at maximum reasoning effort, with six-hour timeouts,
averaged over three runs. Another measures in an unpublished "minimal mode"
harness of its own. A third reports the better of two harnesses. A fourth ran
its own house harness while quoting competitors measured in someone else's —
and a secondary source reports that model three points lower in an independent
harness than its card claims.

**No card figure will be reproduced with different scaffolding.** When this
guide writes "independent", it means a third party ran the model; when it
writes "self-reported", it means the publisher did. The module's `codage` field
carries that word for every model that has one.

**An aggregator's score is not an independent one.** One widely quoted coding
leaderboard republishes the publishers' own figures: its page lists 0 verified
results against 62 self-reported. The catalogue therefore marks its figures
self-reported, as it does a model card's, and keeps "independent" for evaluators
that run the models themselves. For the five models of this guide that one such
evaluator has measured on the same version of the terminal benchmark as their
card, the card stands 13 to 21 points above the independent figure; for the two
that a second evaluator measured, the card is level with it or below it. Either
gap mixes the harness and the evaluation conditions, and neither number says
which part is which. The first evaluator also archives a benchmark version once
the next one ships, so a score is dated by its version as much as by its
harness.

### 6.2 SWE-bench Verified no longer discriminates

It is saturated at 0.950, and the major laboratories have stopped reporting it:
only three entries here still publish it, from **0.607 to 0.776**, all
self-reported. A benchmark that the strongest models have saturated has stopped
carrying information at the top.

The terminal-agency benchmark spreads this table's models from **0.24 to 0.861**
on version 2.1, counting independent measurements only. If you must choose on
one number, choose on that one — and then read section 6.1 again, because that
number has a harness too.

Three versions of that benchmark now sit side by side in the `codage` column and
its prose, 2.1, 4.0 and 4.1, and **their scores do not compare**. Version 4.x is
a different, newer task set, scored on a different scale, and 4.0 and 4.1 differ
from each other as well. Compare two models only on the same version, and read
the version before the number.

### 6.3 Sub-4-bit quality loss is unmeasured, exactly where it matters

Two of the strongest models here fit on **one** machine if you take them below
four bits: one in 3 bits at 104.2 GB with its full million-token window, the
other in 3 bits at 120.4 GB or in 2 bits at 101.8 GB. Both are tempting, and
**no published benchmark replays either model at that level**.

One publisher has measured its own 2-bit build of another model: 0.510 against
0.539 in bf16 on Terminal-Bench 2.1, 0.03 lost. That is one self-reported data
point on one model, and it says nothing about the two builds above.

The reason to be careful is the *shape* of the degradation rather than its
size. Agentic degradation is vicious and invisible: the JSON of tool calls
deforms, long plans lose their coherence — while perplexity barely moves. The
usual quick check will tell you nothing is wrong.

Prefer a 4-bit build on two machines to a 2- or 3-bit build on one, unless you
are prepared to measure the difference yourself.

### 6.4 Apertus is a sovereign multilingual model, not a coding model

This has to be said plainly, with its numbers.

Apertus has two coding tables, and both are **self-reported**. The first is
Table 18 of the 1.0 technical report (arXiv:2509.14233):

| Model | HumanEval Pass@10 | MBPP Pass@1 |
|---|---|---|
| **Apertus-8B** | **67.0** | **36.2** |
| **Apertus-70B** | **73.0** | **47.0** |
| Qwen3-32B | 97.0 | 73.6 |
| Llama-3.3-70B-Instruct | 95.8 | 75.6 |
| Qwen2.5-72B-Instruct | 95.4 | 74.6 |
| gemma-3-27b-it | 89.3 | 72.8 |
| SmolLM3-3B | 89.7 | 52.8 |

Read the last row. **A 3-billion-parameter model beats the 70-billion Apertus
on HumanEval.** The gap to a 32 B coding model is 24 points. And the metric
flatters Apertus twice over: Pass@10 is roughly ten times more forgiving than
the Pass@1 that the models it is compared against report elsewhere.

The second is in the v1.5 report (arXiv:2610.15542, Tables 23 and 24). It
scores both generations at Pass@1 with thinking disabled, under the same
harness:

| Model | HumanEval Pass@1 | MBPP Pass@1 |
|---|---|---|
| Apertus 1.0 8B | 41.4 | 40.2 |
| **Apertus 1.5 8B** | **68.8** | **51.8** |
| Apertus 1.0 70B | 46.6 | 44.8 |
| **Apertus 1.5 70B** | **70.3** | **61.4** |
| Qwen3.5-27B | 96.2 | 80.0 |

The 1.0 rows show what the metric costs: the same 8 B reads 67.0 at Pass@10 and
41.4 at Pass@1. v1.5 gains more than twenty points on HumanEval, and the report
itself says the 70 B "trails the strongest open-weight contemporaries on most
axes": a 27 B model leads it by 26 points.

The only tool-use figure is BFCL v3 in the same report: 48.2 for the released 8
B and 56.0 for the released 70 B. The survey found **no SWE-bench, no
Terminal-Bench and no LiveCodeBench result for any version of Apertus**.

What Apertus has instead is what put it in this repository: Apache-2.0 weights
that download without an account, **open training data**, a published training
recipe with its intermediate checkpoints, coverage of **1 811 languages**, 17 T
pre-training tokens for the family, and compliance work of the kind European
regulation asks for. It is a sovereign, auditable, multilingual model. Take it
for that. For a coding agent, take something else and say so out loud.

### 6.5 This is not a ranking

Two models three points apart on a benchmark are **tied**, because the
scaffolding that calls them weighs as much as what separates them. The columns
of these tables exist to **rule out** what will not fit on a machine, not to
crown a winner.

## 7. What this survey does not know

This section is the guide's honesty, and it is not to be softened. Everything
below is a hole that was found and left open rather than filled with a guess.

### 7.1 About the engines

- **Three minimums are derived, not tested.** LocalAI's 3.6.0 and llamafile's
  0.10.0 come from the llama.cpp commit each one pins, and Ollama's 0.12.6 from
  a source diff; none was confirmed by running Apertus on that version.
- **mlx-lm's own licence is not recorded.** MIT is established for MLX, the
  compute framework; the serving project is a different repository.
- **llama.cpp's semantic releases map to builds** through the `nightly-tag.txt`
  each carries; the reverse, which semantic version contains a given build, has
  to be read from those files one by one.
- **What llama.cpp does when you add a machine is not settled**, and the two
  measurements do not contradict each other: on four Apple machines over
  Thunderbolt the throughput goes *down* (20.4, 17.2, 15.2 tokens per second
  from one to four nodes) because the transport is plain TCP, but on two ARM
  boxes it goes *up*, from 1.8 to 12.5 — and there the single node was out of
  memory. Nothing establishes the deciding case: the model fits on one machine,
  and a second is added.
- **No upstream engine serves Apertus v1.5's image and audio.** llama.cpp
  serves its text from `b12898` and mlx-lm from its main branch; the vLLM model
  pull request, the llama.cpp multimodal pull request and the Ollama issue are
  all open. Whether Ollama loads an upstream v1.5 text GGUF, now that it ships
  a recent enough llama.cpp, is unverified.
- **Apertus on recent NVIDIA silicon is barely documented.** One open vLLM
  issue reports degenerate output from a 70 B FP8 build on a recent workstation
  GPU after an engine upgrade, which others could not reproduce; the v1.5
  report cites partners running a mixed NVFP4/FP8 70 B on one 96 GB GPU. Every
  throughput figure of that hardware class still comes from other models used
  as a proxy.
- **No official RAM or VRAM figure is published**, by any model card or project
  site. Every hardware value is derived from verified file sizes plus a
  community quantizer's "quantization size plus one to two gigabytes" rule.
- **The gap in one vLLM ARM64 extension was measured statically**, by cubin
  coverage; the runtime failure was not reproduced. And the inspection tool
  cannot settle it: a family cubin and a specific cubin display the same target
  name, so auditing a wheel and concluding "no support, therefore broken" is a
  false negative.
- **Which engine reports download progress is not documented.** The survey
  establishes only that Ollama exposes a pull over HTTP and that LocalAI pulls
  each backend as an image when a model needs it; it describes the output of
  none of them. Verify before promising a progress bar in a menu.
- **One distributed runner stays out of the catalogue for lack of fields.** It
  is established as Apache-2.0, built on MLX, with tensor and pipeline
  parallelism — but also as stalled, with its last substantial commit on 22
  June 2026 and weeks at a time with none, and as running on CPU only under
  Linux, hence unable to use an NVIDIA GPU. Neither its default port nor
  Apertus support is recorded.
- **Three engine behaviours are not re-tested**: whether SGLang 1.0 serves an
  NVFP4 build, whether a stock llama.cpp reads Ollama's MoE GGUF blobs, and how
  llamafile handles xIELU on Metal before the activation reached that backend.

### 7.2 About the models and their figures

- **One model's KV cache is its publisher's figure**, 890 bytes per token with
  the main cache in FP4, and was not recomputed: its encoder-decoder layout and
  its conditional memory fall outside the formulas of section 2.1.
- **One publisher's own cache figure disagrees with its model's
  configuration.** The configuration of the 321 G model gives 11.0 KiB per
  token, plus about 0.7 KiB for its sparse-attention indexer; the publisher's
  page announces a 4.44-fold reduction against a baseline whose stated geometry
  is not that of the model it names. The configuration figure was kept.
- **The index-key share of two models' cache is inferred.** Their
  configurations give the dimensions of the sparse-attention index, but not how
  an engine stores that key. The table marks that share `inf.`; the key/value
  part beside it is computed from published dimensions. The cache of a third,
  whose layers partly share their cache, is inferred the same way.
- **Several caches per token were calculated here** from the verified geometry
  of their configuration, because no source costed them. For the
  sequence-compressed family, the same formula reproduces the figure an engine
  project publishes for the larger sibling, which is what validates it.
- **One model's total parameter count exists in two versions**, 304.2 G from
  the weight index and 284 G from a competitor's comparison table. Both
  circulate; the index figure was kept.
- **One model's weights exist in two costings**, and the practical conclusion
  changes between them: its FP8 build goes from "just at the limit" to "does
  not fit". The table gives the byte sum of the published files, not an
  estimate drawn from the parameter count.
- **The largest model's weights are a byte sum over its weight files only.**
  The 1 561.3 GB figure sums the 96 `.safetensors` files of its repository,
  which also holds code, tokenizer and evaluation files. Its predecessor's size
  was widely misreported: two earlier estimates circulated, and a number
  repeated across several blogs is in fact the size of a *different* model.
  Hardware sizing done on that number would be off by a factor of 2.6.
- **The decimal sizes of four models are arithmetic conversions** from binary
  units: the source gave only the binary figures for them.
- **No coding score is published at all** for three of the twenty-nine entries,
  including the Apertus v1.1 Mini family. For one of them the card's figures
  exist but are rendered as **images** and could not be extracted.
- **Apertus's coding figures are all self-reported.** Those of 1.0 use a
  Pass@10 about ten times more forgiving than the Pass@1 its competitors
  report; the v1.5 report re-scores both generations at Pass@1.
- **Apertus v1.5's report figures are not independently reproduced.** RULER,
  HELMET, BFCL and the code scores come from the publisher, and the NVFP4
  findings of its section 7.4 from partners it cites.
- **Whether the pinned vLLM fork that Apertus v1.5 needs runs on ARM64 with
  CUDA 13 is unverified.** The publisher's image is published for arm64, but
  its CUDA version was not recorded; for text alone, upstream llama.cpp now
  offers a path around the question.
- **The behaviour of xIELU on recent NVIDIA compute capability is unverified**,
  and it conditions the entire Apertus column.
- **The active parameter count of one model is not stated on its card**: its 40
  G come from its predecessor's card, whose geometry its configuration repeats.
  That of another comes from its technical report rather than from its card.
- **One model's widely repeated "Modified MIT" licence is wrong.** Its licence
  is non-commercial, with no revenue threshold below which commercial use is
  free. The label comes from a community quantization's card, not from the
  publisher.
- **One publisher's newest flagship is not in the table.** It is available
  through an API only, its weights are announced for later, and no licence is
  published. It belongs to the next survey if the weights appear.
- **Proprietary models were deliberately excluded** from this survey, which
  covers open weights only.

### 7.3 About context length and benchmarks

- **An announced context length is often an extrapolation, not a trained
  property.** Four models in the table are native at 262 144 and reach a million
  only through extrapolation; one more is a factor-16 YaRN stretch of a base
  trained at 65 536. The extension is applied by the engine at inference, is not
  free in quality, and must be enabled explicitly — the model will not do it by
  itself.
- **Eight entries declare a million tokens with no YaRN entry in their
  configuration.** Three more list a million that their configuration reaches
  through YaRN: factors of 128 and 2048 from short bases for two, and for one
  DeepSeek build a factor 16 from 65 536 whose card says the extension was
  trained. For the remaining two, the survey did not record the configuration's
  positional scaling.
- **A configuration and a card can disagree on the window.** One family sets 262
  144 in its configuration files while its card announces up to a million and
  publishes a long-context score at that span, explaining the lower default by
  memory; its successor ships one build at 1 048 576 and another at 262 144.
  Read both before sizing a machine.
- **Quality collapses before the announced number.** An independent long-context
  benchmark of 26 models over eight spans measures a mean relative decline of
  24.3 % between the 8K-128K span and the 8K-1M span; best case 8.5 %, worst
  case 60.5 %. Seven models out of 26 change rank, with confidence intervals of
  1 to 2 points against gaps of 5 to 16.
- **That same benchmark truncates from the middle** when a model's window is
  shorter than the span being evaluated, so a poor score at the 1 M span may
  reflect a short window rather than real degradation. Read those scores
  alongside each model's declared context.
- **A million tokens is a capacity, not a working window.** Dropping the 1 M
  span entirely saves 54.5 % of the token budget while preserving a Spearman
  correlation of 0.997 against the full ranking, with a maximum rank shift of
  one. Secondary sources put the useful production window at 200 to 400 K, and
  effective capacity is commonly cited at 60 to 70 % of the announced window.
- **Card scores are inseparable from their harness**, and the gap between two
  harnesses can exceed the gap between two models — one publisher's own
  3.6-point spread for an unchanged model is the proof.
- **Sub-4-bit quality loss is measured on a task by no third party for any of
  these models**, including the builds that would change the answer by fitting
  on one machine. The only figures at that level are one publisher's for its own
  2-bit build, 0.03 below bf16 on Terminal-Bench 2.1, and a quantizer's
  divergence measure against full precision for one 1-bit build, which says
  nothing about tool calls.
- **Do not choose on SWE-bench Verified in 2026**: it is saturated at 0.950, the
  major laboratories have stopped reporting it, and the three entries here that
  still publish it, all self-reported, range from 0.607 to 0.776.
- **A leaderboard's "open weights" column is wrong in at least two places.**
  Verify that status on the weight repository, never on a leaderboard's
  checkbox.
- **The search-engine layer of the web is actively misleading on this subject**,
  as section 1 describes. Treat a round-up article as a lead to verify, never as
  data.
