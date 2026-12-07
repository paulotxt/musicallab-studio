"""Mel-Band RoFormer (inference only), vendored for the "Voz refinada" pipeline (ADR-017).

Derived from `models/bs_roformer/mel_band_roformer.py` and `attend.py` of
https://github.com/ZFTurbo/Music-Source-Separation-Training (itself based on
https://github.com/lucidrains/BS-RoFormer). Changes: training/loss code, linear attention, PoPE,
gradient checkpointing and the beartype decorators removed; attention calls PyTorch's
scaled_dot_product_attention directly; the librosa mel filter bank is reimplemented in NumPy
(`mel_filter_bank`, Slaney scale and norm, librosa's defaults) so librosa is not a dependency.
Parameter names are unchanged, so original checkpoints load with strict=True.

MIT License

Copyright (c) 2024 Roman Solovyev (ZFTurbo)
Copyright (c) 2023 Phil Wang

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import numpy as np
import torch
import torch.nn.functional as F
from einops import pack, rearrange, reduce, repeat, unpack
from rotary_embedding_torch import RotaryEmbedding
from torch import nn
from torch.nn import Module, ModuleList


# -- mel filter bank (librosa.filters.mel with its defaults: htk=False, norm="slaney") ---------
def _hz_to_mel(freqs: np.ndarray) -> np.ndarray:
    f_sp = 200.0 / 3
    mels = freqs / f_sp
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    log_t = freqs >= min_log_hz
    mels = np.where(log_t, min_log_mel + np.log(np.maximum(freqs, 1e-10) / min_log_hz) / logstep, mels)
    return mels


def _mel_to_hz(mels: np.ndarray) -> np.ndarray:
    f_sp = 200.0 / 3
    freqs = f_sp * mels
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    log_t = mels >= min_log_mel
    return np.where(log_t, min_log_hz * np.exp(logstep * (mels - min_log_mel)), freqs)


def mel_filter_bank(sr: int, n_fft: int, n_mels: int) -> np.ndarray:
    """(n_mels, 1 + n_fft // 2) float32 weights, same algorithm as librosa.filters.mel."""
    fftfreqs = np.fft.rfftfreq(n=n_fft, d=1.0 / sr)
    mel_min, mel_max = _hz_to_mel(np.array([0.0])), _hz_to_mel(np.array([sr / 2.0]))
    mel_f = _mel_to_hz(np.linspace(mel_min[0], mel_max[0], n_mels + 2))
    fdiff = np.diff(mel_f)
    ramps = np.subtract.outer(mel_f, fftfreqs)
    weights = np.zeros((n_mels, 1 + n_fft // 2), dtype=np.float32)
    for i in range(n_mels):
        lower = -ramps[i] / fdiff[i]
        upper = ramps[i + 2] / fdiff[i + 1]
        weights[i] = np.maximum(0, np.minimum(lower, upper))
    enorm = 2.0 / (mel_f[2: n_mels + 2] - mel_f[:n_mels])
    weights *= enorm[:, np.newaxis]
    return weights


# -- building blocks ---------------------------------------------------------------------------
class RMSNorm(Module):
    def __init__(self, dim: int) -> None:
        super().__init__()
        self.scale = dim ** 0.5
        self.gamma = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.normalize(x, dim=-1) * self.scale * self.gamma


class FeedForward(Module):
    def __init__(self, dim: int, mult: int = 4) -> None:
        super().__init__()
        dim_inner = int(dim * mult)
        self.net = nn.Sequential(
            RMSNorm(dim), nn.Linear(dim, dim_inner), nn.GELU(), nn.Dropout(0.0),
            nn.Linear(dim_inner, dim), nn.Dropout(0.0),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class Attend(Module):
    """Holds no parameters; kept as a module so the parameter paths match the checkpoints."""

    def forward(self, q: torch.Tensor, k: torch.Tensor, v: torch.Tensor) -> torch.Tensor:
        return F.scaled_dot_product_attention(q, k, v)


class Attention(Module):
    def __init__(self, dim: int, heads: int, dim_head: int, rotary_embed: RotaryEmbedding) -> None:
        super().__init__()
        self.heads = heads
        dim_inner = heads * dim_head
        self.rotary_embed = rotary_embed
        self.attend = Attend()
        self.norm = RMSNorm(dim)
        self.to_qkv = nn.Linear(dim, dim_inner * 3, bias=False)
        self.to_gates = nn.Linear(dim, heads)
        self.to_out = nn.Sequential(nn.Linear(dim_inner, dim, bias=False), nn.Dropout(0.0))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.norm(x)
        q, k, v = rearrange(self.to_qkv(x), "b n (qkv h d) -> qkv b h n d", qkv=3, h=self.heads)
        q = self.rotary_embed.rotate_queries_or_keys(q)
        k = self.rotary_embed.rotate_queries_or_keys(k)
        out = self.attend(q, k, v)
        gates = self.to_gates(x)
        out = out * rearrange(gates, "b n h -> b h n 1").sigmoid()
        out = rearrange(out, "b h n d -> b n (h d)")
        return self.to_out(out)


class Transformer(Module):
    def __init__(self, *, dim: int, depth: int, dim_head: int, heads: int,
                 rotary_embed: RotaryEmbedding) -> None:
        super().__init__()
        self.layers = ModuleList([
            ModuleList([
                Attention(dim=dim, heads=heads, dim_head=dim_head, rotary_embed=rotary_embed),
                FeedForward(dim=dim),
            ])
            for _ in range(depth)
        ])
        self.norm = RMSNorm(dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        for attn, ff in self.layers:
            x = attn(x) + x
            x = ff(x) + x
        return self.norm(x)


class BandSplit(Module):
    def __init__(self, dim: int, dim_inputs: tuple[int, ...]) -> None:
        super().__init__()
        self.dim_inputs = dim_inputs
        self.to_features = ModuleList([nn.Sequential(RMSNorm(d), nn.Linear(d, dim)) for d in dim_inputs])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        parts = x.split(self.dim_inputs, dim=-1)
        return torch.stack([f(p) for p, f in zip(parts, self.to_features, strict=True)], dim=-2)


def _mlp(dim_in: int, dim_out: int, dim_hidden: int, depth: int) -> nn.Sequential:
    dims = (dim_in, *((dim_hidden,) * depth), dim_out)
    net: list[nn.Module] = []
    for ind, (a, b) in enumerate(zip(dims[:-1], dims[1:], strict=True)):
        net.append(nn.Linear(a, b))
        if ind != len(dims) - 2:
            net.append(nn.Tanh())
    return nn.Sequential(*net)


class MaskEstimator(Module):
    def __init__(self, dim: int, dim_inputs: tuple[int, ...], depth: int, mlp_expansion_factor: int = 4) -> None:
        super().__init__()
        self.dim_inputs = dim_inputs
        dim_hidden = dim * mlp_expansion_factor
        self.to_freqs = ModuleList([
            nn.Sequential(_mlp(dim, d * 2, dim_hidden=dim_hidden, depth=depth), nn.GLU(dim=-1))
            for d in dim_inputs
        ])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        bands = x.unbind(dim=-2)
        return torch.cat([mlp(b) for b, mlp in zip(bands, self.to_freqs, strict=True)], dim=-1)


class MelBandRoformer(Module):
    def __init__(
        self,
        dim: int,
        *,
        depth: int,
        stereo: bool = False,
        num_stems: int = 1,
        time_transformer_depth: int = 2,
        freq_transformer_depth: int = 2,
        num_bands: int = 60,
        dim_head: int = 64,
        heads: int = 8,
        sample_rate: int = 44100,
        stft_n_fft: int = 2048,
        stft_hop_length: int = 512,
        stft_win_length: int = 2048,
        stft_normalized: bool = False,
        mask_estimator_depth: int = 1,
        mlp_expansion_factor: int = 4,
        zero_dc: bool = True,
    ) -> None:
        super().__init__()
        self.stereo = stereo
        self.audio_channels = 2 if stereo else 1
        self.num_stems = num_stems
        self.zero_dc = zero_dc

        time_rotary_embed = RotaryEmbedding(dim=dim_head)
        freq_rotary_embed = RotaryEmbedding(dim=dim_head)
        kwargs = dict(dim=dim, heads=heads, dim_head=dim_head)
        self.layers = ModuleList([
            ModuleList([
                Transformer(depth=time_transformer_depth, rotary_embed=time_rotary_embed, **kwargs),
                Transformer(depth=freq_transformer_depth, rotary_embed=freq_rotary_embed, **kwargs),
            ])
            for _ in range(depth)
        ])

        self.stft_win_length = stft_win_length
        self.stft_kwargs = dict(
            n_fft=stft_n_fft, hop_length=stft_hop_length, win_length=stft_win_length,
            normalized=stft_normalized,
        )
        freqs = stft_n_fft // 2 + 1

        mel = torch.from_numpy(mel_filter_bank(sample_rate, stft_n_fft, num_bands))
        mel[0][0] = 1.0   # as upstream: the first bin is otherwise uncovered
        mel[-1, -1] = 1.0  # as upstream: some platforms give 0.0 instead of ~1.9e-18
        freqs_per_band = mel > 0
        if not bool(freqs_per_band.any(dim=0).all()):
            raise ValueError("mel bands must cover every frequency")

        freq_indices = repeat(torch.arange(freqs), "f -> b f", b=num_bands)[freqs_per_band]
        if stereo:
            freq_indices = repeat(freq_indices, "f -> f s", s=2)
            freq_indices = freq_indices * 2 + torch.arange(2)
            freq_indices = rearrange(freq_indices, "f s -> (f s)")
        self.register_buffer("freq_indices", freq_indices, persistent=False)
        self.register_buffer("freqs_per_band", freqs_per_band, persistent=False)
        num_freqs_per_band = reduce(freqs_per_band, "b f -> b", "sum")
        num_bands_per_freq = reduce(freqs_per_band, "b f -> f", "sum")
        self.register_buffer("num_freqs_per_band", num_freqs_per_band, persistent=False)
        self.register_buffer("num_bands_per_freq", num_bands_per_freq, persistent=False)

        dims = tuple(2 * f * self.audio_channels for f in num_freqs_per_band.tolist())
        self.band_split = BandSplit(dim=dim, dim_inputs=dims)
        self.mask_estimators = ModuleList([
            MaskEstimator(dim=dim, dim_inputs=dims, depth=mask_estimator_depth,
                          mlp_expansion_factor=mlp_expansion_factor)
            for _ in range(num_stems)
        ])

    def forward(self, raw_audio: torch.Tensor) -> torch.Tensor:
        """raw_audio: (batch, channels, samples). Returns (batch, channels, samples') for one stem."""
        device = raw_audio.device
        batch, channels, _ = raw_audio.shape
        if channels != self.audio_channels:
            raise ValueError("channel count does not match the model")

        packed, ps = pack([raw_audio], "* t")
        window = torch.hann_window(self.stft_win_length, device=device)
        stft_repr = torch.stft(packed, **self.stft_kwargs, window=window, return_complex=True)
        stft_repr = torch.view_as_real(stft_repr)
        stft_repr = unpack(stft_repr, ps, "* f t c")[0]
        stft_repr = rearrange(stft_repr, "b s f t c -> b (f s) t c")

        batch_arange = torch.arange(batch, device=device)[..., None]
        x = stft_repr[batch_arange, self.freq_indices]
        x = rearrange(x, "b f t c -> b t (f c)")
        x = self.band_split(x)

        for time_transformer, freq_transformer in self.layers:
            x = rearrange(x, "b t f d -> b f t d")
            x, ps = pack([x], "* t d")
            x = time_transformer(x)
            (x,) = unpack(x, ps, "* t d")
            x = rearrange(x, "b f t d -> b t f d")
            x, ps = pack([x], "* f d")
            x = freq_transformer(x)
            (x,) = unpack(x, ps, "* f d")

        masks = torch.stack([fn(x) for fn in self.mask_estimators], dim=1)
        masks = rearrange(masks, "b n t (f c) -> b n f t c", c=2)

        stft_repr = rearrange(stft_repr, "b f t c -> b 1 f t c")
        stft_repr = torch.view_as_complex(stft_repr.float().contiguous())
        masks = torch.view_as_complex(masks.float().contiguous()).type(stft_repr.dtype)

        num_stems = len(self.mask_estimators)
        scatter_indices = repeat(self.freq_indices, "f -> b n f t", b=batch, n=num_stems, t=stft_repr.shape[-1])
        expanded = repeat(stft_repr, "b 1 ... -> b n ...", n=num_stems)
        masks_summed = torch.zeros_like(expanded).scatter_add_(2, scatter_indices, masks)
        denom = repeat(self.num_bands_per_freq, "f -> (f r) 1", r=channels)
        masks_averaged = masks_summed / denom.clamp(min=1e-8)

        stft_repr = stft_repr * masks_averaged
        stft_repr = rearrange(stft_repr, "b n (f s) t -> (b n s) f t", s=self.audio_channels)
        if self.zero_dc:
            stft_repr[:, 0] = 0.0
        recon = torch.istft(stft_repr, **self.stft_kwargs, window=window, return_complex=False)
        recon = rearrange(recon, "(b n s) t -> b n s t", b=batch, s=self.audio_channels, n=num_stems)
        if num_stems == 1:
            recon = rearrange(recon, "b 1 s t -> b s t")
        return recon
