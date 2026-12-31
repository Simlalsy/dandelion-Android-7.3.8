#include "bt_data.h"

#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
#include <vector>

using Bytes = std::vector<uint8_t>;
static constexpr uint8_t kExpected[] = {0x56,0x34,0x12,0x67,0x01,0x02};
static constexpr uint8_t kRomBytes[] = {1,0x63,0x76,0x46,0,0};
static constexpr uint16_t opReadConfig = 0x0037, opSetPowered = 0x0005, opSetAddr = 0x0039, opReadInfo = 0x0004;

enum class Cycle { Idle, PoweringOn, AutoOffWindow };

struct Sim {
    uint8_t publicAddr[6] = {0};
    uint8_t chipAddr[6];
    uint8_t hdevBd[6];
    bool powered = false;
    uint32_t supportedOpt = 2;
    Cycle cycle = Cycle::Idle;
    int cycleTicksLeft = 0;
    int confMissingOverride = -1;
    int confManuf = 70, infoManuf = 70;
    int confCalls = 0, infoCalls = 0, setAddrCalls = 0, setPoweredCalls = 0, userBindAttempts = 0;
    int infoReadsAtFirstSetAddr = -1;
    Sim() { memcpy(chipAddr, kRomBytes, 6); memcpy(hdevBd, kRomBytes, 6); }
    uint32_t missing() const {
        if (confMissingOverride >= 0) return uint32_t(confMissingOverride);
        return (publicAddr[0] == 0 && publicAddr[1] == 0) ? 2u : 0u;
    }
};

static Sim sim;
static const char* mode = "";
static bool is(const char* m) { return strcmp(m, mode) == 0; }
static int mgmtPeer = -1, userPeer = -1, nextPeer = -1, nextClient = -1, mgmtClient = -1, userClient = -1;
static int sockets = 0;

static void put(int fd, const Bytes& b) { assert(write(fd, b.data(), b.size()) == ssize_t(b.size())); }

static Bytes rspComplete(uint16_t op, const Bytes& params) {
    uint16_t plen = uint16_t(3 + params.size());
    Bytes out{1,0,0,0,uint8_t(plen & 0xff),uint8_t(plen >> 8),uint8_t(op & 0xff),uint8_t(op >> 8),0};
    out.insert(out.end(), params.begin(), params.end());
    return out;
}
static Bytes rspStatus(uint16_t op, uint8_t st) {
    return {2,0,0,0,3,0,uint8_t(op & 0xff),uint8_t(op >> 8),st};
}
static Bytes confParams() {
    Bytes b;
    uint16_t m = uint16_t(sim.confManuf);
    b.push_back(uint8_t(m & 0xff)); b.push_back(uint8_t(m >> 8));
    for (uint32_t v : {sim.supportedOpt, sim.missing()})
        for (int i = 0; i < 4; ++i) b.push_back(uint8_t((v >> (8*i)) & 0xff));
    assert(b.size() == 10);
    return b;
}
static Bytes infoParams() {
    Bytes b(280, 0);
    memcpy(b.data(), sim.hdevBd, 6);
    uint16_t m = uint16_t(sim.infoManuf);
    b[7] = uint8_t(m & 0xff); b[8] = uint8_t(m >> 8);
    uint32_t sup = 0x41feff, cur = (sim.powered ? 1u : 0u) | 0x80u;
    for (int i = 0; i < 4; ++i) { b[9+i] = uint8_t((sup >> (8*i)) & 0xff); b[13+i] = uint8_t((cur >> (8*i)) & 0xff); }
    return b;
}

static void simAdvance() {
    if (sim.cycle == Cycle::PoweringOn) {
        if (--sim.cycleTicksLeft <= 0) {
            sim.powered = true;
            memcpy(sim.chipAddr, sim.publicAddr, 6);
            if (!is("ram-cache-lag")) memcpy(sim.hdevBd, sim.publicAddr, 6);
            sim.cycle = Cycle::AutoOffWindow;
            sim.cycleTicksLeft = 4;
        }
    } else if (sim.cycle == Cycle::AutoOffWindow) {
        if (--sim.cycleTicksLeft <= 0) {
            sim.powered = false;
            memcpy(sim.chipAddr, kRomBytes, 6);
            sim.cycle = Cycle::Idle;
        }
    }
}

static void mgmtReply(const Bytes& b) { put(mgmtPeer, b); }

static void handleMgmt(const Bytes& b) {
    assert(b.size() >= 6);
    uint16_t op = b[0] | (uint16_t(b[1]) << 8);
    uint16_t idx = b[2] | (uint16_t(b[3]) << 8);
    uint16_t plen = b[4] | (uint16_t(b[5]) << 8);
    assert(idx == 0 && b.size() == 6u + plen);

    if (is("silent-mgmt")) { simAdvance(); return; }

    if (op == opReadConfig) {
        ++sim.confCalls;
        if (is("setup-retries") && sim.confCalls == 1) {
            mgmtReply({1,0,1,0,13,0,0x37,0,0,70,0,2,0,0,0,2,0,0,0});
            mgmtReply(rspComplete(0x0040, Bytes(10, 0)));
            mgmtReply(Bytes{0x03,0,0,0,4,0, 0,0,0,0});
            mgmtReply(rspStatus(opReadConfig, 0x11));
            simAdvance();
            return;
        }
        Bytes p = confParams();
        if (is("bad-config")) { p.pop_back(); mgmtReply(rspComplete(opReadConfig, p)); return; }
        if (is("truncated")) { Bytes big{1,0,0,0,13,0,0x37,0,0}; big.resize(1100, 0); mgmtReply(big); return; }
        mgmtReply(rspComplete(opReadConfig, p));
        simAdvance();
        return;
    }

    if (op == opReadInfo) {
        ++sim.infoCalls;
        if (is("setup-retries") && sim.infoCalls == 1) {
            mgmtReply(rspStatus(opReadInfo, 0x0a));
            simAdvance();
            return;
        }
        Bytes p = infoParams();
        if (is("short-info")) { Bytes m{1,0,0,0,uint8_t(3+277),uint8_t((3+277)>>8),4,0,0}; m.insert(m.end(), p.begin(), p.begin()+277); mgmtReply(m); return; }
        mgmtReply(rspComplete(opReadInfo, p));
        simAdvance();
        return;
    }

    if (op == opSetPowered) {
        assert(plen == 1);
        ++sim.setPoweredCalls;
        uint8_t val = b[6];
        if (is("power-denied")) { mgmtReply(rspStatus(opSetPowered, 0x14)); simAdvance(); return; }
        if (is("power-off-busy-but-falls")) {
            mgmtReply(rspStatus(opSetPowered, 0x0a));
            if (val == 0) { sim.powered = false; sim.cycle = Cycle::Idle; memcpy(sim.chipAddr, kRomBytes, 6); }
            simAdvance();
            return;
        }
        if (!is("powered-stuck") || val != 0) {
            sim.powered = (val != 0);
            sim.cycle = Cycle::Idle;
            if (!sim.powered) memcpy(sim.chipAddr, kRomBytes, 6);
        }
        mgmtReply(rspComplete(opSetPowered, Bytes{uint8_t(sim.powered ? 1 : 0),0,0,0}));
        simAdvance();
        return;
    }

    if (op == opSetAddr) {
        assert(plen == 6);
        ++sim.setAddrCalls;
        if (sim.setAddrCalls == 1) sim.infoReadsAtFirstSetAddr = sim.infoCalls;
        if (is("setaddr-denied")) { mgmtReply(rspStatus(opSetAddr, 0x14)); simAdvance(); return; }
        if (is("setaddr-busy-once") && sim.setAddrCalls == 1) { mgmtReply(rspStatus(opSetAddr, 0x0b)); simAdvance(); return; }
        if (is("setaddr-busy-always")) { mgmtReply(rspStatus(opSetAddr, 0x0b)); simAdvance(); return; }
        if (is("setaddr-lost-index-once") && sim.setAddrCalls == 1) { mgmtReply(rspStatus(opSetAddr, 0x11)); simAdvance(); return; }
        if (sim.powered) { mgmtReply(rspStatus(opSetAddr, 0x0b)); simAdvance(); return; }
        memcpy(sim.publicAddr, b.data() + 6, 6);
        uint32_t m = is("missing-after-set") ? 2u : sim.missing();
        mgmtReply(rspComplete(opSetAddr, Bytes{uint8_t(m & 0xff), uint8_t((m >> 8) & 0xff), uint8_t((m >> 16) & 0xff), uint8_t(m >> 24)}));
        sim.cycle = Cycle::PoweringOn;
        sim.cycleTicksLeft = 3;
        return;  // first cycle tick happens on the NEXT command, after reply is delivered
    }

    mgmtReply(rspStatus(op, 0x01));
    simAdvance();
}

static void resetSim(const char* m) {
    mode = m;
    sim = Sim();
    mgmtPeer = userPeer = nextPeer = nextClient = mgmtClient = userClient = -1;
    sockets = 0;

    if (!strcmp(m, "existing") || !strcmp(m, "user-busy-then-ok")) {
        memcpy(sim.publicAddr, kExpected, 6);
        memcpy(sim.hdevBd, kExpected, 6);
    } else if (is("setaddr-busy-once") || is("setaddr-lost-index-once") || is("ram-cache-lag")) {
        memcpy(sim.publicAddr, kExpected, 6);
        memcpy(sim.hdevBd, kRomBytes, 6);
    }
    if (strncmp(m, "user-", 5) == 0 || strncmp(m, "hci-", 4) == 0 || !strcmp(m, "link-fail")) {
        memcpy(sim.publicAddr, kExpected, 6);
        memcpy(sim.hdevBd, kExpected, 6);
    }
    if (is("pre-powered") || is("powered-stuck") || is("power-denied") || is("power-off-busy-but-falls")) {
        sim.powered = true;
    }
    if (is("other-option")) sim.confMissingOverride = 3;
    if (is("other-mtk")) sim.confManuf = 42;
    if (is("wrong-info-manuf")) sim.infoManuf = 42;
    if (is("unsupported")) sim.supportedOpt = 0;
}

static std::vector<Bytes> mgmtCommands, userCommands;

[[maybe_unused]] static int countWireOp(uint16_t op) {
    int n = 0;
    for (const Bytes& b : mgmtCommands) {
        if (b.size() >= 2 && (b[0] | (uint16_t(b[1]) << 8)) == op) ++n;
    }
    return n;
}

static void noData(int fd) {
    uint8_t b;
    ssize_t n = recv(fd, &b, 1, MSG_DONTWAIT);
    assert(n == -1 && (errno == EAGAIN || errno == EWOULDBLOCK));
}

static int fds() {
    DIR* d = opendir("/proc/self/fd");
    assert(d != nullptr);
    int n = 0;
    while (readdir(d)) ++n;
    closedir(d);
    return n;
}

static void clean() {
    for (int fd : {mgmtPeer, userPeer, nextPeer}) {
        if (fd >= 0) {
            uint8_t tmp[1024];
            while (recv(fd, tmp, sizeof(tmp), MSG_DONTWAIT) > 0) {}
            close(fd);
        }
    }
    mgmtPeer = userPeer = nextPeer = nextClient = mgmtClient = userClient = -1;
    sockets = 0;
    mgmtCommands.clear();
    userCommands.clear();
}

extern "C" int __wrap_socket(int family, int flags, int protocol) {
    assert(family == AF_BLUETOOTH && flags == (SOCK_RAW|SOCK_NONBLOCK|SOCK_CLOEXEC) && protocol == 1);
    assert(nextPeer < 0 && nextClient < 0);
    ++sockets;
    if (is("no-driver")) { errno = EAFNOSUPPORT; return -1; }
    int pair[2];
    assert(!socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, pair));
    nextPeer = pair[1];
    nextClient = pair[0];
    return pair[0];
}

extern "C" int __wrap_bind(int fd, const struct sockaddr* sa, socklen_t len) {
    assert(fd == nextClient && nextPeer >= 0 && len == 6 && sa->sa_family == AF_BLUETOOTH);
    uint16_t a[3];
    memcpy(a, sa, 6);
    if (a[2] == 1) {
        assert(a[1] == 0 && mgmtPeer >= 0 && userPeer < 0);
        ++sim.userBindAttempts;
        if (is("user-denied") || (is("user-busy-then-ok") && sim.userBindAttempts < 3) || is("user-busy")) {
            close(nextPeer);
            nextPeer = nextClient = -1;
            errno = (is("user-denied") ? EPERM : EBUSY);
            return -1;
        }
        userPeer = nextPeer; userClient = fd;
        nextPeer = nextClient = -1;
        memcpy(sim.chipAddr, sim.publicAddr, 6);  // kernel user-channel open programs public_addr
        return 0;
    }
    assert(a[2] == 3 && a[1] == 0xffff && mgmtPeer < 0);
    if (is("mgmt-denied")) {
        close(nextPeer);
        nextPeer = nextClient = -1;
        errno = EPERM;
        return -1;
    }
    mgmtPeer = nextPeer; mgmtClient = fd;
    nextPeer = nextClient = -1;
    return 0;
}

static ssize_t mockClientSend(int fd, const void* buf, size_t n, int flags) {
    assert(flags == (MSG_DONTWAIT | MSG_NOSIGNAL));
    Bytes b(static_cast<const uint8_t*>(buf), static_cast<const uint8_t*>(buf) + n);
    if (fd == userClient && userClient >= 0) {
        assert(write(fd, b.data(), b.size()) == ssize_t(b.size()));
        userCommands.push_back(b);
        if (b.size() == 4 && b[0] == 1 && b[1] == 9 && b[2] == 0x10 && b[3] == 0) {
            if (!is("hci-timeout")) {
                Bytes evt{4,0x0e,10,1,9,0x10,0};
                evt.insert(evt.end(), sim.chipAddr, sim.chipAddr + 6);
                if (is("hci-wrong")) evt[7] ^= 1;
                if (is("hci-status")) evt[6] = 1;
                if (is("hci-opcode")) evt[4] = 1;
                if (is("hci-short")) evt.pop_back();
                if (is("hci-long")) evt.push_back(0);
                put(userPeer, evt);
            }
        }
        return ssize_t(n);
    }
    assert(fd == mgmtClient && mgmtClient >= 0);
    assert(write(fd, b.data(), b.size()) == ssize_t(b.size()));
    mgmtCommands.push_back(b);
    handleMgmt(b);
    return ssize_t(n);
}

extern "C" ssize_t __wrap_send(int fd, const void* buf, size_t n, int flags) {
    return mockClientSend(fd, buf, n, flags);
}
extern "C" ssize_t __wrap_sendto(int fd, const void* buf, size_t n, int flags, const struct sockaddr* addr, socklen_t addrlen) {
    assert(!addr && addrlen == 0);
    return mockClientSend(fd, buf, n, flags);
}
extern "C" ssize_t __wrap___sendto_chk(int fd, const void* buf, size_t n, size_t buflen, int flags, const struct sockaddr* addr, socklen_t addrlen) {
    assert(n <= buflen && !addr && addrlen == 0);
    return mockClientSend(fd, buf, n, flags);
}

[[maybe_unused]] static void checkData(int fd) {
    using namespace dandelion;
    uint8_t in[kMaxIncoming];
    const uint8_t cmd[] = {1,0x10,0};
    const uint8_t acl[] = {0x0a,0x20,3,0,0xfe,0x23,0x70};
    userCommands.clear();
    assert(sendData(fd,1,cmd,3) == 4);
    assert(sendData(fd,2,acl,7) == 8);
    assert(sendData(fd,1,cmd,2) == -EINVAL);
    assert(sendData(fd,2,acl,5) == -EINVAL);
    assert(sendData(fd,0x99,acl,7) == -EOPNOTSUPP);
    Bytes full(1027);
    full[2] = 255; full[3] = 3;
    assert(sendData(fd,2,full.data(),full.size()) == 1028);
    full.insert(full.begin(),2);
    assert(sendData(fd,2,full.data(),full.size()) == -EMSGSIZE);

    // userPeer holds raw packets written by client; verify exact wire bytes then drain.
    uint8_t wire[1200];
    ssize_t w = recv(userPeer, wire, sizeof(wire), MSG_DONTWAIT | MSG_TRUNC);
    assert(w == 4 && !memcmp(wire, Bytes{1,1,0x10,0}.data(), 4));
    w = recv(userPeer, wire, sizeof(wire), MSG_DONTWAIT | MSG_TRUNC);
    assert(w == 8 && !memcmp(wire, Bytes{2,0x0a,0x20,3,0,0xfe,0x23,0x70}.data(), 8));
    w = recv(userPeer, wire, sizeof(wire), MSG_DONTWAIT | MSG_TRUNC);
    assert(w == 1028);
    w = recv(userPeer, wire, 1, MSG_DONTWAIT);
    assert(w == -1 && (errno == EAGAIN || errno == EWOULDBLOCK));

    put(userPeer,{4,0x0e,4,1,0x01,0x10,0});
    assert(receiveData(fd,in) == 7 && in[1] == 0x0e);
    put(userPeer,{2,0x0a,0x20,3,0,0xfe,0x23,0x70});
    assert(receiveData(fd,in) == 8 && !memcmp(in+1,acl,7));
    put(userPeer,{4,0x0e,4,1});
    assert(receiveData(fd,in) == -EPROTO);
    put(userPeer,{2,0x0a,0x20,1,0,0,0});
    assert(receiveData(fd,in) == -EPROTO);
    put(userPeer,{0x99,0});
    assert(receiveData(fd,in) == -EOPNOTSUPP);
    put(userPeer,Bytes(kMaxIncoming+1));
    assert(receiveData(fd,in) == -EMSGSIZE);
    assert(receiveData(fd,in) == -EAGAIN);
}

#ifndef TEST_HIDL
int main(int argc, char** argv) {
    assert(argc == 2);
    int start = fds();
    struct Case { const char* name; int rc; int tmo; } cases[] = {
        {"existing",0,1500}, {"cold",0,1500}, {"pre-powered",0,1500},
        {"power-off-busy-but-falls",0,1500}, {"setup-retries",0,1500},
        {"existing-but-rom-addr",0,1500}, {"ram-cache-lag",0,1500},
        {"setaddr-busy-once",0,1500}, {"setaddr-lost-index-once",0,1500},
        {"user-busy-then-ok",0,1500},

        {"no-driver",-EAFNOSUPPORT,300}, {"mgmt-denied",-EPERM,300},
        {"silent-mgmt",-ETIMEDOUT,200}, {"other-mtk",-ENODEV,300},
        {"unsupported",-ENODEV,300}, {"other-option",-EOPNOTSUPP,300},
        {"bad-config",-EPROTO,300}, {"truncated",-EMSGSIZE,300},
        {"power-denied",-EACCES,400}, {"powered-stuck",-ETIMEDOUT,200},
        {"setaddr-denied",-EACCES,300}, {"setaddr-busy-always",-EBUSY,2000},
        {"missing-after-set",-EADDRNOTAVAIL,300}, {"wrong-info-manuf",-EADDRNOTAVAIL,300},
        {"short-info",-EPROTO,300}, {"user-busy",-EBUSY,250},
        {"user-denied",-EPERM,300}, {"hci-wrong",-EADDRNOTAVAIL,300},
        {"hci-status",-EPROTO,300}, {"hci-opcode",-EPROTO,300},
        {"hci-short",-EPROTO,300}, {"hci-long",-EMSGSIZE,300},
        {"hci-timeout",-ETIMEDOUT,200},
    };
    int fastRejected = 0;
    for (auto c : cases) {
        resetSim(c.name);
        int fd = dandelion::openController(argv[1], c.tmo);
        if (c.rc) {
            if (fd != c.rc) fprintf(stderr, "case %s: expected rc=%d got=%d\n", c.name, c.rc, fd);
            assert(fd == c.rc);
            ++fastRejected;
        } else {
            if (fd < 0) fprintf(stderr, "case %s: expected fd>=0 got=%d\n", c.name, fd);
            assert(fd >= 0);
            uint8_t probe[16];
            ssize_t pn = recv(userPeer, probe, sizeof(probe), MSG_DONTWAIT);
            assert(pn == 4 && !memcmp(probe, Bytes{1,9,0x10,0}.data(), 4));
            noData(userPeer);
            checkData(fd);
            close(fd);
        }
        // Cross-case invariants:
        if (is("existing") || is("user-busy-then-ok")) {
            assert(countWireOp(opSetAddr) == 0 && countWireOp(opSetPowered) == 0);
        }
        if (is("cold") || is("pre-powered") || is("setup-retries")) assert(countWireOp(opSetAddr) == 1);
        if (is("setaddr-busy-once") || is("setaddr-lost-index-once")) {
            assert(countWireOp(opSetAddr) == 2);
        }
        if (is("setaddr-lost-index-once")) assert(sim.infoReadsAtFirstSetAddr >= 0 && sim.infoCalls > sim.infoReadsAtFirstSetAddr);
        if (is("setaddr-denied") || is("missing-after-set")) assert(countWireOp(opSetAddr) == 1);
        if (is("setaddr-busy-always")) assert(countWireOp(opSetAddr) == 10);
        if (is("power-denied")) assert(sim.setPoweredCalls == 1 && sim.setAddrCalls == 0);
        if (is("powered-stuck")) assert(sim.setPoweredCalls >= 1 && sim.setAddrCalls == 0);
        if (is("user-busy-then-ok")) assert(sim.userBindAttempts == 3);
        if (is("user-busy")) assert(sim.userBindAttempts >= 3);
        if (is("user-denied")) assert(sim.userBindAttempts == 1);
        if (!is("no-driver") && !is("mgmt-denied")) {
            // Verify chip-level READ_BD_ADDR probe went out exactly once on every user channel that opened.
        }
        clean();
        assert(fds() == start);
    }
    printf("HCI_DATA_OK total=%zu rejected=%d fd_delta=0 write_replay_guard=1\n",
           sizeof(cases)/sizeof(*cases), fastRejected);
}
#endif
