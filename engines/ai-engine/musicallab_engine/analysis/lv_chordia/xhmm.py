"""Viterbi decoding of ChordNet probabilities into chord labels.

Adapted from lv-chordia (github.com/openmirlab/lv-chordia, commit 91f77c5),
lv_chordia/extractors/xhmm_ismir.py. MIT License, Copyright (c) 2023 Music X Lab; see LICENSE.

Changes: only the decoder used for inference is kept (`decode` and `get_chord_tag_obs`, logic
unchanged); the chord list is read from a path given by the caller; `decode_frames` returns the
label index per frame and the observation log-probabilities, so the caller can build segments
and a confidence per segment without the original `DataEntry` framework.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .complex_chord import NUM_TO_ABS_SCALE, Chord, shift_complex_chord_array


class XHMMDecoder:
    def __init__(self, template_file: Path, diff_trans_penalty: float = 30.0,
                 beat_trans_penalty: tuple[float, float, float] = (15.0, 45.0, 100.0),
                 use_bass: bool = True, use_7: bool = True, use_extended: bool = True) -> None:
        self.diff_trans_penalty = diff_trans_penalty
        self.beat_trans_penalty = beat_trans_penalty
        self.use_bass = use_bass
        self.use_7 = use_7
        self.use_extended = use_extended
        known: dict[tuple[int, ...], str] = {}
        for chord_name in Path(template_file).read_text("utf-8").splitlines():
            chord_name = chord_name.strip()
            if "/" in chord_name and not self.use_bass:
                continue
            if ":" in chord_name:
                tokens = chord_name.split(":")
                assert tokens[0] == "C"
                array = Chord(chord_name).to_numpy()
                if -2 in array:
                    continue
                for shift in range(12):
                    shift_name = f"{NUM_TO_ABS_SCALE[shift]}:{tokens[1]}"
                    shift_array = tuple(int(v) for v in shift_complex_chord_array(array, shift))
                    if shift_array in known:
                        continue
                    known[shift_array] = shift_name
        self.known_chord_array: list[tuple[tuple[int, ...], str]] = [((0, -1, -1, -1, -1, -1), "N")] + list(known.items())

    def get_chord_tag_obs(self, prob_list: list[np.ndarray]) -> tuple[list[str], np.ndarray]:
        suffix_probs = list(prob_list[2:6])
        prob_triad, prob_bass = prob_list[0], prob_list[1]
        result_names = []
        result_array = []
        for array, name in self.known_chord_array:
            if all(not (prob_list[i] is not None and array[i] >= prob_list[i].shape[-1]) for i in range(6)):
                assert array[0] >= 0
                result_names.append(name)
                result_array.append(list(array))
        arr = np.array(result_array, dtype=int)
        arr[:, 1] += 1  # bass adjust
        logprob = np.log(prob_triad[:, arr[:, 0]])
        bass_collect = arr[:, 1] >= 0
        if self.use_bass:
            logprob[:, bass_collect] += np.log(prob_bass[:, arr[bass_collect, 1]])
        for i in range(4):
            if (i == 0 and self.use_7) or (i > 0 and self.use_extended):
                collect = arr[:, i + 2] >= 0
                roots = (arr[:, 0] - 1) % 12
                if len(suffix_probs[i].shape) == 3:
                    logprob[:, collect] += np.log(suffix_probs[i][:, roots[collect], arr[collect, i + 2]])
                else:
                    logprob[:, collect] += np.log(suffix_probs[i][:, arr[collect, i + 2]])
        return result_names, logprob

    def decode(self, logprob: np.ndarray, beat_arr: np.ndarray) -> np.ndarray:
        """Original Viterbi (`XHMMDecoder.decode`): a change of chord costs `diff_trans_penalty`
        on frames where beat_arr == 1, and is impossible where beat_arr == 0."""
        n_frame, n_chord = logprob.shape
        dp = np.zeros_like(logprob)
        dp[0, 1:] -= np.inf
        dp_max_at = np.zeros((n_frame,), dtype=int)
        pre = np.zeros_like(logprob, dtype=int)
        dp[0, :] += logprob[0, :]
        dp_max_at[0] = np.argmax(dp[0, :])
        pre[0, :] = -1
        arange = np.arange(n_chord)
        for t in range(1, n_frame):
            same_trans = dp[t - 1, :]
            if beat_arr[t]:
                penalty = self.diff_trans_penalty if beat_arr[t] == 1 else self.beat_trans_penalty[beat_arr[t] - 2]
                diff_trans = dp[t - 1, dp_max_at[t - 1]] - penalty
                use_same = same_trans > diff_trans
                dp[t, :] = np.maximum(diff_trans, same_trans) + logprob[t, :]
                pre[t, :] = dp_max_at[t - 1]
                pre[t, use_same] = arange[use_same]
            else:
                dp[t, :] = same_trans + logprob[t, :]
                pre[t, :] = arange
            dp_max_at[t] = np.argmax(dp[t, :])
        ids = np.zeros(n_frame, dtype=int)
        ids[-1] = dp_max_at[-1]
        for t in range(n_frame - 2, -1, -1):
            ids[t] = pre[t + 1, ids[t + 1]]
        return ids

    def decode_frames(self, prob_list: list[np.ndarray]) -> tuple[list[str], np.ndarray, np.ndarray]:
        """(label names, label index per frame, observation log-probabilities) with the original
        settings used by `chord_recognition` (no beat constraint)."""
        names, logprob = self.get_chord_tag_obs(prob_list)
        ids = self.decode(logprob, np.ones((logprob.shape[0],), dtype=np.int8))
        return names, ids, logprob
