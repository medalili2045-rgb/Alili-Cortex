# VAYRON_CORE

The independent, provider-agnostic software foundation of **Alili Vayron**.

## Implemented layers

- **Core engine:** capability registry, deterministic bootstrap behavior, and local SQLite memory.
- **18 specialist heads:** THINK_yzn, REASON_yzn, SEARCH_yzn, FLASH_yzn, LEARN_yzn, MEMORY_yzn, CODE_yzn, BUILD_yzn, VISION_yzn, VERIFY_yzn, EVOLVE_yzn, KNOW_yzn, SKILL_yzn, RESEARCH_yzn, SELFTEST_yzn, GUARD_yzn, TOOLMAKER_yzn, CODEAUDIT_yzn. These are routing profiles, not separate trained networks.
- **Orchestration:** task planning, approval flags for sensitive operations, result-structure verification, and review-gated knowledge intake.
- **Assistant composition:** VayronAssistant joins the head router, planner, verification report, and a registered local model runtime.
- **Tokenizer:** Vayron-owned UTF-8 byte tokenizer, supporting Arabic, English, French and code without a pretrained vocabulary.
- **Neural baseline:** a compact decoder-only causal Transformer implemented directly in PyTorch, initialized from random weights.
- **Vision pathway (optional):** frozen SigLIP 2 Base image features, a trainable Vayron-width projector, bounded visual tokens, and image-prefix/text multimodal forward pass. Pretrained encoder weights remain third-party assets.
- **Local inference:** TorchCheckpointAdapter loads a Vayron checkpoint and registers it with ModelRuntime without external APIs.
- **Training pipeline:** deterministic seed, AdamW, gradient clipping, train/validation split, loss checks, checkpoint save/load, and source/license provenance fields. A bounded-memory sharded trainer now streams verified JSONL shards, checks every shard and record checksum, enforces an explicit per-record license allow-list, splits by stable document identity, and resumes from checkpoints.
- **CI:** GitHub Actions test matrix for Python 3.11 and 3.12, including a tiny CPU training and local checkpoint-inference smoke test.

## Install and test

Core only:

    python -m pip install -e ".[dev]"
    python -m pytest -q

Neural training and local inference:

    python -m pip install -e ".[dev,train]"
    python -m pytest -q

Tiny local training example (use only a corpus you are legally allowed to train on):

    python scripts/train_smoke.py --data corpus.txt --source "your dataset identifier" --license "exact license or permission" --steps 20

The smoke command creates artifacts/vayron-smoke/vayron-small.pt and a JSON report. Register that checkpoint using TorchCheckpointAdapter to run the small local model. This proves only that a small training and inference path executes; it does not establish model quality.\n\nFor larger JSONL shard datasets prepared by data_pipeline.py, use the bounded-memory trainer:\n\n    python scripts/train_sharded.py --data data/approved --output artifacts/vayron-sharded --license CC0-1.0 --steps 100\n\nRepeat --license for every approved identifier. The trainer verifies manifest and shard SHA-256 values before training, rejects records outside the explicit allow-list, pins the manifest/policy in checkpoints, and writes a resumable latest-sharded.pt plus a final inference checkpoint. Resume by passing --resume artifacts/vayron-sharded/latest-sharded.pt and increasing --steps. This is still a small baseline trainer, not a distributed or production-scale pretraining system.

Optional image encoder (downloads model files when initialized):

    python -m pip install -e ".[vision]"

The default SigLIP 2 Base checkpoint is `google/siglip2-base-patch16-224` (Apache-2.0 model card). The adapter freezes that encoder and trains only the Vayron projector by default. Its image tokens must be passed to `VayronLanguageModel.forward_multimodal`; the visual path is a foundation, not a claim of trained image understanding. Set `local_files_only=True` to prevent model downloads.

## Multimodal image-caption training

The optional vision pathway can be trained with paired local images and licensed
captions using `multimodal_caption_step`. The SigLIP encoder remains frozen;
the Vayron visual projector and language model receive the optimization step.
Use `save_multimodal_checkpoint` and `load_multimodal_checkpoint` to persist
and restore the projector, Vayron language weights, optimizer state, step, and
data provenance. Frozen third-party encoder weights are deliberately excluded
from Vayron checkpoints and must be made available separately at inference.

This is a training primitive, not a complete dataset trainer: callers remain
responsible for lawful data acquisition, batching, epoch scheduling, evaluation,
and recording the actual source and license of every training corpus.

## Originality and interoperability

Vayron owns its tokenizer baseline, neural-model definition, orchestration contracts, routing, and memory policy. Third-party frameworks may provide tensor kernels, optimization, or optional tooling, but Vayron checkpoints must be trained from Vayron's own initialization and lawful, documented data. Never relabel third-party weights as original Vayron weights.

The core has no mandatory external AI API, paid service, API key, credit card, or billing integration. Optional adapters remain replaceable.

## Important limitations

- The 18 heads currently route requests by transparent keyword matching. They are not 18 trained specialist models.
- The neural model is a deliberately tiny baseline, not a competitive general-purpose assistant. Byte tokenization is robust but inefficient.
- A passing smoke test proves the code path works; it does not prove useful language capability.
- No large corpus has been supplied, no long pretraining run has occurred, and no capable production checkpoint exists yet.
- The VISION_yzn head is still a routing profile; an optional SigLIP 2 encoder/projector pathway now exists, but no multimodal dataset, projector training run, or image-understanding benchmark has been completed.
- Continuous unattended weight updates are disabled. Knowledge ingestion is reviewed and distinct from model training.
- The assistant can only generate after a valid local checkpoint is registered; no trained checkpoint is bundled yet.

A serious foundation model requires a much larger licensed corpus, robust tokenizer experiments, architecture ablations, scalable compute, long training runs, held-out benchmarks, safety evaluations, and hardware-specific inference optimization.

## Safety

External actions, deployments, deletion, payments, and account changes require explicit permission. No autonomous self-modification or unattended weight updates are enabled.
