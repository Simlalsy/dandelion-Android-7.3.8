#include "bt_data.h"

#include <algorithm>
#include <cerrno>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

namespace dandelion {
namespace {
int tracef(const char* fmt, ...) {
    char buf[240];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0) {
        size_t len = size_t(n) < sizeof(buf) ? size_t(n) : sizeof(buf) - 1;
        ssize_t w = write(2, buf, len);
        (void)w;
    }
    return 0;
}
#define BTD_LOG(...) tracef(__VA_ARGS__)
constexpr uint16_t kReadConfig = 0x0037, kSetPowered = 0x0005, kSetAddress = 0x0039, kReadInfo = 0x0004;
constexpr uint16_t kManufacturer = 70;
constexpr uint32_t kAddressMissing = 2, kSettingPowered = 1;
constexpr uint8_t kRom[] = {1, 0x63, 0x76, 0x46, 0, 0};
struct HciAddress {
    sa_family_t family;
    uint16_t index;
    uint16_t channel;
};
static_assert(sizeof(HciAddress) == 6);
struct Fd {
    int fd;
    explicit Fd(int n) : fd(n) {}
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    ~Fd() { if (fd >= 0) close(fd); }
};
uint16_t le16(const uint8_t* p) { return p[0] | (p[1] << 8); }
uint32_t le32(const uint8_t* p) { return le16(p) | (uint32_t(le16(p + 2)) << 16); }
int64_t nowMs() {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return int64_t(t.tv_sec) * 1000 + t.tv_nsec / 1000000;
}
void sleepFor(int ms, int64_t end) {
    int64_t left = end - nowMs();
    if (left <= 0) return;
    poll(nullptr, 0, int(std::min<int64_t>(left, ms)));
}
int nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
int readAddress(const char* file, uint8_t (&addr)[6]) {
    Fd f(open(file, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    if (f.fd < 0) return -errno;
    struct stat st{};
    if (fstat(f.fd, &st)) return -errno;
    if (!S_ISREG(st.st_mode) || st.st_uid != 0 || (st.st_mode & 022)) return -EPERM;
    char buf[19];
    const ssize_t n = read(f.fd, buf, sizeof(buf));
    if (n != st.st_size || (n != 17 && !(n == 18 && buf[17] == '\n'))) return -EINVAL;
    for (int i = 0; i < 6; ++i) {
        int hi = nibble(buf[i*3]), lo = nibble(buf[i*3+1]);
        if (hi < 0 || lo < 0 || (i && buf[i*3-1] != ':')) return -EINVAL;
        addr[5-i] = uint8_t((hi << 4) | lo);
    }
    constexpr uint8_t empty[6]{};
    if ((addr[5] & 1) || !memcmp(addr, empty, 6) || !memcmp(addr, kRom, 6)) return -EADDRNOTAVAIL;
    return 0;
}
int openChannel(uint16_t index, uint16_t channel) {
    int fd = socket(AF_BLUETOOTH, SOCK_RAW | SOCK_CLOEXEC | SOCK_NONBLOCK, 1);
    if (fd < 0) return -errno;
    HciAddress addr{AF_BLUETOOTH, index, channel};
    if (bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        int rc = -errno;
        close(fd);
        return rc;
    }
    return fd;
}
ssize_t readPacket(int fd, uint8_t* data, size_t cap) {
    ssize_t n = recv(fd, data, cap, MSG_TRUNC | MSG_DONTWAIT);
    if (n < 0) return -errno;
    if (n == 0) return -EPIPE;
    return size_t(n) > cap ? -EMSGSIZE : n;
}
int receiveUntil(int fd, uint8_t* data, size_t cap, int64_t deadline) {
    for (;;) {
        int64_t left = deadline - nowMs();
        if (left <= 0) return -ETIMEDOUT;
        pollfd p{fd, POLLIN, 0};
        int rc = poll(&p, 1, int(left));
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 0) return -errno;
        if (rc == 0) return -ETIMEDOUT;
        int n = int(readPacket(fd, data, cap));
        if (n == -EAGAIN && (p.revents & (POLLERR | POLLHUP))) {
            BTD_LOG("receiveUntil fd=%d revents=0x%x EAGAIN -> -EIO\n", fd, int(p.revents));
            return -EIO;
        }
        if (n != -EINTR && n != -EAGAIN) return n;
    }
}
int writePacket(int fd, const uint8_t* bytes, size_t n) {
    ssize_t sent = send(fd, bytes, n, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (sent < 0) return -errno;
    return size_t(sent) == n ? 0 : -EIO;
}

int management(int fd, uint16_t op, const uint8_t* payload, size_t plen, uint8_t* out, size_t size, int64_t end) {
    uint8_t command[32] = {uint8_t(op), uint8_t(op >> 8), 0, 0, uint8_t(plen), 0};
    if (plen > sizeof(command) - 6 || (plen && !payload)) return -EINVAL;
    if (plen) memcpy(command + 6, payload, plen);
    while (nowMs() < end) {
        int rc = writePacket(fd, command, 6 + plen);
        if (rc) return rc;
        for (;;) {
            uint8_t reply[1028];
            int n = receiveUntil(fd, reply, sizeof(reply), end);
            if (n < 0) return n;
            if (n < 6 || size_t(n) != size_t(le16(reply + 4)) + 6) {
                BTD_LOG("management op=0x%x bad frame n=%d len=%u\n", op, n, le16(reply + 4));
                return -EPROTO;
            }
            uint16_t event = le16(reply);
            if (event != 1 && event != 2) continue;
            if (le16(reply + 2) != 0 || n < 9) continue;
            if (le16(reply + 6) != op) continue;
            uint8_t status = reply[8];
            if (event == 2 && status == 0) continue;
            if (status == 0x11 || status == 0x0a) return -EAGAIN;
            if (status) {
                int neg = status == 0x14 ? -EACCES : (status == 0x0b ? -EBUSY : -1000 - int(status));
                BTD_LOG("management op=0x%x ev=%u status=0x%x n=%d -> rc=%d\n", op, event, status, n, neg);
                return neg;
            }
            if (event != 1 || size_t(n) != 9 + size) {
                BTD_LOG("management op=0x%x size mismatch ev=%u n=%d want=%zu\n", op, event, n, 9 + size);
                return -EPROTO;
            }
            if (size) memcpy(out, reply + 9, size);
            return 0;
        }
    }
    BTD_LOG("management op=0x%x deadline -ETIMEDOUT\n", op);
    return -ETIMEDOUT;
}

int readConfigRetry(int fd, uint8_t conf[10], int64_t end, int retrySleepMs) {
    for (;;) {
        int rc = management(fd, kReadConfig, nullptr, 0, conf, 10, end);
        if (rc != -EAGAIN) return rc;
        sleepFor(retrySleepMs, end);
        if (nowMs() >= end) return -ETIMEDOUT;
    }
}

int readInfoRetry(int fd, uint8_t info[280], int64_t end, int retrySleepMs) {
    for (;;) {
        int rc = management(fd, kReadInfo, nullptr, 0, info, 280, end);
        if (rc != -EAGAIN) return rc;
        sleepFor(retrySleepMs, end);
        if (nowMs() >= end) return -ETIMEDOUT;
    }
}

int ensureUnpowered(int fd, uint8_t info[280], int64_t end, int powerSleepMs, int retrySleepMs) {
    for (;;) {
        int rc = readInfoRetry(fd, info, end, retrySleepMs);
        if (rc) return rc;
        if (!(le32(info + 13) & kSettingPowered)) return 0;
        uint8_t zero = 0, ack[4];
        rc = management(fd, kSetPowered, &zero, 1, ack, sizeof(ack), end);
        if (rc == -EACCES) return rc;
        if (nowMs() >= end) return -ETIMEDOUT;
        sleepFor(powerSleepMs, end);
        if (nowMs() >= end) return -ETIMEDOUT;
    }
}

int checkAddress(int fd, const uint8_t* addr, int64_t end) {
    constexpr uint8_t cmd[] = {1, 9, 0x10, 0};
    int rc = writePacket(fd, cmd, sizeof(cmd));
    if (rc) return rc;
    uint8_t reply[13];
    int n = receiveUntil(fd, reply, sizeof(reply), end);
    if (n < 0) return n;
    if (n != 13 || reply[0] != 4 || reply[1] != 0x0e || reply[2] != 10 ||
        !reply[3] || le16(reply+4) != 0x1009 || reply[6]) return -EPROTO;
    return memcmp(reply+7, addr, 6) ? -EADDRNOTAVAIL : 0;
}
}

int openController(const char* config, int timeoutMs) {
    if (timeoutMs <= 0) return -EINVAL;
    uint8_t addr[6];
    int rc = readAddress(config, addr);
    if (rc) return rc;
    int64_t end = nowMs() + timeoutMs;
    const int retrySleepMs = int(std::min<int64_t>(40, std::max<int64_t>(2, timeoutMs / 50)));
    const int powerSleepMs = int(std::min<int64_t>(100, std::max<int64_t>(8, timeoutMs / 40)));
    const int stepSleepMs = int(std::min<int64_t>(150, std::max<int64_t>(10, timeoutMs / 20)));
    const int writeRetrySleepMs = int(std::min<int64_t>(50, std::max<int64_t>(5, timeoutMs / 80)));
    const int busyBindSleepMs = int(std::min<int64_t>(80, std::max<int64_t>(8, timeoutMs / 50)));
    const int64_t preCycleSleepMs = std::min<int64_t>(300, std::max<int64_t>(20, timeoutMs / 10));
    const int64_t unpoweredFallbackMs = std::min<int64_t>(3000, timeoutMs / 3);

    Fd mgmt(openChannel(0xffff, 3));
    if (mgmt.fd < 0) return mgmt.fd;
    uint8_t conf[10];
    rc = readConfigRetry(mgmt.fd, conf, end, retrySleepMs);
    if (rc) { BTD_LOG("open step=readConfig rc=%d\n", rc); return rc; }
    BTD_LOG("open conf supported=0x%x missing=0x%x\n", le32(conf + 2), le32(conf + 6));
    if (le16(conf) != kManufacturer || !(le32(conf+2) & kAddressMissing)) return -ENODEV;
    const uint32_t missing = le32(conf+6);
    if (missing & ~kAddressMissing) return -EOPNOTSUPP;

    uint8_t info[280];
    rc = ensureUnpowered(mgmt.fd, info, end, powerSleepMs, retrySleepMs);
    if (rc) { BTD_LOG("open step=ensureUnpowered rc=%d\n", rc); return rc; }
    if (le16(info + 7) != kManufacturer) return -EADDRNOTAVAIL;

    const bool needSet = (missing & kAddressMissing) || memcmp(info, addr, 6) != 0;
    BTD_LOG("open needSet=%d info_bdaddr=%02x:%02x:%02x:%02x:%02x:%02x\n", int(needSet),
            info[5], info[4], info[3], info[2], info[1], info[0]);
    if (needSet) {
        bool setDone = false;
        for (int attempt = 0; attempt < 10 && nowMs() < end && !setDone; ++attempt) {
            uint8_t ack[4];
            rc = management(mgmt.fd, kSetAddress, addr, 6, ack, sizeof(ack), end);
            if (rc == 0) {
                if (le32(ack)) return -EADDRNOTAVAIL;
                setDone = true;
                break;
            }
            if (rc != -EAGAIN && rc != -EBUSY) { BTD_LOG("open setAddr attempt=%d rc=%d\n", attempt, rc); return rc; }
            rc = ensureUnpowered(mgmt.fd, info, end, powerSleepMs, retrySleepMs);
            if (rc) return rc;
            sleepFor(writeRetrySleepMs, end);
        }
        if (!setDone) return nowMs() >= end ? -ETIMEDOUT : -EBUSY;

        if (!(missing & kAddressMissing)) {
            rc = readInfoRetry(mgmt.fd, info, std::min<int64_t>(end, nowMs() + 2000), retrySleepMs);
            if (rc) { BTD_LOG("open fast phase3 readInfo rc=%d\n", rc); return rc; }
            BTD_LOG("open fast phase3 done powered=%u\n", (unsigned)((le32(info + 13) & kSettingPowered) != 0));
        } else {
            int64_t phaseStart = nowMs();
            int64_t phaseEnd = std::min<int64_t>(end, phaseStart + 15000);
            sleepFor(int(preCycleSleepMs), end);
            bool seenPowered = false;
            for (;;) {
                if (nowMs() >= phaseEnd) { BTD_LOG("open phase3 timeout seenPowered=%d\n", int(seenPowered)); return -ETIMEDOUT; }
                rc = readInfoRetry(mgmt.fd, info, phaseEnd, retrySleepMs);
                if (rc) return rc;
                if (le32(info + 13) & kSettingPowered) {
                    seenPowered = true;
                    sleepFor(stepSleepMs, phaseEnd);
                    continue;
                }
                if (seenPowered) {
                    sleepFor(stepSleepMs, end);
                    rc = readInfoRetry(mgmt.fd, info, end, retrySleepMs);
                    if (rc) return rc;
                    if (!(le32(info + 13) & kSettingPowered)) break;
                    continue;
                }
                if (nowMs() - phaseStart >= preCycleSleepMs + unpoweredFallbackMs) break;
                sleepFor(stepSleepMs, phaseEnd);
            }
        }
    }

    if (nowMs() >= end) { BTD_LOG("open budget exhausted before user channel\n"); return -ETIMEDOUT; }
    int lastErr = -ETIMEDOUT;
    while (nowMs() < end) {
        Fd user(openChannel(0, 1));
        if (user.fd < 0) {
            lastErr = user.fd;
            if (lastErr == -EBUSY && nowMs() < end) {
                sleepFor(busyBindSleepMs, end);
                continue;
            }
            BTD_LOG("open user channel bind failed rc=%d\n", lastErr);
            return lastErr;
        }
        if (nowMs() >= end) return -ETIMEDOUT;
        rc = checkAddress(user.fd, addr, end);
        if (rc) { BTD_LOG("open checkAddress failed rc=%d\n", rc); return rc; }
        BTD_LOG("open SUCCESS user channel verified\n");
        int fd = user.fd;
        user.fd = -1;
        return fd;
    }
    BTD_LOG("open user channel retry loop ended lastErr=%d\n", lastErr);
    return lastErr;
}

ssize_t sendData(int fd, uint8_t type, const uint8_t* payload, size_t length) {
    // hci_sock_sendmsg counts the packet-type byte against the kernel's 1028-byte MTU.
    uint8_t packet[1028];
    if (!payload || length >= sizeof(packet)) return -EMSGSIZE;
    if (type == 1) {
        if (length < 3 || payload[2] != length - 3) return -EINVAL;
    } else if (type == 2) {
        if (length < 4 || le16(payload+2) != length - 4) return -EINVAL;
    } else return -EOPNOTSUPP;
    packet[0] = type;
    memcpy(packet+1, payload, length);
    int rc = writePacket(fd, packet, length+1);
    return rc ? rc : ssize_t(length+1);
}

ssize_t receiveData(int fd, uint8_t (&packet)[kMaxIncoming]) {
    ssize_t n = readPacket(fd, packet, sizeof(packet));
    if (n < 0) return n;
    if (packet[0] == 4) {
        if (n < 3 || n != 3 + packet[2]) return -EPROTO;
    } else if (packet[0] == 2) {
        if (n < 5 || n != 5 + le16(packet+3)) return -EPROTO;
    } else return -EOPNOTSUPP;
    return n;
}
}
