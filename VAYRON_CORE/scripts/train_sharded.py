"""Train Vayron from a verified, sharded JSONL dataset without loading it all into RAM."""
import argparse

from vayron_core.neural import VayronModelConfig
from vayron_core.sharded_training import ShardedTrainingConfig, train_sharded


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, help="Directory containing manifest.json and text shards")
    parser.add_argument("--output", default="artifacts/vayron-sharded")
    parser.add_argument("--license", action="append", required=True,
                        help="Explicitly approved SPDX/license identifier; repeat as needed")
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--sequence-length", type=int, default=128)
    parser.add_argument("--width", type=int, default=128)
    parser.add_argument("--layers", type=int, default=4)
    parser.add_argument("--device", default="auto", help="auto, cpu, or a supported torch device")
    parser.add_argument("--resume", default=None, help="Existing latest-sharded.pt checkpoint")
    args = parser.parse_args()

    model = VayronModelConfig(
        d_model=args.width,
        n_heads=4,
        n_layers=args.layers,
        max_seq_len=args.sequence_length,
    )
    training = ShardedTrainingConfig(
        steps=args.steps,
        batch_size=args.batch_size,
        device=args.device,
    )
    report = train_sharded(
        args.data,
        args.output,
        allowed_licenses=set(args.license),
        model_config=model,
        training_config=training,
        resume_from=args.resume,
    )
    print(report)


if __name__ == "__main__":
    main()
