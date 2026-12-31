#include "aidl/android/hardware/vibrator/BnVibrator.h"

#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <android/binder_status.h>

#include <fcntl.h>
#include <linux/input.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

using aidl::android::hardware::vibrator::BnVibrator;
using aidl::android::hardware::vibrator::Braking;
using aidl::android::hardware::vibrator::CompositeEffect;
using aidl::android::hardware::vibrator::CompositePrimitive;
using aidl::android::hardware::vibrator::Effect;
using aidl::android::hardware::vibrator::EffectStrength;
using aidl::android::hardware::vibrator::IVibrator;
using aidl::android::hardware::vibrator::IVibratorCallback;
using aidl::android::hardware::vibrator::PrimitivePwle;

static std::string readSmallFile(const std::string& path) {
    char buf[128] = {0};
    int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) return "";
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) return "";
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r')) buf[--n] = 0;
    return std::string(buf, n);
}

static std::string findRegulatorDir() {
    DIR* d = opendir("/sys/class/regulator");
    if (!d) return "";
    std::string found;
    while (auto* e = readdir(d)) {
        if (e->d_name[0] == '.') continue;
        std::string p = std::string("/sys/class/regulator/") + e->d_name;
        if (readSmallFile(p + "/name") == "vibr") {
            found = p;
            break;
        }
    }
    closedir(d);
    return found;
}

static std::string regStateStr() {
    static std::string dir = findRegulatorDir();
    if (dir.empty()) return "NO_REG_DIR";
    return readSmallFile(dir + "/state") + "@" + readSmallFile(dir + "/microvolts");
}

static int findHapticEventNode(std::string* pathOut) {
    DIR* d = opendir("/sys/class/input");
    if (!d) return -1;
    std::string path;
    while (auto* e = readdir(d)) {
        if (strncmp(e->d_name, "event", 5) != 0) continue;
        std::string sys = std::string("/sys/class/input/") + e->d_name + "/device/name";
        std::string name = readSmallFile(sys);
        if (name.find("haptic") != std::string::npos || name.find("vibr") != std::string::npos) {
            path = std::string("/dev/input/") + e->d_name;
            break;
        }
    }
    closedir(d);
    if (path.empty()) path = "/dev/input/event3";
    *pathOut = path;
    return 0;
}

static int writeFfEvent(int fd, int id, int value) {
    struct input_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.type = EV_FF;
    ev.code = static_cast<__u16>(id);
    ev.value = value;
    ssize_t w = write(fd, &ev, sizeof(ev));
    return (w == static_cast<ssize_t>(sizeof(ev))) ? 0 : -1;
}

static int uploadAndStartRumble(int fd, int* idInOut, int durationMs, uint16_t mag) {
    if (fd < 0) return -1;
    if (*idInOut >= 0) writeFfEvent(fd, *idInOut, 0);

    struct ff_effect eff;
    memset(&eff, 0, sizeof(eff));
    eff.type = FF_RUMBLE;
    eff.id = (*idInOut >= 0) ? static_cast<__s16>(*idInOut) : -1;
    int len = durationMs < 1 ? 1 : (durationMs > 5000 ? 5000 : durationMs);
    eff.replay.length = static_cast<__u16>(len);
    eff.u.rumble.strong_magnitude = mag ? mag : 1;
    eff.u.rumble.weak_magnitude = mag ? mag : 1;
    if (ioctl(fd, EVIOCSFF, &eff) < 0) return -1;
    *idInOut = eff.id;
    return writeFfEvent(fd, eff.id, 1);
}

static int runKernelSelftest() {
    std::string path;
    findHapticEventNode(&path);
    int fd = open(path.c_str(), O_RDWR | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "SELFTEST_OPEN_FAIL path=%s errno=%d\n", path.c_str(), errno);
        fflush(stderr);
        return 2;
    }
    std::string before = regStateStr();
    int id = -1;
    int rc = uploadAndStartRumble(fd, &id, 200, static_cast<uint16_t>(0.85f * 65535));
    usleep(60 * 1000);
    std::string during = regStateStr();
    writeFfEvent(fd, id, 0);
    usleep(120 * 1000);
    std::string after = regStateStr();
    close(fd);
    fprintf(stderr, "SELFTEST_VIB path=%s rc=%d effect_id=%d reg_before=[%s] reg_during=[%s] reg_after=[%s]\n",
            path.c_str(), rc, id, before.c_str(), during.c_str(), after.c_str());
    fflush(stderr);
    return (rc == 0 && during.find("enabled") != std::string::npos) ? 0 : 3;
}

class VibratorImpl : public BnVibrator {
    ndk::ScopedAStatus getCapabilities(int32_t* _aidl_return) override {
        *_aidl_return = IVibrator::CAP_ON_CALLBACK | IVibrator::CAP_PERFORM_CALLBACK | IVibrator::CAP_AMPLITUDE_CONTROL;
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus off() override {
        std::shared_ptr<IVibratorCallback> cb;
        {
            std::lock_guard<std::mutex> lk(mMtx);
            cb = mCb;
            mCb = nullptr;
            mPlaying = false;
            stopLocked();
        }
        mCv.notify_all();
        if (cb) cb->onComplete();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus on(int32_t timeoutMs, const std::shared_ptr<IVibratorCallback>& callback) override {
        if (timeoutMs < 1) timeoutMs = 1;
        if (timeoutMs > 3000) timeoutMs = 3000;
        float amp = mAmplitude.load();
        if (amp < 0.05f) amp = 0.05f;
        if (amp > 1.0f) amp = 1.0f;
        uint16_t mag = static_cast<uint16_t>(amp * 65535.0f);
        startPulse(timeoutMs, mag, callback);
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus perform(Effect effect, EffectStrength strength,
                               const std::shared_ptr<IVibratorCallback>& callback,
                               int32_t* _aidl_return) override {
        int dur = 12;
        switch (effect) {
            case Effect::TICK: dur = 10; break;
            case Effect::CLICK: dur = 16; break;
            case Effect::HEAVY_CLICK: dur = 22; break;
            case Effect::POP: dur = 12; break;
            case Effect::THUD: dur = 28; break;
            default:
                return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
        }
        float s = 0.7f;
        if (strength == EffectStrength::LIGHT) s = 0.4f;
        else if (strength == EffectStrength::STRONG) s = 1.0f;
        float amp = mAmplitude.load();
        float f = amp * s;
        if (f < 0.05f) f = 0.05f;
        if (f > 1.0f) f = 1.0f;
        uint16_t mag = static_cast<uint16_t>(f * 65535.0f);
        *_aidl_return = dur;
        startPulse(dur, mag, callback);
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getSupportedEffects(std::vector<Effect>* _aidl_return) override {
        *_aidl_return = {Effect::TICK, Effect::CLICK, Effect::HEAVY_CLICK, Effect::POP, Effect::THUD};
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus setAmplitude(float amplitude) override {
        if (amplitude < 0.0f) amplitude = 0.0f;
        if (amplitude > 1.0f) amplitude = 1.0f;
        mAmplitude.store(amplitude > 0.0f ? amplitude : 0.05f);
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus setExternalControl(bool) override {
        return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
    }
    ndk::ScopedAStatus getCompositionDelayMax(int32_t* v) override { *v = 0; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus getCompositionSizeMax(int32_t* v) override { *v = 0; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus getSupportedPrimitives(std::vector<CompositePrimitive>*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getPrimitiveDuration(CompositePrimitive, int32_t*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus compose(const std::vector<CompositeEffect>&, const std::shared_ptr<IVibratorCallback>&) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getSupportedAlwaysOnEffects(std::vector<Effect>* v) override { v->clear(); return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus alwaysOnEnable(int32_t, Effect, EffectStrength) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus alwaysOnDisable(int32_t) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getResonantFrequency(float*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getQFactor(float*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getFrequencyResolution(float*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getFrequencyMinimum(float*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getBandwidthAmplitudeMap(std::vector<float>*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getPwlePrimitiveDurationMax(int32_t*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getPwleCompositionSizeMax(int32_t*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus getSupportedBraking(std::vector<Braking>*) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }
    ndk::ScopedAStatus composePwle(const std::vector<PrimitivePwle>&, const std::shared_ptr<IVibratorCallback>&) override { return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }

public:
    VibratorImpl() {
        std::thread([this]() { workerLoop(); }).detach();
    }

private:
    std::mutex mMtx;
    std::condition_variable mCv;
    int mFd = -1;
    int mEffectId = -1;
    bool mPlaying = false;
    std::chrono::steady_clock::time_point mStopAt;
    long long mLastStartMs = 0;
    std::shared_ptr<IVibratorCallback> mCb;
    std::atomic<float> mAmplitude{0.85f};

    int ensureFdLocked() {
        if (mFd >= 0) {
            if (fcntl(mFd, F_GETFD) >= 0) return mFd;
            close(mFd);
            mFd = -1;
            mEffectId = -1;
        }
        std::string path;
        findHapticEventNode(&path);
        mFd = open(path.c_str(), O_RDWR | O_NONBLOCK | O_CLOEXEC);
        return mFd;
    }

    void stopLocked() {
        if (mFd >= 0 && mEffectId >= 0) writeFfEvent(mFd, mEffectId, 0);
    }

    void startPulse(int durMs, uint16_t mag, const std::shared_ptr<IVibratorCallback>& cb) {
        std::shared_ptr<IVibratorCallback> prevCb;
        {
            std::lock_guard<std::mutex> lk(mMtx);
            prevCb = mCb;
            mCb = nullptr;
            if (mPlaying) stopLocked();
            mPlaying = false;
            int fd = ensureFdLocked();
            if (fd >= 0) {
                int rc = uploadAndStartRumble(fd, &mEffectId, durMs, mag);
                if (rc == 0) {
                    mPlaying = true;
                    auto nowTp = std::chrono::steady_clock::now();
                    mLastStartMs = std::chrono::duration_cast<std::chrono::milliseconds>(nowTp.time_since_epoch()).count();
                    mStopAt = nowTp + std::chrono::milliseconds(durMs);
                    mCb = cb;
                }
            }
        }
        if (prevCb) prevCb->onComplete();
        mCv.notify_all();
        char line[128];
        int n = snprintf(line, sizeof(line), "VIBHAL startPulse dur=%d mag=%u ok=%d\n", durMs, mag, mPlaying ? 1 : 0);
        write(2, line, n);
    }

    void workerLoop() {
        std::unique_lock<std::mutex> lk(mMtx);
        for (;;) {
            if (!mPlaying) {
                mCv.wait(lk, [this]() { return mPlaying; });
                continue;
            }
            mCv.wait_until(lk, mStopAt);
            if (!mPlaying) continue;
            if (std::chrono::steady_clock::now() >= mStopAt) {
                std::shared_ptr<IVibratorCallback> cb = mCb;
                mCb = nullptr;
                mPlaying = false;
                stopLocked();
                long long elapsedMs = 0;
                if (mLastStartMs > 0) {
                    elapsedMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::steady_clock::now().time_since_epoch()).count() - mLastStartMs;
                }
                lk.unlock();
                char line2[128];
                int n2 = snprintf(line2, sizeof(line2), "VIBHAL timerComplete elapsed=%lldms cb=%d\n", elapsedMs, cb ? 1 : 0);
                write(2, line2, n2);
                if (cb) cb->onComplete();
                lk.lock();
            }
        }
    }
};

int main(int argc, char** argv) {
    if (argc >= 2 && strcmp(argv[1], "--selftest-ff") == 0) {
        return runKernelSelftest();
    }

    ABinderProcess_setThreadPoolMaxThreadCount(3);
    auto vib = ndk::SharedRefBase::make<VibratorImpl>();
    std::string name = std::string(IVibrator::descriptor) + "/default";
    binder_status_t status = AServiceManager_addService(vib->asBinder().get(), name.c_str());
    char line[160];
    int n = snprintf(line, sizeof(line), "VIBHAL addService(%s) status=%d\n", name.c_str(), (int)status);
    write(2, line, n);
    if (status != STATUS_OK) return 1;

    ABinderProcess_joinThreadPool();
    return 1;
}
