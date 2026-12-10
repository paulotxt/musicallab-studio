"""ChordNet (ISMIR 2019 large-vocabulary chord recognition), inference only.

Adapted from lv-chordia (github.com/openmirlab/lv-chordia, commit 91f77c5),
lv_chordia/chordnet_ismir_naive.py and lv_chordia/mir/nn/network.py.
MIT License, Copyright (c) 2023 Music X Lab; see LICENSE in this folder.

Changes: the class derives from `nn.Module` directly (the original `NetworkBehavior` only moved
the module to a device and set eval mode); `ChordNetCNN` and the data-parallel path were left
out; `infer` takes the device explicitly. Layers, shapes and output heads are unchanged, so the
published state dicts load with strict=True.
"""

from __future__ import annotations

import copy

import torch
import torch.nn as nn
import torch.nn.functional as F

from .complex_chord import ChordTypeLimit

SHIFT_HIGH = 6
SHIFT_STEP = 3
SPEC_DIM = 252
CQT_BINS = 288  # CQTV2: F#0, 36 bins per octave, 8 octaves

chord_limit = ChordTypeLimit(
    triad_limit=6,
    seventh_limit=3,
    ninth_limit=3,
    eleventh_limit=2,
    thirteenth_limit=2,
)


class CNNFeatureExtractor(nn.Module):
    def norm_layer(self, channels: int) -> nn.Module:
        return nn.InstanceNorm2d(channels)

    def __init__(self) -> None:
        super().__init__()
        self.cdim1 = 16
        self.cdim2 = 32
        self.cdim3 = 64
        self.cdim4 = 80
        self.conv1a = nn.Conv2d(1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1a = self.norm_layer(self.cdim1)
        self.conv1b = nn.Conv2d(self.cdim1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1b = self.norm_layer(self.cdim1)
        self.conv1c = nn.Conv2d(self.cdim1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1c = self.norm_layer(self.cdim1)
        self.pool1 = nn.MaxPool2d((1, 3))
        self.conv2a = nn.Conv2d(self.cdim1, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2a = self.norm_layer(self.cdim2)
        self.conv2b = nn.Conv2d(self.cdim2, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2b = self.norm_layer(self.cdim2)
        self.conv2c = nn.Conv2d(self.cdim2, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2c = self.norm_layer(self.cdim2)
        self.pool2 = nn.MaxPool2d((1, 3))
        self.conv3a = nn.Conv2d(self.cdim2, self.cdim3, (3, 3), padding=(1, 1))
        self.norm3a = self.norm_layer(self.cdim3)
        self.conv3b = nn.Conv2d(self.cdim3, self.cdim3, (3, 3), padding=(1, 1))
        self.norm3b = self.norm_layer(self.cdim3)
        self.pool3 = nn.MaxPool2d((1, 4))
        self.conv4a = nn.Conv2d(self.cdim3, self.cdim4, (3, 3), padding=(1, 0))
        self.norm4a = self.norm_layer(self.cdim4)
        self.conv4b = nn.Conv2d(self.cdim4, self.cdim4, (3, 3), padding=(1, 0))
        self.norm4b = self.norm_layer(self.cdim4)
        self.output_size = 3 * self.cdim4

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        assert len(x.shape) == 3
        batch_size = x.shape[0]
        seq_length = x.shape[1]
        x = x.view((batch_size, 1, seq_length, SPEC_DIM))
        x = F.selu(self.norm1a(self.conv1a(x)))
        x = F.selu(self.norm1b(self.conv1b(x)))
        x = F.selu(self.norm1c(self.conv1c(x)))
        x = self.pool1(x)
        x = F.selu(self.norm2a(self.conv2a(x)))
        x = F.selu(self.norm2b(self.conv2b(x)))
        x = F.selu(self.norm2c(self.conv2c(x)))
        x = self.pool2(x)
        x = F.selu(self.norm3a(self.conv3a(x)))
        x = F.selu(self.norm3b(self.conv3b(x)))
        x = self.pool3(x)
        x = F.selu(self.norm4a(self.conv4a(x)))
        x = F.selu(self.norm4b(self.conv4b(x)))
        return x.transpose(1, 2).contiguous().view((batch_size, seq_length, self.output_size))


class ChordNet(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.audio_feature_block = CNNFeatureExtractor()
        self.condition_linear = nn.Linear(self.audio_feature_block.output_size + 12 + chord_limit.triad_limit + 12, 128)
        self.hidden_dim1 = 192
        self.lstm1 = nn.LSTM(
            input_size=self.audio_feature_block.output_size,
            hidden_size=self.hidden_dim1 // 2,
            num_layers=1,
            bidirectional=True,
            batch_first=True,
        )
        self.output_dim1 = chord_limit.triad_limit * 12 + 2 + 12
        self.output_dim2 = (chord_limit.seventh_limit + chord_limit.ninth_limit + chord_limit.eleventh_limit
                            + chord_limit.thirteenth_limit + 4)
        self.final_fc1 = nn.Linear(self.hidden_dim1, self.output_dim1 + self.output_dim2)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, ...]:
        return self.heads(self.audio_feature_block(x), self.lstm1, self.final_fc1)

    def heads(self, x: torch.Tensor, lstm: nn.LSTM, fc: nn.Linear) -> tuple[torch.Tensor, ...]:
        batch_size = x.shape[0]
        seq_length = x.shape[1]
        zeros = torch.zeros(2, batch_size, self.hidden_dim1 // 2, device=x.device)
        x1 = lstm(x, (zeros, zeros.clone()))[0]
        x1 = fc(x1).reshape((batch_size * seq_length, self.output_dim1 + self.output_dim2))
        bass_del = chord_limit.bass_slice_begin + 12 + 1
        seventh_del = bass_del + chord_limit.seventh_limit + 1
        ninth_del = seventh_del + chord_limit.ninth_limit + 1
        eleventh_del = ninth_del + chord_limit.eleventh_limit + 1
        thirteenth_del = eleventh_del + chord_limit.thirteenth_limit + 1
        return (x1[:, :chord_limit.bass_slice_begin],
                x1[:, chord_limit.bass_slice_begin:bass_del],
                x1[:, bass_del:seventh_del],
                x1[:, seventh_del:ninth_del],
                x1[:, ninth_del:eleventh_del],
                x1[:, eleventh_del:thirteenth_del])

    @torch.no_grad()
    def infer(self, cqt: torch.Tensor, lstm_on_cpu: bool = False) -> tuple[torch.Tensor, ...]:
        """cqt: (frames, 288) magnitude on the model's device. Returns six (frames, k) probability
        tensors: triad, bass, 7th, 9th, 11th, 13th (softmax per head, as the original).

        lstm_on_cpu: the convolutions stay on the model's device and the LSTM runs on the CPU.
        cuDNN refuses very long sequences (CUDNN_STATUS_NOT_SUPPORTED, ~30 min songs); the CPU
        LSTM is the same math on the same features."""
        seq_length = cqt.shape[0]
        x = cqt[:, SHIFT_HIGH * SHIFT_STEP:SHIFT_HIGH * SHIFT_STEP + SPEC_DIM].reshape((1, seq_length, SPEC_DIM))
        if not lstm_on_cpu:
            return tuple(F.softmax(head, dim=1) for head in self(x))
        features = self.audio_feature_block(x).cpu()
        lstm = copy.deepcopy(self.lstm1).cpu()
        fc = copy.deepcopy(self.final_fc1).cpu()
        return tuple(F.softmax(head, dim=1) for head in self.heads(features, lstm, fc))
