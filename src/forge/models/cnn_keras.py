"""SIM Keras comparison. Run uv run --extra tf python -m forge.models.cnn_keras."""

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from forge.contracts import (
    ReportEnvelope,
    Source,
    collect_versions,
    current_git_commit,
    fingerprint,
)
from forge.evaluation.reports import report_table
from forge.models import cnn


def keras_inputs(inputs):
    power, vibration, available, context = inputs
    return [
        power.transpose(1, 2).numpy(),
        vibration.transpose(1, 2).numpy(),
        available.numpy(),
        context.numpy(),
    ]


def build_network(config, n_context):
    from tensorflow import keras

    layers = keras.layers
    inputs = [keras.Input((count, 1)) for _, count in config.windows.values()]
    flags = keras.Input((2,))
    context = keras.Input((n_context,))
    branches = []
    for i, signal in enumerate(inputs):
        x = layers.Conv1D(config.channels, 9, padding="same", activation="silu")(signal)
        # TF SAME on even windows would shift the stride-two convolution by one sample.
        x = layers.ZeroPadding1D(2)(x)
        x = layers.Conv1D(config.channels, 5, strides=2, activation="silu")(x)
        x = layers.GlobalAveragePooling1D()(x)
        branches.append(x * flags[:, i : i + 1])
    fused = layers.Concatenate()([*branches, flags, context])
    fused = layers.Dense(2 * config.channels, activation="silu")(fused)
    return keras.Model([*inputs, flags, context], [layers.Dense(1)(fused), layers.Dense(1)(fused)])


class KerasCNN(cnn.CNNQualityModel):
    """Reuse C11 input validation, normalization, labels, batching and sigmoid."""

    def _fit(self, train_x, train_y, train_class, val_x, val_y, val_class, weight):
        import tensorflow as tf

        tf.keras.utils.set_random_seed(self.config.seed)
        network = build_network(self.config, train_x[-1].shape[1])
        optimizer = tf.keras.optimizers.Adam(self.config.learning_rate, epsilon=1e-8)
        huber = tf.keras.losses.Huber()
        rng = np.random.default_rng(self.config.seed)
        x = keras_inputs(train_x)
        vx = keras_inputs(val_x)
        y = train_y.numpy()
        labels = train_class.numpy()

        def loss(inputs, points, classes, training):
            point, logit = network(inputs, training=training)
            bce = tf.nn.weighted_cross_entropy_with_logits(
                labels=classes, logits=logit[:, 0], pos_weight=float(weight)
            )
            return huber(points[:, None], point) + self.config.pc_weight * tf.reduce_mean(bce)

        best = float("inf")
        self.history = []
        for epoch in range(1, self.config.epochs + 1):
            order = rng.permutation(len(y))
            for start in range(0, len(order), self.config.batch_size):
                idx = order[start : start + self.config.batch_size]
                with tf.GradientTape() as tape:
                    value = loss([v[idx] for v in x], y[idx], labels[idx], True)
                gradients = tape.gradient(value, network.trainable_weights)
                optimizer.apply_gradients(zip(gradients, network.trainable_weights, strict=True))
            valid = float(loss(vx, val_y.numpy(), val_class.numpy(), False))
            if not np.isfinite(valid):
                raise ValueError("perte de validation non finie")
            self.history.append({"epoch": epoch, "validation_loss": valid})
            if valid < best:
                best = valid
                self.best_epoch = epoch
                weights = network.get_weights()
            if epoch - self.best_epoch >= self.config.patience:
                break
        network.set_weights(weights)
        self.keras_model = network

        def forward(*args):
            return tuple(
                torch.from_numpy(output.numpy()[:, 0])
                for output in network(keras_inputs(args), training=False)
            )

        self.network = forward

    def save(self, directory):
        raise NotImplementedError("comparaison uniquement, sans publication dans le registre")


def dataset(data, reference):
    manifest = json.loads((data / "manifest.json").read_bytes())
    tables = cnn.load_tables(data / "curated")
    truth = pd.read_parquet(data / "truth/truth.parquet")
    hashes = {
        "curated_tables_without_signals": cnn._data_sha256(data, manifest),
        "signals": fingerprint(tables["signals"], "signals"),
        "simulated_truth": fingerprint(truth, "truth"),
    }
    if (
        reference.source != Source.SIM
        or hashes != reference.config["data_hashes"]
        or manifest["splits"] != reference.partitions
    ):
        raise ValueError("données différentes de C11")
    frame, _ = cnn.build_features(tables)
    frame["partition"] = cnn.temporal_split(
        frame.end_ts, cnn.bounds_from_manifest(manifest)
    ).to_numpy()
    signals = cnn._signals_by_cycle(tables["signals"])
    frame["signals"] = [signals.get(key, {}) for key in frame.cycle_id]
    quality = reference.config["quality"]
    frame = cnn._labelled(frame, tables["measurements"], quality)
    frame[cnn.LABEL] = cnn.nonconforming_label(frame, quality)
    return frame, truth, manifest["config"]["calendar"]["timezone"]


def evaluate():
    import tensorflow as tf

    ref = ReportEnvelope.read("docs/evidence/C11/cnn_demo.json")
    config = cnn.CNNTrainConfig.model_validate(ref.config["train"])
    tf.config.threading.set_intra_op_parallelism_threads(config.cpu_threads)
    tf.config.threading.set_inter_op_parallelism_threads(1)
    tf.config.experimental.enable_op_determinism()
    torch.set_num_threads(config.cpu_threads)
    frame, truth, timezone = dataset(Path(config.data), ref)
    train = frame[frame.partition == "train"]
    validation = frame[(frame.partition == "validation") & frame[cnn.TARGET].notna()]
    test = cnn._Test(frame, truth, timezone, config.n_boot, config.seeds[0])
    rows = [dict(row) for row in ref.metrics["table"]]
    models = {}
    for only, label, section, latency in [
        (False, "CNN + contexte", "cnn_with_context_runs", "latency"),
        (True, "CNN signaux seuls", "cnn_signal_only_runs", "latency_signal_only"),
    ]:
        original = next(r for r in rows if r["modèle"] == label)
        original.update(
            {
                "modèle": "PyTorch " + label,
                "fit_s": ref.metrics[section][str(ref.seed)]["fit_seconds"],
                "p95_ms": ref.metrics[latency]["p95_ms"],
            }
        )
        models[label] = {}
        for seed in config.seeds:
            settings = cnn.CNNConfig(**config.model.model_dump(), signal_only=only, seed=seed)
            model = KerasCNN(ref.config["quality"], settings)
            start = time.perf_counter()
            model.fit(train, validation)
            duration = time.perf_counter() - start
            threshold = cnn._threshold(
                validation, model.predict(validation)[cnn.PREDICTIONS[1]].to_numpy()
            )
            output = model.predict(test.frame)
            result = test.evaluate(*(output[key].to_numpy() for key in cnn.PREDICTIONS), threshold)
            models[label][str(seed)] = {
                "fit_s": duration,
                "metrics": result,
                "epoch": model.best_epoch,
            }
            if seed == ref.seed:
                timing = cnn._latency(model, test.frame, config.latency_cycles)
                rows.append(
                    test.row("Keras " + label, result)
                    | {"fit_s": duration, "p95_ms": timing["p95_ms"]}
                )
    return ReportEnvelope(
        source=Source.SIM,
        seed=ref.seed,
        git_commit=current_git_commit(),
        versions=collect_versions() | collect_versions(["tensorflow", "keras"]),
        data_sha256=ref.data_sha256,
        config=config.model_dump(),
        partitions=ref.partitions,
        metrics={"table": rows, "runs": models},
        limitations=[
            *ref.limitations,
            "PyTorch reprend le rapport C11. Chronométrages séparés, Keras inclut la conversion de format.",
            "Initialisation Glorot et biais nuls pour Keras. PyTorch utilise son initialisation uniforme. Les permutations et arrondis float32 peuvent différer malgré les mêmes graines.",
        ],
    )


if __name__ == "__main__":
    report = evaluate()
    dest = Path("docs/evidence/C26/keras.json")
    report.write(dest)
    dest.with_suffix(".md").write_text(report_table(report))
