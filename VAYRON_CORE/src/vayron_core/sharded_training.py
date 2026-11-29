"""Bounded-memory training over Vayron's licensed JSONL shards.

Unlike train_text(), this path never joins the corpus into one Python string.
It verifies the immutable shard manifest before training and splits by stable
record identity so a document stays wholly in one split.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

try:
    import torch
    import torch.nn.functional as F
except ImportError as exc:  # pragma: no cover
    raise ImportError("Install Vayron training extras: pip install -e '.[train]'") from exc

from .neural import VayronLanguageModel, VayronModelConfig
from .tokenizer import VayronByteTokenizer

FORMAT_VERSION = 2


@dataclass(frozen=True)
class ShardedTrainingConfig:
    steps: int = 100
    batch_size: int = 4
    learning_rate: float = 3e-4
    seed: int = 42
    validation_fraction: float = 0.05
    checkpoint_every_steps: int = 50
    max_validation_batches: int = 100
    device: str = "auto"

    def validate(self) -> None:
        if min(self.steps, self.batch_size, self.checkpoint_every_steps,
               self.max_validation_batches) < 1:
            raise ValueError("steps, batch size, and checkpoint limits must be positive")
        if self.learning_rate <= 0:
            raise ValueError("learning_rate must be positive")
        if not 0.01 <= self.validation_fraction <= 0.4:
            raise ValueError("validation_fraction must be between 0.01 and 0.4")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_manifest(root: Path) -> tuple[dict, str]:
    path = root / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"Dataset manifest not found: {path}")
    raw = path.read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("shards"), list):
        raise ValueError("Invalid Vayron dataset manifest")
    if not manifest["shards"]:
        raise ValueError("Dataset manifest contains no shards")
    for item in manifest["shards"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("Invalid shard entry in manifest")
        candidate = (root / item["path"]).resolve()
        if candidate.parent != root.resolve() or not candidate.is_file():
            raise ValueError("Shard path escapes dataset root or does not exist")
        if _sha256_file(candidate) != item.get("sha256"):
            raise ValueError(f"Shard checksum mismatch: {item['path']}")
    return manifest, hashlib.sha256(raw).hexdigest()


def _iter_records(root: Path, manifest: dict, allowed: set[str]) -> Iterator[dict]:
    for item in manifest["shards"]:
        path = root / item["path"]
        with path.open("r", encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError(f"Invalid record in {path.name}:{line_no}")
                text = record.get("text")
                license_id = record.get("license")
                source = record.get("source")
                record_id = record.get("id")
                if (not isinstance(text, str) or not text.strip()
                        or not isinstance(source, str) or not source.strip()
                        or not isinstance(record_id, str) or not record_id.strip()
                        or license_id not in allowed):
                    raise ValueError(f"Missing text/provenance or unapproved license in {path.name}:{line_no}")
                expected = record.get("content_sha256")
                actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if expected != actual:
                    raise ValueError(f"Record content checksum mismatch in {path.name}:{line_no}")
                yield record


def _is_validation(record: dict, fraction: float, seed: int) -> bool:
    identity = f"{seed}\0{record['source']}\0{record['id']}".encode("utf-8")
    value = int.from_bytes(hashlib.sha256(identity).digest()[:8], "big") / 2**64
    return value < fraction


def _batch_stream(root: Path, manifest: dict, allowed: set[str],
                  tokenizer: VayronByteTokenizer, seq_len: int, batch_size: int,
                  fraction: float, seed: int, validation: bool):
    while True:
        pending = []
        yielded = False
        for record in _iter_records(root, manifest, allowed):
            if _is_validation(record, fraction, seed) != validation:
                continue
            tokens = tokenizer.encode(record["text"])
            if len(tokens) < seq_len + 1:
                continue
            # Never create a training window across document boundaries.
            for start in range(0, len(tokens) - seq_len, seq_len):
                window = tokens[start:start + seq_len + 1]
                if len(window) != seq_len + 1:
                    continue
                pending.append(torch.tensor(window, dtype=torch.long))
                if len(pending) == batch_size:
                    yield torch.stack(pending)
                    yielded = True
                    pending = []
        if pending:
            # A final partial batch is valid; batch size need not be constant.
            yield torch.stack(pending)
            yielded = True
        if not yielded:
            split = "validation" if validation else "training"
            raise ValueError(f"No usable {split} token batches; add more approved records")


def _atomic_save(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        torch.save(payload, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@torch.no_grad()
def _validation_loss(model, batches, device, limit: int) -> float:
    model.eval()
    losses = []
    for index, batch in enumerate(batches):
        if index >= limit:
            break
        batch = batch.to(device)
        logits = model(batch[:, :-1])
        loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), batch[:, 1:].reshape(-1))
        if not torch.isfinite(loss):
            raise FloatingPointError("Non-finite validation loss")
        losses.append(float(loss.cpu()))
    model.train()
    if not losses:
        raise ValueError("Validation split produced no batches")
    return sum(losses) / len(losses)


def train_sharded(
    dataset_dir: str | Path,
    output_dir: str | Path,
    *,
    allowed_licenses: set[str],
    model_config: VayronModelConfig | None = None,
    training_config: ShardedTrainingConfig | None = None,
    resume_from: str | Path | None = None,
) -> dict:
    """Train from verified JSONL shards with bounded RAM and resumable checkpoints.

    The manifest's exact bytes and every shard checksum are pinned in the
    checkpoint. A resume refuses changed data, model settings, or license
    policy. The target step count is total steps, not additional steps.
    """
    root = Path(dataset_dir).resolve()
    output = Path(output_dir)
    if not allowed_licenses:
        raise ValueError("An explicit non-empty license allow-list is required")
    model_config = model_config or VayronModelConfig()
    config = training_config or ShardedTrainingConfig()
    model_config.validate()
    config.validate()
    manifest, manifest_sha = _load_manifest(root)
    allowed = set(allowed_licenses)
    tokenizer = VayronByteTokenizer()
    if model_config.vocab_size != tokenizer.vocab_size:
        raise ValueError("Model vocabulary does not match Vayron tokenizer")
    device = torch.device(
        "cuda" if config.device == "auto" and torch.cuda.is_available()
        else "cpu" if config.device == "auto" else config.device
    )
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but unavailable")
    torch.manual_seed(config.seed)
    model = VayronLanguageModel(model_config).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=config.learning_rate)
    checkpoint_path = output / "latest-sharded.pt"
    global_step = 0
    if resume_from is not None:
        saved = torch.load(Path(resume_from), map_location=device, weights_only=True)
        if saved.get("format_version") != FORMAT_VERSION:
            raise ValueError("Unsupported resume checkpoint format")
        if saved.get("dataset_manifest_sha256") != manifest_sha:
            raise ValueError("Dataset manifest changed; refusing unsafe resume")
        if saved.get("allowed_licenses") != sorted(allowed):
            raise ValueError("License policy changed; refusing unsafe resume")
        if saved.get("model_config") != model_config.__dict__:
            raise ValueError("Model configuration changed; refusing unsafe resume")
        saved_config = dict(saved.get("sharded_training_config", {}))
        requested_config = asdict(config)
        # The requested total step target may increase when extending a run.
        saved_config.pop("steps", None)
        requested_config.pop("steps", None)
        if saved_config != requested_config:
            raise ValueError("Training configuration changed; refusing unsafe resume")
        if config.steps < int(saved.get("global_step", 0)):
            raise ValueError("New total step target is below the saved training step")
        model.load_state_dict(saved["model_state_dict"], strict=True)
        optimizer.load_state_dict(saved["optimizer_state_dict"])
        global_step = int(saved["global_step"])
        torch.set_rng_state(saved["torch_rng_state"].cpu())

    train_batches = _batch_stream(
        root, manifest, allowed, tokenizer, model_config.max_seq_len,
        config.batch_size, config.validation_fraction, config.seed, False,
    )
    validation_batches = _batch_stream(
        root, manifest, allowed, tokenizer, model_config.max_seq_len,
        config.batch_size, config.validation_fraction, config.seed, True,
    )
    # Recreate the deterministic stream and advance to the saved cursor.
    for _ in range(global_step):
        next(train_batches)

    model.train()
    recent_losses = []
    while global_step < config.steps:
        batch = next(train_batches).to(device)
        optimizer.zero_grad(set_to_none=True)
        logits = model(batch[:, :-1])
        loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), batch[:, 1:].reshape(-1))
        if not torch.isfinite(loss):
            raise FloatingPointError("Non-finite training loss")
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        global_step += 1
        recent_losses.append(float(loss.detach().cpu()))
        if global_step % config.checkpoint_every_steps == 0 or global_step == config.steps:
            payload = {
                "format_version": FORMAT_VERSION,
                "model_state_dict": model.state_dict(),
                "optimizer_state_dict": optimizer.state_dict(),
                "torch_rng_state": torch.get_rng_state(),
                "model_config": model_config.__dict__,
                "tokenizer": tokenizer.to_dict(),
                "global_step": global_step,
                "dataset_manifest_sha256": manifest_sha,
                "allowed_licenses": sorted(allowed),
                "sharded_training_config": asdict(config),
                "data_provenance": {
                    "source": "Vayron verified JSONL shard manifest",
                    "license_note": "Per-record licenses checked against explicit allow-list",
                },
                "model_origin": "Vayron model initialized from random weights; no external model weights imported.",
            }
            _atomic_save(payload, checkpoint_path)

    validation = _validation_loss(model, validation_batches, device, config.max_validation_batches)
    final_path = output / "vayron-sharded.pt"
    final_payload = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    _atomic_save(final_payload, final_path)
    report = {
        "checkpoint": str(final_path),
        "resume_checkpoint": str(checkpoint_path),
        "steps": global_step,
        "mean_recent_train_loss": sum(recent_losses) / len(recent_losses) if recent_losses else None,
        "validation_loss": validation,
        "device": str(device),
        "dataset_manifest_sha256": manifest_sha,
        "allowed_licenses": sorted(allowed),
        "warning": "Training mechanics only; capability requires large lawful data and held-out evaluation.",
    }
    report_path = output / "sharded-training-report.json"
    temporary = report_path.with_name(report_path.name + ".tmp")
    temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
    os.replace(temporary, report_path)
    return report
