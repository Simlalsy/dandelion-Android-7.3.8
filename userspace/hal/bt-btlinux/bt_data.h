#pragma once

#include <cstddef>
#include <cstdint>
#include <sys/types.h>

namespace dandelion {
constexpr size_t kMaxIncoming = 1029;
int openController(const char* config, int timeoutMs);
ssize_t sendData(int fd, uint8_t type, const uint8_t* payload, size_t length);
ssize_t receiveData(int fd, uint8_t (&packet)[kMaxIncoming]);
}
