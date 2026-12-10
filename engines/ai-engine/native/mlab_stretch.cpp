// MusicalLab Studio: native Signalsmith Stretch for offline export (ADR-022).
//
// Built by infrastructure/scripts/build_stretch.py from signalsmith-stretch at commit 222093b
// (the commit of the npm package 1.3.2 the playback worklet uses) and signalsmith-linear 0.1.2,
// both MIT. /fp:precise: the result then matches the playback WASM to 86-97 dB without pitch
// shift (measured by tests/integration/stretch_parity.py).
//
// mlab_stretch_render reproduces the worklet's buffer mode (web/web-wrapper.js, process()):
// every 128-frame block it fills inputLatency + outputLatency frames of input ending at
// inputTime + inputLatency, seeks there at the current rate and renders 128 frames with no new
// input ("constantly seeking"). The time map is the playback one: output time t (s) plays input
// time start + t * rate, with the stretch latencies compensated.

#include "signalsmith-stretch.h"

#include <cmath>
#include <cstdint>
#include <vector>

namespace {
using Sample = float;
using Stretch = signalsmith::stretch::SignalsmithStretch<Sample>;
constexpr int BLOCK = 128;  // render quantum of the Web Audio graph
constexpr double TONALITY_HZ = 8000;  // worklet default (timeMap[0].tonalityHz)

struct Handle {
	Stretch stretch;
	int channels = 0;
	double sampleRate = 0;
	int bufferLength = 0;
	std::vector<std::vector<Sample>> in, out;
	std::vector<Sample *> inPtr, outPtr;
	explicit Handle(long seed) : stretch(seed) {}
};
}  // namespace

#define API extern "C" __declspec(dllexport)

API int mlab_stretch_version() { return 1; }

API void *mlab_stretch_new(int channels, double sampleRate) {
	if (channels < 1 || channels > 64 || !(sampleRate >= 8000 && sampleRate <= 192000)) return nullptr;
	auto *h = new Handle(0);
	h->channels = channels;
	h->sampleRate = sampleRate;
	h->stretch.presetDefault(channels, static_cast<Sample>(sampleRate));
	h->bufferLength = h->stretch.inputLatency() + h->stretch.outputLatency();
	h->in.assign(channels, std::vector<Sample>(h->bufferLength));
	h->out.assign(channels, std::vector<Sample>(BLOCK));
	for (int c = 0; c < channels; ++c) {
		h->inPtr.push_back(h->in[c].data());
		h->outPtr.push_back(h->out[c].data());
	}
	return h;
}

API void mlab_stretch_free(void *handle) { delete static_cast<Handle *>(handle); }

API int mlab_stretch_input_latency(void *handle) { return static_cast<Handle *>(handle)->stretch.inputLatency(); }
API int mlab_stretch_output_latency(void *handle) { return static_cast<Handle *>(handle)->stretch.outputLatency(); }

// First input frame (inclusive) that block `block` reads; `*end` gets the exclusive end.
static int64_t block_window(const Handle *h, double start, double rate, int64_t block, int64_t *end) {
	const double sr = h->sampleRate;
	double outputTime = static_cast<double>(block * BLOCK) / sr + h->stretch.outputLatency() / sr;
	double inputTime = start + outputTime * rate;
	inputTime += h->stretch.inputLatency() / sr;
	int64_t inputEnd = static_cast<int64_t>(std::floor(inputTime * sr + 0.5));  // JS Math.round
	*end = inputEnd;
	return inputEnd - h->bufferLength;
}

/** Input frames [*first, *last) that blocks [firstBlock, firstBlock + blocks) read. */
API void mlab_stretch_input_range(void *handle, double start, double rate, int64_t firstBlock, int blocks,
		int64_t *first, int64_t *last) {
	auto *h = static_cast<Handle *>(handle);
	int64_t end = 0;
	*first = block_window(h, start, rate, firstBlock, &end);
	block_window(h, start, rate, firstBlock + blocks - 1, &end);
	*last = end;
}

/**
 * Renders output blocks [firstBlock, firstBlock + blocks) into `output` (planar, channels x
 * blocks*128). `window` is planar (channels x windowFrames) holding song frames from
 * windowStart; frames outside [0, songFrames) read as silence. Returns 0, or -1 when the window
 * does not cover what the blocks read.
 */
API int mlab_stretch_render(void *handle, const Sample *window, int64_t windowStart, int64_t windowFrames,
		int64_t songFrames, double start, double rate, Sample semitones, int64_t firstBlock, int blocks,
		Sample *output) {
	auto *h = static_cast<Handle *>(handle);
	const int L = h->bufferLength;
	const int64_t outFrames = static_cast<int64_t>(blocks) * BLOCK;
	for (int b = 0; b < blocks; ++b) {
		int64_t end = 0;
		const int64_t first = block_window(h, start, rate, firstBlock + b, &end);
		const int64_t needFirst = first < 0 ? 0 : first;
		const int64_t needEnd = end > songFrames ? songFrames : end;
		if (needFirst < needEnd && (needFirst < windowStart || needEnd > windowStart + windowFrames)) return -1;
		for (int c = 0; c < h->channels; ++c) {
			const Sample *src = window + static_cast<int64_t>(c) * windowFrames;
			Sample *dst = h->in[c].data();
			for (int i = 0; i < L; ++i) {
				const int64_t f = first + i;
				dst[i] = (f >= 0 && f < songFrames) ? src[f - windowStart] : 0;
			}
		}
		h->stretch.setTransposeSemitones(semitones, static_cast<Sample>(TONALITY_HZ / h->sampleRate));
		h->stretch.setFormantSemitones(0, false);
		h->stretch.setFormantBase(0);
		h->stretch.seek(h->inPtr, L, rate);
		h->stretch.process(h->inPtr, 0, h->outPtr, BLOCK);
		for (int c = 0; c < h->channels; ++c) {
			Sample *dst = output + static_cast<int64_t>(c) * outFrames + static_cast<int64_t>(b) * BLOCK;
			for (int i = 0; i < BLOCK; ++i) dst[i] = h->out[c][i];
		}
	}
	return 0;
}
