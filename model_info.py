"""Inspect local model metadata and file sizes without importing model code or loading tensors."""
import json
from pathlib import Path
import re
import struct


SHARD = re.compile(r"(.+)-(\d{5})-of-(\d{5})\.gguf", re.I)


def gguf_files(path):
    shard = SHARD.fullmatch(path.name)
    if not shard:
        return [path]
    prefix, part, total = shard.groups()
    if part != "00001" or not 1 <= int(total) <= 4096:
        raise ValueError("Choose the first shard of a split GGUF.")
    return [path.with_name(f"{prefix}-{i:05d}-of-{total}{path.suffix}") for i in range(1, int(total) + 1)]


def small_json(path, limit):
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Missing or oversized {path.name}.")
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"Expected an object in {path.name}.")
    return value


def mlx_files(folder):
    index = folder / "model.safetensors.index.json"
    if index.exists():
        mapping = small_json(index, 32 << 20).get("weight_map")
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Invalid weight index.")
        if not all(isinstance(name, str) and Path(name).name == name and name.endswith(".safetensors")
                   for name in mapping.values()):
            raise ValueError("Invalid shard name in weight index.")
        return [folder / name for name in sorted(set(mapping.values()))]
    return sorted(folder.glob("*.safetensors"))


def gguf_metadata(path):
    """Read the scalar part of a GGUF v2/v3 header, skipping large tokenizer arrays."""
    formats = ("B", "b", "H", "h", "I", "i", "f", "?", None, None, "Q", "q", "d")
    info = {}
    with path.open("rb") as f:
        def read(fmt):
            return struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))[0]

        def skip(count):
            if f.tell() + count > 64 << 20:
                raise ValueError("Metadata exceeds inspection budget.")
            f.seek(count, 1)

        if f.read(4) != b"GGUF" or read("I") not in (2, 3):
            raise ValueError("Expected a GGUF v2 or v3 model.")
        read("Q")  # tensor count
        for _ in range(min(read("Q"), 2048)):
            length = read("Q")
            if length > 4096:
                break
            key = f.read(length).decode("utf-8")
            tag = read("I")
            if tag == 8:
                skip(read("Q"))
            elif tag == 9:
                element, n = read("I"), read("Q")
                if element == 8:
                    # String arrays (tags, merges) can precede architecture keys;
                    # walk their length prefixes instead of giving up on everything
                    # after them. The inspection budget still bounds the walk.
                    if n > 1 << 20:
                        break
                    try:
                        for _ in range(n):
                            skip(read("Q"))
                    except ValueError:
                        break
                elif element < len(formats) and formats[element]:
                    skip(n * struct.calcsize("<" + formats[element]))
                else:
                    break
            elif tag < len(formats):
                info[key.split(".", 1)[-1]] = read(formats[tag])
            else:
                break
    return info


def positive(n):
    return type(n) is int and 0 < n <= 2**31 - 1


def native_context(path):
    """The context window the model's own metadata declares, or None when unknown.

    GGUF files carry it in the header; MLX and nano-style weight folders carry
    max_position_embeddings in config.json or params.json. Best effort: any
    problem yields None so callers keep whatever they already knew.
    """
    try:
        path = Path(path).expanduser()
        if path.is_file() and path.suffix.lower() == ".gguf":
            value = gguf_metadata(path).get("context_length")
            return value if positive(value) else None
        folder = path if path.is_dir() else path.parent
        for name in ("config.json", "params.json"):
            candidate = folder / name
            try:
                config = small_json(candidate, 4 << 20)
            except ValueError:
                continue
            meta = config.get("text_config") if isinstance(config.get("text_config"), dict) else config
            value = meta.get("max_position_embeddings")
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            if positive(value):
                return value
    except (OSError, ValueError, struct.error):
        return None
    return None


def dimensions(meta, mlx):
    """FP16 full-attention KV cache bytes/token, for architectures with known dimensions."""
    if mlx:
        ctx = meta.get("max_position_embeddings")
        layers = meta.get("num_hidden_layers")
        heads = meta.get("num_attention_heads")
        kv = meta.get("num_key_value_heads", heads)
        hidden = meta.get("hidden_size")
        width = meta.get("head_dim")
        variable = any(meta.get(k) for k in ("sliding_window", "layer_types", "kv_lora_rank",
                                            "full_attention_interval", "attention_chunk_size"))
    else:
        ctx = meta.get("context_length")
        layers = meta.get("block_count")
        heads = meta.get("attention.head_count")
        kv = meta.get("attention.head_count_kv", heads)
        hidden = meta.get("embedding_length")
        width = meta.get("attention.key_length")
        variable = any(k.startswith("ssm.") or k in ("attention.sliding_window", "attention.kv_lora_rank")
                       for k in meta)
    if width is None and positive(hidden) and positive(heads) and hidden % heads == 0:
        width = hidden // heads
    value_width = width if mlx else meta.get("attention.value_length", width)
    cost = None
    if not variable and all(positive(n) and n <= 65536 for n in (layers, kv, width, value_width)):
        cost = 2 * layers * kv * (width + value_width)
    return ctx if positive(ctx) else None, cost


def inspect_model(path):
    path = Path(path).expanduser().absolute()
    mlx = path.is_dir()
    if mlx:
        config = small_json(path / "config.json", 4 << 20)
        meta = config.get("text_config") or config
        if not isinstance(meta, dict) or not (meta.get("model_type") or config.get("model_type")):
            raise ValueError("Expected an MLX text model with a model_type in config.json.")
        files = mlx_files(path)
    elif path.is_file() and path.suffix.lower() == ".gguf":
        files = gguf_files(path)
        try:
            meta = gguf_metadata(path)
        except struct.error as exc:
            raise ValueError("Incomplete GGUF header.") from exc
    else:
        raise ValueError("Select a GGUF file or MLX model directory.")
    if not files:
        raise ValueError("No model weights found.")
    size = 0
    for file in files:
        if not file.is_file() or file.stat().st_size == 0:
            raise ValueError(f"Missing or empty weight file: {file.name}")
        size += file.stat().st_size
    context, kv = dimensions(meta, mlx)
    return {"path": str(path), "kind": "mlx" if mlx else "gguf", "bytes": size,
            "max_context": context, "kv_per_token": kv}
