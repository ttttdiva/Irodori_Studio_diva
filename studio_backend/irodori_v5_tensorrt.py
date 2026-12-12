"""TensorRT-RTX acceleration of the v5 RF velocity, leaving conditioning/codec in PyTorch."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import torch
from torch import nn

MAX_BATCH = 6
MAX_FRAMES = 750
MAX_CONTEXT = 2048
CACHE_VERSION = "velocity-v1"  # v5 upstream 2cb61fbec0594815809cb59ed01487b1c7157060


class VelocityGraph(nn.Module):
    """Use the already projected, concatenated context K/V; do not redo projections per step."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, x, t, mask, context_mask, target_start, keys, values):
        empty = context_mask[:, :0]
        conditions = SimpleNamespace(
            text_mask=context_mask,
            speaker_mask=empty,
            voice_mask=empty,
            style_mask=empty,
            prefix_mask=empty,
            target_start=target_start,
        )
        kv = [(keys[i], values[i]) for i in range(len(self.model.blocks))]
        cond = self.model._timestep_condition(t, None, x.dtype)
        h = self.model.in_proj(x)
        for i, block in enumerate(self.model.blocks):
            h = block(h, cond, conditions, mask, kv[i])
        h = self.model.out_proj(self.model.out_norm(h)).to(x.dtype)
        # Explicit conversion avoids a legacy exporter bug: implicit bool * BF16
        # emitted ONNX Cast to enum 15 (COMPLEX128), rather than BFLOAT16 (16).
        return h * mask[:, :, None].to(h.dtype)


def pack_context(conditions, kv):
    mask = torch.cat(
        [getattr(conditions, name + "_mask") for name in ("text", "speaker", "voice", "style", "prefix")],
        dim=1,
    )
    keys = torch.stack([torch.cat(layer[::2], dim=1) for layer in kv])
    values = torch.stack([torch.cat(layer[1::2], dim=1) for layer in kv])
    return mask, keys, values


def cache_path(checkpoint, dtype, device, trt_version):
    path = Path(checkpoint)
    stat = path.stat()
    identity = repr((CACHE_VERSION, str(path.resolve()), stat.st_size, stat.st_mtime_ns,
                     str(dtype), torch.cuda.get_device_name(device),
                     torch.cuda.get_device_capability(device), trt_version))
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Irodori Studio" / "backends" / "Irodori-TTS-v5" / "tensorrt-cache" / (hashlib.sha256(identity.encode()).hexdigest()[:24] + ".engine")


def _profiles(shapes):
    # Batch axis for packed K/V is 1; context length axis is 2.
    result = {}
    for name, shape in shapes.items():
        axes = {"x": {0: MAX_BATCH, 1: MAX_FRAMES}, "t": {0: MAX_BATCH},
                "mask": {0: MAX_BATCH, 1: MAX_FRAMES},
                "context_mask": {0: MAX_BATCH, 1: MAX_CONTEXT},
                "target_start": {0: MAX_BATCH},
                "keys": {1: MAX_BATCH, 2: MAX_CONTEXT},
                "values": {1: MAX_BATCH, 2: MAX_CONTEXT}}[name]
        lower, upper = list(shape), list(shape)
        for axis, limit in axes.items():
            lower[axis], upper[axis] = 1, limit
        result[name] = (tuple(lower), tuple(shape), tuple(upper))
    return result


class TensorRTVelocity:
    names = ("x", "t", "mask", "context_mask", "target_start", "keys", "values")

    def __init__(self, model, checkpoint):
        import tensorrt_rtx as trt
        self.trt = trt
        self.model = model
        self.original = model.velocity
        self.logger = trt.Logger(trt.Logger.WARNING)
        self.path = cache_path(checkpoint, model.dtype, model.device, trt.__version__)
        self.runtime = trt.Runtime(self.logger)
        self.engine = self.context = None
        self.stream = torch.cuda.Stream(device=model.device)
        self.packed = {}
        self.last_shapes = None
        self.calls = 0
        self.fallback_calls = 0
        self.error = None
        if self.path.exists():
            try:
                self._load(self.path.read_bytes())
            except Exception:
                # The cache is disposable; never use an incompatible engine.
                self.path.unlink(missing_ok=True)

    def _load(self, blob):
        self.engine = self.runtime.deserialize_cuda_engine(blob)
        if self.engine is None:
            raise RuntimeError("TensorRT engine deserialization failed")
        self.context = self.engine.create_execution_context()
        if self.context is None:
            raise RuntimeError("TensorRT execution context creation failed")

    def _build(self, inputs):
        trt = self.trt
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Put all transient ONNX/external weights next to the managed engine, clean on failure.
        with tempfile.TemporaryDirectory(prefix="export-", dir=self.path.parent) as directory:
            onnx_path = str(Path(directory) / "velocity.onnx")
            axes = {"x": {0: "batch", 1: "frames"}, "t": {0: "batch"},
                    "mask": {0: "batch", 1: "frames"},
                    "context_mask": {0: "batch", 1: "context"},
                    "target_start": {0: "batch"},
                    "keys": {1: "batch", 2: "context"},
                    "values": {1: "batch", 2: "context"},
                    "velocity": {0: "batch", 1: "frames"}}
            torch.onnx.export(VelocityGraph(self.model).eval(), inputs, onnx_path,
                              input_names=list(self.names), output_names=["velocity"],
                              dynamic_axes=axes, opset_version=18, dynamo=False)
            builder = trt.Builder(self.logger)
            network = builder.create_network(1 << int(trt.NetworkDefinitionCreationFlag.STRONGLY_TYPED))
            parser = trt.OnnxParser(network, self.logger)
            if not parser.parse_from_file(onnx_path):
                raise RuntimeError("TensorRT ONNX parse failed: " + "; ".join(
                    str(parser.get_error(i)) for i in range(min(parser.num_errors, 5))))
            config = builder.create_builder_config()
            config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 2 << 30)
            profile = builder.create_optimization_profile()
            for name, bounds in _profiles(dict(zip(self.names, [tuple(x.shape) for x in inputs]))).items():
                profile.set_shape(name, *bounds)
            config.add_optimization_profile(profile)
            blob = builder.build_serialized_network(network, config)
            if blob is None:
                raise RuntimeError("TensorRT engine build failed")
            self._load(blob)
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_bytes(bytes(blob))
                os.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)

    def reset_request(self):
        self.packed.clear()
        self.calls = self.fallback_calls = 0

    def __call__(self, x, t, conditions, latent_mask, delta_t=None, context_kv=None):
        def fallback():
            self.fallback_calls += 1
            return self.original(x, t, conditions, latent_mask, delta_t, context_kv)
        if delta_t is not None or context_kv is None or self.error is not None:
            return fallback()
        if not (1 <= x.shape[0] <= MAX_BATCH and 1 <= x.shape[1] <= MAX_FRAMES):
            return fallback()
        try:
            key = id(context_kv)
            if key not in self.packed:
                context_size = sum(layer.shape[1] for layer in context_kv[0][::2])
                if not 1 <= context_size <= MAX_CONTEXT:
                    return fallback()
                # Keep a reference to prevent Python from reusing the identity.
                self.packed[key] = (context_kv, pack_context(conditions, context_kv))
            _, (cm, keys, values) = self.packed[key]
            inputs = tuple(i.contiguous() for i in (x, t, latent_mask, cm, conditions.target_start, keys, values))
            if self.engine is None:
                self._build(inputs)
            out = torch.empty_like(x, memory_format=torch.contiguous_format)
            with torch.cuda.device(x.device):
                shapes = tuple(tuple(tensor.shape) for tensor in inputs)
                if shapes != self.last_shapes:
                    self.stream.synchronize()
                    self.last_shapes = shapes
                for name, tensor in zip(self.names, inputs):
                    if not self.context.set_input_shape(name, tuple(tensor.shape)):
                        raise RuntimeError(f"TensorRT input shape rejected: {name}")
                    if not self.context.set_tensor_address(name, tensor.data_ptr()):
                        raise RuntimeError(f"TensorRT address rejected: {name}")
                if tuple(self.context.get_tensor_shape("velocity")) != tuple(out.shape):
                    raise RuntimeError("TensorRT output shape mismatch")
                if not self.context.set_tensor_address("velocity", out.data_ptr()):
                    raise RuntimeError("TensorRT output address rejected")
                current = torch.cuda.current_stream(x.device)
                self.stream.wait_stream(current)
                if not self.context.execute_async_v3(self.stream.cuda_stream):
                    raise RuntimeError("TensorRT execution failed")
                for tensor in (*inputs, out):
                    tensor.record_stream(self.stream)
                current.wait_stream(self.stream)
            self.calls += 1
            return out
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            return fallback()
