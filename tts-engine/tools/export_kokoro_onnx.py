#!/usr/bin/env python3
"""Convert a Kokoro PyTorch model (config.json + .pth + voice .pt) into the
ONNX + .npz format that kokoro-onnx (and ebook2audio) use.

Usage:
  python export_kokoro_onnx.py --config config.json --model model.pth \
      --voice voices/victoria.pt --name victoria --outdir ~/ebook2audio/tts-engine/kokoro
Produces <outdir>/kokoro-<name>.onnx and <outdir>/voices-<name>.npz
"""
import argparse
import json
import os
import re
import sys
import types

import numpy as np
import torch


# kokoro/__init__.py imports the text pipeline (misaki), which is not needed for export
def _stub_module(name):
    module = types.ModuleType(name)
    module.__file__ = f"<stub {name}>"

    def getattr_(attr):  # any public attribute is a dummy class
        if attr.startswith("__"):
            raise AttributeError(attr)
        return type(attr, (), {})

    module.__getattr__ = getattr_
    return module


if "misaki" not in sys.modules:
    sys.modules["misaki"] = _stub_module("misaki")
    sys.modules["misaki"].en = _stub_module("misaki.en")
    sys.modules["misaki"].espeak = _stub_module("misaki.espeak")

from kokoro.model import KModel, KModelForONNX  # noqa: E402

COMPONENTS = ["bert", "bert_encoder", "predictor", "text_encoder", "decoder"]
WEIGHT_NORM_NAMES = [(".weight_g", ".parametrizations.weight.original0"),
                     (".weight_v", ".parametrizations.weight.original1")]
# not stored in Kokoro checkpoints (the original loader ignores them too):
# instance-norm affine parameters and the fixed STFT tables, which are computed at load time
OPTIONAL_KEYS = re.compile(r"\.norm\.(weight|bias)$|^generator\.stft\.")


def load_checkpoint(model_path):
    """Load a Kokoro checkpoint; accepts {'net': {...}} and 'module.' prefixes."""
    ckpt = torch.load(model_path, map_location="cpu", weights_only=False)
    if isinstance(ckpt, dict) and "net" in ckpt and isinstance(ckpt["net"], dict):
        ckpt = ckpt["net"]
    missing = [c for c in COMPONENTS if c not in ckpt]
    if missing:
        sys.exit(f"Error: {model_path} has no {', '.join(missing)} weights (keys: {list(ckpt)[:10]})")
    return {c: {(k[7:] if k.startswith("module.") else k): v for k, v in ckpt[c].items()} for c in COMPONENTS}


def fit_keys(state, expected):
    """Translate between the two weight_norm naming schemes, whichever the model uses."""
    fitted = {}
    for key, value in state.items():
        if key not in expected:
            for old, new in WEIGHT_NORM_NAMES:
                for a, b in ((old, new), (new, old)):
                    if key.endswith(a) and key[: -len(a)] + b in expected:
                        key = key[: -len(a)] + b
        fitted[key] = value
    return fitted


def build_model(config, weights):
    """Create a KModel from config and per-component weights, checking that all weights fit."""
    empty = os.path.join(os.path.dirname(os.path.abspath(__file__)), f".empty-{os.getpid()}.pth")
    torch.save({}, empty)  # build the model without loading, then load and check below
    try:
        kmodel = KModel(repo_id="hexgrad/Kokoro-82M", config=config, model=empty, disable_complex=True)
    finally:
        os.remove(empty)
    for component, state in weights.items():
        module = getattr(kmodel, component)
        result = module.load_state_dict(fit_keys(state, set(module.state_dict())), strict=False)
        missing = [k for k in result.missing_keys if not OPTIONAL_KEYS.search(k)]
        if missing or result.unexpected_keys:
            sys.exit(f"Error: weights for '{component}' do not match the model.\n"
                     f"  missing: {missing[:8]}\n  unexpected: {result.unexpected_keys[:8]}")
    return kmodel


def export(config_path, model_path, onnx_path):
    with open(config_path, encoding="utf-8") as f:
        config = json.load(f)
    export_model(build_model(config, load_checkpoint(model_path)), config, onnx_path)


def export_model(kmodel, config, onnx_path):
    wrapper = KModelForONNX(kmodel.eval()).eval()

    input_ids = torch.LongTensor([[0, *torch.randint(1, 100, (48,)).tolist(), 0]])
    style = torch.randn(1, 256)
    speed = torch.ones(1, dtype=torch.float32)  # float, so speeds like 0.9 work

    kwargs = dict(
        export_params=True,
        input_names=["input_ids", "style", "speed"],
        output_names=["waveform", "duration"],
        opset_version=17,
        dynamic_axes={"input_ids": {1: "input_ids_len"}, "waveform": {0: "num_samples"},
                      "duration": {0: "input_ids_len"}},
        do_constant_folding=True,
    )
    with torch.no_grad():
        try:
            torch.onnx.export(wrapper, (input_ids, style, speed), onnx_path, dynamo=False, **kwargs)
        except TypeError:  # older torch without the dynamo argument
            torch.onnx.export(wrapper, (input_ids, style, speed), onnx_path, **kwargs)

    # embed the vocabulary, so kokoro-onnx tokenizes with this model's symbols
    import onnx
    model = onnx.load(onnx_path)
    meta = model.metadata_props.add()
    meta.key = "kokoro_config"
    meta.value = json.dumps({"vocab": config["vocab"]}, ensure_ascii=False)
    onnx.save(model, onnx_path)


def export_voice(voice_path, name, npz_path):
    pack = torch.load(voice_path, map_location="cpu", weights_only=True)
    pack = pack.detach().float().numpy().reshape(-1, 1, 256)
    np.savez(npz_path, **{name: pack})


def main():
    ap = argparse.ArgumentParser(description="Convert a Kokoro .pth model to kokoro-onnx format")
    ap.add_argument("--config", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--voice", required=True, help="voice pack (.pt)")
    ap.add_argument("--name", required=True, help="voice name, e.g. victoria")
    ap.add_argument("--outdir", default=os.path.expanduser("~/ebook2audio/tts-engine/kokoro"))
    args = ap.parse_args()

    onnx_path = os.path.join(args.outdir, f"kokoro-{args.name}.onnx")
    npz_path = os.path.join(args.outdir, f"voices-{args.name}.npz")
    print(f"Exporting model -> {onnx_path}")
    export(args.config, args.model, onnx_path + ".part")
    os.replace(onnx_path + ".part", onnx_path)
    print(f"Converting voice -> {npz_path}")
    export_voice(args.voice, args.name, npz_path)
    print("Done.")


if __name__ == "__main__":
    main()
