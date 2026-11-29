import hashlib
import json

import pytest
torch = pytest.importorskip("torch")

from vayron_core.neural import VayronModelConfig
from vayron_core.sharded_training import ShardedTrainingConfig, train_sharded
from vayron_core.training import load_checkpoint_bundle


def _dataset(root):
    root.mkdir()
    rows = []
    for index in range(60):
        text = (
            f"Vayron licensed training document number {index}. "
            "Arabic العربية English and French français. "
        ) * 8
        rows.append({
            "id": f"doc-{index}",
            "source": "cc0-fixture",
            "license": "CC0-1.0",
            "language": "mul",
            "text": text,
            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        })
    shard = root / "text-000000.jsonl"
    shard.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    manifest = {
        "format_version": 1,
        "shards": [{
            "path": shard.name,
            "sha256": hashlib.sha256(shard.read_bytes()).hexdigest(),
        }],
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _configs(steps):
    model = VayronModelConfig(
        d_model=16, n_heads=4, n_layers=1, max_seq_len=8, dropout=0.0
    )
    training = ShardedTrainingConfig(
        steps=steps, batch_size=2, checkpoint_every_steps=1,
        max_validation_batches=2, validation_fraction=0.2, device="cpu",
    )
    return model, training


def test_sharded_training_writes_loadable_checkpoint_and_report(tmp_path):
    data = tmp_path / "dataset"
    _dataset(data)
    model, config = _configs(2)
    report = train_sharded(
        data, tmp_path / "out", allowed_licenses={"CC0-1.0"},
        model_config=model, training_config=config,
    )
    assert report["steps"] == 2
    assert report["validation_loss"] > 0
    loaded, checkpoint = load_checkpoint_bundle(report["checkpoint"])
    assert not loaded.training
    assert checkpoint["global_step"] == 2
    assert (tmp_path / "out" / "sharded-training-report.json").is_file()


def test_sharded_training_resumes_and_allows_higher_total_step_target(tmp_path):
    data = tmp_path / "dataset"
    _dataset(data)
    model, first_config = _configs(1)
    first = train_sharded(
        data, tmp_path / "out", allowed_licenses={"CC0-1.0"},
        model_config=model, training_config=first_config,
    )
    _, extended_config = _configs(2)
    resumed = train_sharded(
        data, tmp_path / "out", allowed_licenses={"CC0-1.0"},
        model_config=model, training_config=extended_config,
        resume_from=first["resume_checkpoint"],
    )
    assert resumed["steps"] == 2


def test_sharded_training_rejects_tampered_shard(tmp_path):
    data = tmp_path / "dataset"
    _dataset(data)
    shard = data / "text-000000.jsonl"
    shard.write_text(shard.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    model, config = _configs(1)
    with pytest.raises(ValueError, match="checksum"):
        train_sharded(
            data, tmp_path / "out", allowed_licenses={"CC0-1.0"},
            model_config=model, training_config=config,
        )


def test_sharded_training_requires_explicit_license_allow_list(tmp_path):
    data = tmp_path / "dataset"
    _dataset(data)
    model, config = _configs(1)
    with pytest.raises(ValueError, match="allow-list"):
        train_sharded(
            data, tmp_path / "out", allowed_licenses=set(),
            model_config=model, training_config=config,
        )
