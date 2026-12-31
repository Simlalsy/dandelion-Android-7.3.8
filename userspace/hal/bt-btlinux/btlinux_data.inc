namespace {
std::mutex& btIoMutex() {
    static std::mutex m;
    return m;
}
}

Return<void> BluetoothHci::initialize_impl(
        const ::android::sp<V1_0::IBluetoothHciCallbacks>& cb,
        const ::android::sp<V1_1::IBluetoothHciCallbacks>&) {
    if (!cb) return Void();
    auto reject = [&]() {
        if (!cb->initializationComplete(V1_0::Status::INITIALIZATION_ERROR).isOk())
            ALOGE("Bluetooth client disconnected during initialization");
        return Void();
    };
    {
        std::lock_guard<std::mutex> lk(btIoMutex());
        if (bt_soc_fd_ >= 0) return reject();
    }
    int fd = dandelion::openController("/vendor/etc/bluetooth/dandelion.bdaddr", 40000);
    if (fd < 0) {
        ALOGE("Cannot acquire verified MTK hci0: %d", fd);
        return reject();
    }
    int wake = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (wake < 0) {
        ::close(fd);
        return reject();
    }
    death_recipient_->setHasDied(false);
    auto linked = cb->linkToDeath(death_recipient_, 0);
    if (!linked.isOk() || !bool(linked)) {
        ::close(wake);
        ::close(fd);
        return reject();
    }
    {
        std::lock_guard<std::mutex> lk(btIoMutex());
        if (bt_soc_fd_ >= 0) {
            ::close(wake);
            ::close(fd);
            return reject();
        }
        bt_soc_fd_ = fd;
        wake_fd_ = wake;
    }
    unlink_cb_ = [cb](sp<BluetoothDeathRecipient>& death) {
        if (!death->getHasDied() && !cb->unlinkToDeath(death).isOk())
            ALOGE("Bluetooth client disconnected during close");
    };
    worker_ = std::thread([cb, fd, wake]() {
        pollfd watch[] = {{wake, POLLIN, 0}, {fd, POLLIN, 0}};
        for (;;) {
            int rc = poll(watch, 2, -1);
            if (rc < 0 && errno == EINTR) continue;
            if (rc < 0 || watch[0].revents || !(watch[1].revents & POLLIN)) return;
            uint8_t packet[dandelion::kMaxIncoming];
            ssize_t n = dandelion::receiveData(fd, packet);
            if (n == -EAGAIN || n == -EINTR || n == -EOPNOTSUPP || n == -EPROTO || n == -EMSGSIZE) continue;
            if (n < 0) return;
            hidl_vec<uint8_t> body;
            body.setToExternal(packet + 1, n - 1);
            auto result = packet[0] == 4 ? cb->hciEventReceived(body) : cb->aclDataReceived(body);
            if (!result.isOk()) return;
        }
    });
    if (!cb->initializationComplete(V1_0::Status::SUCCESS).isOk()) return close();
    return Void();
}

Return<void> BluetoothHci::close() {
    std::lock_guard<std::mutex> lk(btIoMutex());
    if (bt_soc_fd_ < 0) return Void();
    auto ucb = std::move(unlink_cb_);
    unlink_cb_ = nullptr;
    int oldFd = bt_soc_fd_;
    int oldWake = wake_fd_;
    bt_soc_fd_ = -1;
    wake_fd_ = -1;
    if (ucb) ucb(death_recipient_);
    if (oldWake >= 0 && TEMP_FAILURE_RETRY(eventfd_write(oldWake, 1)) < 0)
        ALOGE("Unable to signal Bluetooth data worker");
    if (worker_.joinable()) worker_.join();
    if (oldWake >= 0) ::close(oldWake);
    if (oldFd >= 0) ::close(oldFd);
    return Void();
}

void BluetoothHci::sendDataToController(const uint8_t type, const hidl_vec<uint8_t>& data) {
    std::lock_guard<std::mutex> lk(btIoMutex());
    if (bt_soc_fd_ < 0 || (type != HCI_DATA_TYPE_COMMAND && type != HCI_DATA_TYPE_ACL)) return;
    ssize_t n = dandelion::sendData(bt_soc_fd_, type, data.data(), data.size());
    if (n < 0) ALOGE("Bluetooth controller rejected packet: %zd", n);
}
