"""FLUX.2 [klein] 4B (Apache-2.0) as a try-on engine that fits an 8 GB graphics card.

FLUX.2 klein is a general image-editing model, not a dedicated try-on model: it gets the
person photo as image 1, the garment photo as image 2 and a sentence saying what to do.
The whole thing does not fit in 8 GB of video memory, so the work is split in two:

    encode_prompts   run ahead of time: the text model (7.7 GB) turns each instruction
                     sentence into numbers ("embeddings") that are saved to disk
    make_compact     run once: rewrites the image model's weights as 8-bit floats
                     (3.9 GB instead of 7.4 GB)
    FluxTryOn        reads that compact file straight onto the card and dresses the person

Measured on an RTX 4060 Laptop: 13-15 s per picture, 5.6 GB of video memory at the peak.
"""

import os
from pathlib import Path
from typing import Callable, Optional

# Everything needed is on disk: never go online, and do not let the text model fetch
# precompiled "hub kernels" (downloaded native code) - its plain PyTorch path is enough.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("USE_HUB_KERNELS", "NO")

import torch  # noqa: E402
from PIL import Image  # noqa: E402

STEPS = 4  # the model is distilled for exactly this many
TEXT_LAYERS = (9, 18, 27)  # the hidden states FLUX.2 klein reads from the text model
MAX_TOKENS = 512
GRID = 16  # picture sides must be a multiple of this


def encode_prompts(weights: Path, prompts: dict[str, str]) -> dict[str, torch.Tensor]:
    """Instruction sentences -> embeddings. Needs the graphics card to itself for about 15 s."""
    import logging

    from transformers import AutoModelForCausalLM, AutoTokenizer
    from transformers.utils import logging as hf_logging

    # It is fine that part of the text model sits in ordinary memory; no need to warn about it.
    hf_logging.set_verbosity_error()
    hf_logging.disable_progress_bar()
    logging.getLogger("accelerate").setLevel(logging.ERROR)

    free_gb = torch.cuda.mem_get_info()[0] / 2**30
    gpu_budget = max(2.0, free_gb - 0.8)
    tokenizer = AutoTokenizer.from_pretrained(weights / "tokenizer")
    model = AutoModelForCausalLM.from_pretrained(
        weights / "text_encoder",
        dtype=torch.bfloat16,
        device_map="auto",
        max_memory={0: f"{gpu_budget:.1f}GiB", "cpu": "12GiB"},
    ).eval()
    # Layers above the last one that is read are dead weight here. One extra layer is kept so
    # that hidden state 27 stays an ordinary intermediate state (the final one gets normalised).
    model.model.layers = model.model.layers[: max(TEXT_LAYERS) + 1]

    first_device = model.get_input_embeddings().weight.device
    out = {}
    for name, prompt in prompts.items():
        text = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
        inputs = tokenizer(text, return_tensors="pt", padding="max_length", truncation=True, max_length=MAX_TOKENS)
        with torch.inference_mode():
            result = model(
                input_ids=inputs["input_ids"].to(first_device),
                attention_mask=inputs["attention_mask"].to(first_device),
                output_hidden_states=True,
                use_cache=False,
            )
        states = torch.stack([result.hidden_states[k].to("cpu", torch.float32) for k in TEXT_LAYERS], dim=1)
        batch, channels, seq, hidden = states.shape
        out[name] = states.permute(0, 2, 1, 3).reshape(batch, seq, channels * hidden).to(torch.bfloat16)
    del model
    torch.cuda.empty_cache()
    return out


def fit(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    """Shrink to fit the box, sides rounded down to the model's grid. Small pictures are not
    enlarged: a 480x720 camera photo came out better (and three times faster) as it was."""
    scale = min(max_w / img.width, max_h / img.height, 1.0)
    w, h = int(img.width * scale) // GRID * GRID, int(img.height * scale) // GRID * GRID
    return img if (w, h) == img.size else img.resize((w, h), Image.LANCZOS)


def compact_file(weights: Path) -> Path:
    """The image model's weights rewritten as 8-bit floats - see make_compact()."""
    return weights / "transformer_fp8.safetensors"


def _skeleton(weights: Path):
    """The image model's structure with no weights in it (takes no memory), set up to hold
    them as 8-bit floats and widen each layer to 16 bits only while it is computing."""
    from accelerate import init_empty_weights
    from diffusers import Flux2Transformer2DModel

    config = Flux2Transformer2DModel.load_config(weights / "transformer")
    with init_empty_weights():
        model = Flux2Transformer2DModel.from_config(config)
    model.requires_grad_(False).eval()
    model.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=torch.bfloat16)
    return model


def make_compact(weights: Path) -> Path:
    """One-time: rewrite the image model's weights (7.4 GB) as 8-bit floats (3.9 GB).

    The kiosk reads that file straight onto the graphics card. Reading the original and
    shrinking it on the fly took 8 GB of ordinary memory for a moment - on a 16 GB laptop
    that left nothing free, every time a customer moved from a top to a dress."""
    from safetensors import safe_open
    from safetensors.torch import save_file

    target = compact_file(weights)
    stored_as = {name: p.dtype for name, p in _skeleton(weights).named_parameters()}
    out = {}
    with safe_open(weights / "transformer" / "diffusion_pytorch_model.safetensors", "pt") as source:
        for name in source.keys():
            small = stored_as[name] == torch.float8_e4m3fn  # a few layers (norms, embeddings) stay 16-bit
            out[name] = source.get_tensor(name).to(torch.float8_e4m3fn if small else torch.bfloat16)
    part = target.with_suffix(".part")
    save_file(out, part)
    os.replace(part, target)
    return target


class FluxTryOn:
    """The image model on the graphics card. Drop the object to free the card."""

    PERSON_BOX = (768, 1280)
    GARMENT_BOX = (768, 1024)

    def __init__(self, weights: Path) -> None:
        from diffusers import AutoencoderKLFlux2, Flux2KleinPipeline
        from diffusers.utils import logging as diffusers_logging
        from safetensors.torch import load_file

        if not compact_file(weights).is_file():
            raise FileNotFoundError(f"{compact_file(weights)} is missing - run prepare_dresses.py once")
        diffusers_logging.disable_progress_bar()
        transformer = _skeleton(weights)
        transformer.load_state_dict(load_file(compact_file(weights), device="cuda"), assign=True)
        vae = AutoencoderKLFlux2.from_pretrained(weights / "vae", torch_dtype=torch.bfloat16).to("cuda")
        self.pipe = Flux2KleinPipeline.from_pretrained(
            weights, transformer=transformer, vae=vae, text_encoder=None, tokenizer=None, torch_dtype=torch.bfloat16
        )
        self.pipe.set_progress_bar_config(disable=True)

    def __call__(
        self,
        person: Image.Image,
        garment: Image.Image,
        embeds: torch.Tensor,
        *,
        seed: int = 42,
        on_step: Optional[Callable[[int, int], None]] = None,
    ) -> Image.Image:
        person = fit(person.convert("RGB"), *self.PERSON_BOX)
        garment = fit(garment.convert("RGB"), *self.GARMENT_BOX)

        def report(_pipe, step, _timestep, kwargs):
            if on_step:
                on_step(step + 1, STEPS)
            return kwargs

        return self.pipe(
            image=[person, garment],
            prompt_embeds=embeds.to("cuda", torch.bfloat16),
            height=person.height,
            width=person.width,
            num_inference_steps=STEPS,
            guidance_scale=1.0,
            generator=torch.Generator("cuda").manual_seed(seed),
            callback_on_step_end=report,
        ).images[0]
