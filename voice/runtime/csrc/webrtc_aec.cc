// Minimal C ABI over Ubuntu's libwebrtc-audio-processing 0.3.1 (16 kHz mono, 10 ms frames).
#include <cstring>
#include <webrtc/modules/audio_processing/include/audio_processing.h>
#include <webrtc/modules/interface/module_common_types.h>

using webrtc::AudioFrame;
using webrtc::AudioProcessing;

struct Aec {
  AudioProcessing* apm;
};

static void fill(AudioFrame& f, const int16_t* pcm) {
  f.sample_rate_hz_ = 16000;
  f.num_channels_ = 1;
  f.samples_per_channel_ = 160;
  std::memcpy(f.data_, pcm, 160 * sizeof(int16_t));
}

extern "C" {
// `gentle`: low suppression and no extended filter, so that a voice talking over the echo is left in (spotter use).
void* wa_new(int gentle) {
  webrtc::Config cfg;
  cfg.Set<webrtc::ExtendedFilter>(new webrtc::ExtendedFilter(!gentle));
  cfg.Set<webrtc::DelayAgnostic>(new webrtc::DelayAgnostic(!gentle));
  AudioProcessing* apm = AudioProcessing::Create(cfg);
  if (!apm) return nullptr;
  apm->echo_cancellation()->enable_drift_compensation(false);
  apm->echo_cancellation()->set_suppression_level(gentle ? webrtc::EchoCancellation::kLowSuppression : webrtc::EchoCancellation::kHighSuppression);
  apm->echo_cancellation()->Enable(true);
  apm->high_pass_filter()->Enable(true);
  return new Aec{apm};
}

int wa_process(void* h, const int16_t* mic, const int16_t* ref, int16_t* out, int delay_ms) {
  Aec* a = static_cast<Aec*>(h);
  AudioFrame far, near;
  fill(far, ref);
  fill(near, mic);
  int rc = a->apm->ProcessReverseStream(&far);
  a->apm->set_stream_delay_ms(delay_ms);
  int rc2 = a->apm->ProcessStream(&near);
  std::memcpy(out, near.data_, 160 * sizeof(int16_t));
  return rc ? rc : rc2;
}

void wa_free(void* h) {
  Aec* a = static_cast<Aec*>(h);
  delete a->apm;
  delete a;
}
}
