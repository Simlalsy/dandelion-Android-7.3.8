#define TEST_HIDL
#include "test_data.cpp"
#include "bluetooth_hci.h"
#include <android/hardware/bluetooth/1.1/BpHwBluetoothHciCallbacks.h>
#include <atomic>
#include <utils/Log.h>

using android::sp;
using android::hardware::hidl_death_recipient;
using android::hardware::hidl_vec;
using android::hardware::Return;
using android::hardware::Void;
using android::hardware::bluetooth::V1_0::Status;
using android::hardware::bluetooth::V1_1::BpHwBluetoothHciCallbacks;
using android::hardware::bluetooth::V1_1::btlinux::BluetoothHci;

class Client final : public BpHwBluetoothHciCallbacks {
public:
    Client() : BpHwBluetoothHciCallbacks(nullptr) {}
    int opened = 0, rejected = 0;
    std::atomic<int> events{0}, packets{0};
    sp<hidl_death_recipient> recipient;
    Return<bool> linkToDeath(const sp<hidl_death_recipient>& d, uint64_t) override {
        assert(!recipient);
        if (is("link-fail")) return false;
        recipient = d;
        return true;
    }
    Return<bool> unlinkToDeath(const sp<hidl_death_recipient>& d) override {
        assert(recipient && recipient == d);
        recipient.clear();
        return true;
    }
    Return<void> initializationComplete(Status status) override {
        if (status == Status::SUCCESS) ++opened;
        else { assert(status == Status::INITIALIZATION_ERROR); ++rejected; }
        return Void();
    }
    Return<void> hciEventReceived(const hidl_vec<uint8_t>& data) override {
        const uint8_t expected[] = {0x0e,4,1,3,0x0c,0};
        assert(data.size() == sizeof(expected) && !memcmp(data.data(),expected,sizeof(expected)));
        ++events;
        return Void();
    }
    Return<void> aclDataReceived(const hidl_vec<uint8_t>& data) override {
        const uint8_t expected[] = {0x23,0x20,3,0,0xc1,0x67,0x50};
        assert(data.size() == sizeof(expected) && !memcmp(data.data(),expected,sizeof(expected)));
        ++packets;
        return Void();
    }
};

int main(int argc, char** argv) {
    assert(argc == 2 && getuid() == 1002);
    sp<BluetoothHci> hal = new BluetoothHci;
    sp<Client> client = new Client;
    assert(hal->close().isOk());
    __android_log_write(ANDROID_LOG_ERROR, "btlinux-test", "fd baseline");
    int before = fds();
    if (!strcmp(argv[1],"bad-config")) {
        resetSim("bad-config");
        assert(hal->initialize_1_1(client).isOk());
        assert(client->rejected == 1 && !client->opened && !client->recipient && sockets == 0);
        assert(hal->close().isOk() && before == fds());
        puts("HIDL_CONFIG_REFUSED sockets=0");
        return 0;
    }
    assert(!strcmp(argv[1],"ready"));
    hidl_vec<uint8_t> cmd{3,0x0c,0};
    hidl_vec<uint8_t> acl{0x23,0x20,3,0,0xc1,0x67,0x50};
    for (auto label : {"user-denied","setaddr-denied","hci-wrong","link-fail"}) {
        resetSim(label);
        assert(hal->initialize_1_1(client).isOk());
        assert(!client->recipient && !client->opened);
        assert(hal->sendHciCommand(cmd).isOk());
        assert(hal->close().isOk());
        clean();
        assert(before == fds());
    }
    assert(client->rejected == 4);
    const char* posModes[] = {"cold", "existing", "cold"};
    for (int round = 1; round <= 3; ++round) {
        resetSim(posModes[round - 1]);
        auto init = round == 2 ? hal->initialize(client) : hal->initialize_1_1(client);
        assert(init.isOk() && client->opened == round && client->recipient);
        uint8_t probe[16];
        ssize_t pn = recv(userPeer, probe, sizeof(probe), MSG_DONTWAIT);
        assert(pn == 4 && !memcmp(probe, Bytes{1,9,0x10,0}.data(), 4));
        noData(userPeer);

        assert(hal->initialize_1_1(client).isOk() && client->rejected == round + 4 && sockets == 2);
        assert(hal->sendHciCommand({3,0x0c,1}).isOk());
        assert(hal->sendAclData({1,2,0,0,3}).isOk());
        noData(userPeer);
        assert(hal->sendHciCommand(cmd).isOk());
        assert(hal->sendAclData(acl).isOk());
        put(userPeer,{4,0x0e,4,1,3,0x0c,0});
        put(userPeer,{2,0x23,0x20,3,0,0xc1,0x67,0x50});
        for (int i=0; i<1500 && client->packets < round; ++i) usleep(1000);
        assert(client->events == round && client->packets == round);

        Bytes c2{1,3,0x0c,0}, a2{2,0x23,0x20,3,0,0xc1,0x67,0x50};
        const Bytes* expList[] = {&c2,&a2};
        for (auto e : expList) {
            uint8_t w[64];
            ssize_t wn = recv(userPeer, w, sizeof(w), MSG_DONTWAIT);
            assert(wn == ssize_t(e->size()) && !memcmp(w, e->data(), e->size()));
        }
        noData(userPeer);
        if (round == 2) {
            client->recipient->serviceDied(0,{});
            client->recipient.clear();
        } else assert(hal->close().isOk() && !client->recipient);
        assert(hal->close().isOk());
        clean();
        assert(before == fds());
    }
    puts("HIDL_DATA_OK opens=3 rejected=7 commands=3 acl_tx=3 events=3 acl_rx=3 invalid_frames_rejected=6 client_death=1 fd_delta=0");
}
