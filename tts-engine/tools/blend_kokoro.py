#!/usr/bin/env python3
"""Blend two Kokoro voices into a new model by mixing their weights.

Works for voices that were fine-tuned from the same base model (e.g. the German
voices martin and victoria). The result is exported in kokoro-onnx format:
<outdir>/kokoro-<name>.onnx and <outdir>/voices-<name>.npz
"""
import argparse
import json
import os
import sys

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import export_kokoro_onnx as ex  # noqa: E402


def blend_weights(config, weights_a, weights_b, share_a):
    """share_a * A + (1 - share_a) * B for every weight, in the key names the model expects."""
    reference = ex.build_model(config, weights_a)  # also checks that A fits
    blended = {}
    for component in ex.COMPONENTS:
        expected = set(getattr(reference, component).state_dict())
        a = ex.fit_keys(weights_a[component], expected)
        b = ex.fit_keys(weights_b[component], expected)
        if set(a) != set(b):
            only = sorted(set(a) ^ set(b))[:6]
            sys.exit(f"Error: the two models differ in '{component}' ({only}); they cannot be blended.")
        mixed = {}
        for key, value_a in a.items():
            value_b = b[key]
            if value_a.shape != value_b.shape:
                sys.exit(f"Error: '{component}.{key}' has different shapes; the models cannot be blended.")
            if value_a.is_floating_point():
                mixed[key] = share_a * value_a + (1 - share_a) * value_b
            else:
                mixed[key] = value_a
        blended[component] = mixed
    return ex.build_model(config, blended)


def load_voice(path):
    pack = torch.load(path, map_location="cpu", weights_only=True)
    return pack.detach().float().numpy().reshape(-1, 1, 256)


def main():
    ap = argparse.ArgumentParser(description="Blend two Kokoro voices into a new model")
    ap.add_argument("--config", required=True)
    ap.add_argument("--model-a", required=True)
    ap.add_argument("--voice-a", required=True)
    ap.add_argument("--model-b", required=True)
    ap.add_argument("--voice-b", required=True)
    ap.add_argument("--share", type=float, required=True, help="share of voice A in percent, 0-100")
    ap.add_argument("--name", required=True, help="name of the new voice")
    ap.add_argument("--outdir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kokoro"))
    args = ap.parse_args()
    if not 0 <= args.share <= 100:
        sys.exit("Error: --share must be between 0 and 100.")
    share_a = args.share / 100

    with open(args.config, encoding="utf-8") as f:
        config = json.load(f)
    print(f"Blending weights: {args.share:g} % A + {100 - args.share:g} % B")
    kmodel = blend_weights(config, ex.load_checkpoint(args.model_a), ex.load_checkpoint(args.model_b), share_a)

    onnx_path = os.path.join(args.outdir, f"kokoro-{args.name}.onnx")
    npz_path = os.path.join(args.outdir, f"voices-{args.name}.npz")
    print(f"Exporting model -> {onnx_path}")
    ex.export_model(kmodel, config, onnx_path + ".part")
    os.replace(onnx_path + ".part", onnx_path)

    style = share_a * load_voice(args.voice_a) + (1 - share_a) * load_voice(args.voice_b)
    np.savez(npz_path, **{args.name: style.astype(np.float32)})
    print(f"Voice -> {npz_path}")
    print("Done.")


if __name__ == "__main__":
    main()
