import numpy as np
import pytest

from forge.models.cnn import CNNConfig, CNNQualityModel
from forge.models.cnn_keras import KerasCNN, keras_inputs

from .test_cnn import QUALITY, _cycles


@pytest.mark.parametrize("only", [True, False])
def test_channel_order_and_mask(only):
    model = KerasCNN(QUALITY, CNNConfig(signal_only=only))
    frame = _cycles(0)
    frame.loc[0, "signal_status"] = "missing"
    raw = model._raw_inputs(frame)
    model._fit_normalization(raw)
    tensors = model._normalize(raw)
    power, vib, mask, context = keras_inputs(tensors)
    assert power.shape == (len(frame), 250, 1)
    assert vib.shape == (len(frame), 512, 1)
    assert not mask[0].any() and not vib[0].any() and not power[0].any()
    assert context.shape[1] == 2 * len(model.context_columns)
    np.testing.assert_array_equal(vib[:, :, 0], tensors[1].numpy()[:, 0, :])


@pytest.mark.slow
@pytest.mark.parametrize("only", [True, False])
def test_tensorflow_architecture_and_training(only):
    config = CNNConfig(signal_only=only, epochs=1, channels=3)
    model = KerasCNN(QUALITY, config).fit(_cycles(0), _cycles(1))
    original = CNNQualityModel(QUALITY, config)._new_network()
    assert model.keras_model.count_params() == sum(p.numel() for p in original.parameters())
    test = _cycles(2)
    result = model.predict(test)
    assert result.cycle_id.equals(test.cycle_id)
    assert np.isfinite(result.pred_bore_dev_um).all()
    assert result.p_nonconforming.between(0, 1).all()
