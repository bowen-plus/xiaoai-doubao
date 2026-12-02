#include "audio/output_format.hpp"
#include "config/config.hpp"

#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

using xiaoai_plus::config::Config;
using xiaoai_plus::config::load;

namespace {
Config ReadConfig(const std::string& ini) {
  char path[] = "/tmp/xiaoai-bridge-config-XXXXXX";
  const int fd = mkstemp(path);
  if (fd < 0) throw std::runtime_error("mkstemp failed");
  close(fd);
  struct Cleanup {
    const char* path;
    ~Cleanup() { std::remove(path); }
  } cleanup{path};
  std::ofstream(path) << ini;
  return load(path);
}

bool Rejects(const std::string& ini) {
  try { (void)ReadConfig(ini); }
  catch (const std::runtime_error&) { return true; }
  return false;
}
}  // namespace

int main() {
  const auto direct = ReadConfig("[realtime]\napi_key = example-test-key\n");
  assert(direct.realtime.protocol == "o2");
  assert(direct.realtime.ws_url() == "wss://openspeech.bytedance.com/api/v3/realtime/dialogue");
  assert(direct.realtime.request_headers().count("Authorization") == 0);
  assert(direct.realtime.request_headers().at("X-Api-Key") == "example-test-key");

  const std::string token(64, 'a');
  const std::string bridge = "[realtime]\nprovider = openai_bridge\n"
      "[realtime.openai_bridge]\nhost = speaker-mac.lan\ntoken = " + token +
      "\nca_file = /data/xiaoai-plus/assets/openai-bridge-ca.crt\n";
  const auto cfg = ReadConfig(bridge + "[realtime]\napi_key = ignored-test-key\n");
  assert(cfg.realtime.protocol == "v3");
  assert(cfg.realtime.ws_url() == "wss://speaker-mac.lan:8765/realtime");
  assert(cfg.realtime.request_headers().size() == 1);
  assert(cfg.realtime.request_headers().at("Authorization") == "Bearer " + token);
  assert(cfg.realtime.preset.ca_file != cfg.realtime.bridge.ca_file);
  assert(ReadConfig(bridge + "host = 192.168.1.20\nport = 9443\n").realtime.ws_url() ==
         "wss://192.168.1.20:9443/realtime");
  for (const char* invalid : {"token = x\n", "token = \n", "port = 0\n", "port = 65536\n",
                              "host = ws://example.org\n", "host = a/b\n", "host = a@b\n",
                              "ca_file = NONE\n", "[realtime]\nprotocol = o2\n",
                              "[realtime]\nprovider = typo\n"})
    assert(Rejects(bridge + invalid));

  using Format = xiaoai_plus::audio::OutputFormat;
  Format output;
  output.Reset(Format::Kind::kS16);
  const std::vector<uint8_t> pcm(128, 0x3e);
  output.Inspect(pcm);
  assert(output.kind() == Format::Kind::kS16 && output.ToS16(pcm) == pcm);
  output.Reset();
  assert(output.kind() == Format::Kind::kUnknown);
}
