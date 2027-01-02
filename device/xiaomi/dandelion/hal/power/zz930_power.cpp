/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Dandelion AIDL Power HAL (android.hardware.power V3) for MT6765 / Linux 7.3.8.
 * Implements honest mode/boost support and ADPF hint sessions via uclamp.
 */
#include <aidl/android/hardware/power/BnPower.h>
#include <aidl/android/hardware/power/BnPowerHintSession.h>
#include <aidl/android/hardware/power/Boost.h>
#include <aidl/android/hardware/power/IPowerHintSession.h>
#include <aidl/android/hardware/power/Mode.h>
#include <aidl/android/hardware/power/WorkDuration.h>

#include <android/binder_ibinder.h>
#include <android/binder_interface_utils.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <csignal>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <string>
#include <sys/syscall.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {

using aidl::android::hardware::power::Boost;
using aidl::android::hardware::power::BnPower;
using aidl::android::hardware::power::BnPowerHintSession;
using aidl::android::hardware::power::IPowerHintSession;
using aidl::android::hardware::power::Mode;
using aidl::android::hardware::power::WorkDuration;
using ndk::ScopedAStatus;

constexpr const char* kBigMaxPath = "/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq";
constexpr const char* kBigMinPath = "/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq";
constexpr const char* kLittleMaxPath = "/sys/devices/system/cpu/cpufreq/policy4/scaling_max_freq";
constexpr const char* kLittleMinPath = "/sys/devices/system/cpu/cpufreq/policy4/scaling_min_freq";

constexpr int kDefaultBigMax = 2200000;
constexpr int kDefaultBigMin = 900000;
constexpr int kDefaultLittleMax = 1700000;
constexpr int kDefaultLittleMin = 400000;

constexpr int kLowPowerBigMax = 1400000;
constexpr int kLowPowerLittleMax = 1300000;
constexpr int kSustainedBigMax = 1700000;
constexpr int kSustainedLittleMax = 1500000;

constexpr int64_t kPreferredRateNs = 16666666; /* 60 Hz */

constexpr uint64_t kSchedFlagKeepPolicy = 0x08;
constexpr uint64_t kSchedFlagKeepParams = 0x10;
constexpr uint64_t kSchedFlagUtilClampMin = 0x20;

struct zz_sched_attr {
    uint32_t size;
    uint32_t sched_policy;
    uint64_t sched_flags;
    int32_t sched_nice;
    uint32_t sched_priority;
    uint64_t sched_runtime;
    uint64_t sched_deadline;
    uint64_t sched_period;
    uint32_t sched_util_min;
    uint32_t sched_util_max;
};

void logf(const char* fmt, ...) {
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0) {
        if (n > (int)sizeof(buf)) n = (int)sizeof(buf);
        ssize_t ignored = write(STDERR_FILENO, buf, (size_t)n);
        (void)ignored;
    }
}

bool readIntFile(const char* path, int* out) {
    FILE* f = fopen(path, "r");
    if (!f) return false;
    int v = 0;
    bool ok = (fscanf(f, "%d", &v) == 1);
    fclose(f);
    if (ok && out) *out = v;
    return ok;
}

bool writeIntFile(const char* path, int value) {
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) {
        logf("ZZPOWER write open %s failed errno=%d\n", path, errno);
        return false;
    }
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%d\n", value);
    ssize_t w = write(fd, buf, (size_t)n);
    int savedErrno = errno;
    close(fd);
    if (w != n) {
        logf("ZZPOWER write %s=%d failed w=%zd errno=%d\n", path, value, w, savedErrno);
        return false;
    }
    return true;
}

bool isSupportedMode(Mode type) {
    return type == Mode::LOW_POWER || type == Mode::SUSTAINED_PERFORMANCE;
}

bool isSupportedBoost(Boost type) {
    return type == Boost::INTERACTION || type == Boost::DISPLAY_UPDATE_IMMINENT ||
           type == Boost::CAMERA_LAUNCH || type == Boost::CAMERA_SHOT;
}

class HintSession : public BnPowerHintSession {
  public:
    HintSession(const std::vector<int32_t>& tids, int64_t durationNs)
        : tids_(tids), targetNs_(std::clamp<int64_t>(durationNs, 1000000, 1000000000)) {}

    ~HintSession() override {
        std::lock_guard<std::mutex> lk(mtx_);
        closeLocked();
    }

    ScopedAStatus updateTargetWorkDuration(int64_t targetDurationNanos) override {
        if (targetDurationNanos <= 0) {
            return ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
        }
        std::lock_guard<std::mutex> lk(mtx_);
        targetNs_ = std::clamp<int64_t>(targetDurationNanos, 1000000, 1000000000);
        return ScopedAStatus::ok();
    }

    ScopedAStatus reportActualWorkDuration(const std::vector<WorkDuration>& durations) override {
        if (durations.empty()) return ScopedAStatus::ok();
        int64_t sum = 0;
        int count = 0;
        for (const auto& d : durations) {
            if (d.durationNanos > 0) {
                sum += d.durationNanos;
                ++count;
            }
        }
        if (count == 0) return ScopedAStatus::ok();
        double avg = static_cast<double>(sum) / static_cast<double>(count);
        std::lock_guard<std::mutex> lk(mtx_);
        if (closed_ || paused_) return ScopedAStatus::ok();
        double ratio = avg / static_cast<double>(targetNs_);
        uint32_t newMin = uclampMin_;
        if (ratio > 1.0) {
            double delta = std::min(256.0, (ratio - 1.0) * 512.0 + 32.0);
            newMin = static_cast<uint32_t>(std::min<int>(1024, static_cast<int>(uclampMin_) + static_cast<int>(delta)));
        } else if (ratio < 0.85 && uclampMin_ > 0) {
            newMin = static_cast<uint32_t>(uclampMin_ * 0.88);
            if (newMin < 16) newMin = 0;
        }
        if (newMin != uclampMin_) {
            uclampMin_ = newMin;
            applyUclampLocked(uclampMin_);
        }
        return ScopedAStatus::ok();
    }

    ScopedAStatus pause() override {
        std::lock_guard<std::mutex> lk(mtx_);
        if (!closed_) {
            paused_ = true;
            applyUclampLocked(0);
        }
        return ScopedAStatus::ok();
    }

    ScopedAStatus resume() override {
        std::lock_guard<std::mutex> lk(mtx_);
        if (!closed_) {
            paused_ = false;
            applyUclampLocked(uclampMin_);
        }
        return ScopedAStatus::ok();
    }

    ScopedAStatus close() override {
        std::lock_guard<std::mutex> lk(mtx_);
        closeLocked();
        return ScopedAStatus::ok();
    }

  private:
    void closeLocked() {
        if (closed_) return;
        closed_ = true;
        applyUclampLocked(0);
        tids_.clear();
    }

    void applyUclampLocked(uint32_t val) {
        for (int32_t tid : tids_) {
            zz_sched_attr attr;
            memset(&attr, 0, sizeof(attr));
            attr.size = sizeof(attr);
            attr.sched_flags = kSchedFlagKeepPolicy | kSchedFlagKeepParams | kSchedFlagUtilClampMin;
            attr.sched_util_min = val;
            attr.sched_util_max = 1024;
            long r = syscall(__NR_sched_setattr, tid, &attr, 0);
            if (r != 0 && !warnedFail_) {
                logf("ZZPOWER uclamp_set tid=%d val=%u errno=%d\n", tid, val, errno);
                warnedFail_ = true;
            }
        }
    }

    std::mutex mtx_;
    std::vector<int32_t> tids_;
    int64_t targetNs_;
    uint32_t uclampMin_ = 0;
    bool paused_ = false;
    bool closed_ = false;
    bool warnedFail_ = false;
};

class Power : public BnPower {
  public:
    Power() {
        readIntFile(kBigMaxPath, &bigOrigMax_);
        readIntFile(kBigMinPath, &bigOrigMin_);
        readIntFile(kLittleMaxPath, &littleOrigMax_);
        readIntFile(kLittleMinPath, &littleOrigMin_);
        if (bigOrigMax_ <= 0) bigOrigMax_ = kDefaultBigMax;
        if (bigOrigMin_ <= 0) bigOrigMin_ = kDefaultBigMin;
        if (littleOrigMax_ <= 0) littleOrigMax_ = kDefaultLittleMax;
        if (littleOrigMin_ <= 0) littleOrigMin_ = kDefaultLittleMin;
        logf("ZZPOWER init bigMax=%d bigMin=%d littleMax=%d littleMin=%d\n",
             bigOrigMax_, bigOrigMin_, littleOrigMax_, littleOrigMin_);
        boostThread_ = std::thread([this]() { boostWorker(); });
    }

    ~Power() override {
        {
            std::lock_guard<std::mutex> lk(boostMtx_);
            boostStop_ = true;
        }
        boostCv_.notify_all();
        if (boostThread_.joinable()) boostThread_.join();
    }

    ScopedAStatus setMode(Mode type, bool enabled) override {
        if (!isSupportedMode(type)) {
            logf("ZZPOWER setMode unsupported type=%d enabled=%d\n", static_cast<int>(type), enabled);
            return ScopedAStatus::ok();
        }
        std::lock_guard<std::mutex> lk(modeMtx_);
        bool changed = false;
        if (type == Mode::LOW_POWER && lowPower_ != enabled) {
            lowPower_ = enabled;
            changed = true;
        } else if (type == Mode::SUSTAINED_PERFORMANCE && sustained_ != enabled) {
            sustained_ = enabled;
            changed = true;
        }
        if (changed) {
            applyCapsLocked();
            int bigMax = 0, littleMax = 0;
            computeCapsLocked(&bigMax, &littleMax);
            logf("ZZPOWER setMode type=%d enabled=%d -> bigMax=%d littleMax=%d\n",
                 static_cast<int>(type), enabled, bigMax, littleMax);
        }
        return ScopedAStatus::ok();
    }

    ScopedAStatus isModeSupported(Mode type, bool* _aidl_return) override {
        *_aidl_return = isSupportedMode(type);
        return ScopedAStatus::ok();
    }

    ScopedAStatus setBoost(Boost type, int32_t durationMs) override {
        if (!isSupportedBoost(type)) {
            logf("ZZPOWER setBoost unsupported type=%d duration=%d\n", static_cast<int>(type), durationMs);
            return ScopedAStatus::ok();
        }
        if (durationMs <= 0) durationMs = 80;
        durationMs = std::clamp(durationMs, 10, 1000);
        std::lock_guard<std::mutex> lk(boostMtx_);
        auto now = std::chrono::steady_clock::now();
        auto deadline = now + std::chrono::milliseconds(durationMs);
        if (!boostActive_) {
            int curMax = 0;
            int curMin = 0;
            readIntFile(kBigMaxPath, &curMax);
            readIntFile(kBigMinPath, &curMin);
            savedBigMin_ = (curMin > 0) ? curMin : bigOrigMin_;
            int target = (curMax > 0) ? std::min(curMax, bigOrigMax_) : bigOrigMax_;
            if (target > savedBigMin_) {
                writeIntFile(kBigMinPath, target);
            }
            boostActive_ = true;
            logf("ZZPOWER boost_start type=%d targetMin=%d savedMin=%d duration=%d\n",
                 static_cast<int>(type), target, savedBigMin_, durationMs);
        }
        if (deadline > boostDeadline_) boostDeadline_ = deadline;
        boostCv_.notify_all();
        return ScopedAStatus::ok();
    }

    ScopedAStatus isBoostSupported(Boost type, bool* _aidl_return) override {
        *_aidl_return = isSupportedBoost(type);
        return ScopedAStatus::ok();
    }

    ScopedAStatus createHintSession(int32_t tgid, int32_t uid, const std::vector<int32_t>& threadIds,
                                    int64_t durationNanos,
                                    std::shared_ptr<IPowerHintSession>* _aidl_return) override {
        if (threadIds.empty() || durationNanos <= 0 || _aidl_return == nullptr) {
            return ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
        }
        auto session = ndk::SharedRefBase::make<HintSession>(threadIds, durationNanos);
        *_aidl_return = session;
        logf("ZZPOWER hint_session tgid=%d uid=%d tids=%zu targetNs=%lld\n",
             tgid, uid, threadIds.size(), static_cast<long long>(durationNanos));
        return ScopedAStatus::ok();
    }

    ScopedAStatus getHintSessionPreferredRate(int64_t* outNanoseconds) override {
        if (outNanoseconds == nullptr) {
            return ScopedAStatus::fromExceptionCode(EX_ILLEGAL_ARGUMENT);
        }
        *outNanoseconds = kPreferredRateNs;
        return ScopedAStatus::ok();
    }

  private:
    void computeCapsLocked(int* bigMax, int* littleMax) {
        int b = bigOrigMax_;
        int l = littleOrigMax_;
        if (lowPower_) {
            b = std::min(b, kLowPowerBigMax);
            l = std::min(l, kLowPowerLittleMax);
        }
        if (sustained_) {
            b = std::min(b, kSustainedBigMax);
            l = std::min(l, kSustainedLittleMax);
        }
        *bigMax = b;
        *littleMax = l;
    }

    void applyCapsLocked() {
        int bigMax = 0, littleMax = 0;
        computeCapsLocked(&bigMax, &littleMax);
        /* Raise limits first when restoring; lower big first then little to avoid max<min transient. */
        if (bigMax >= bigOrigMax_ && littleMax >= littleOrigMax_) {
            writeIntFile(kBigMaxPath, bigMax);
            writeIntFile(kLittleMaxPath, littleMax);
        } else {
            writeIntFile(kBigMaxPath, bigMax);
            writeIntFile(kLittleMaxPath, littleMax);
        }
    }

    void boostWorker() {
        std::unique_lock<std::mutex> lk(boostMtx_);
        while (true) {
            if (boostStop_) break;
            if (!boostActive_) {
                boostCv_.wait(lk);
                continue;
            }
            auto now = std::chrono::steady_clock::now();
            if (now < boostDeadline_) {
                boostCv_.wait_until(lk, boostDeadline_);
                continue;
            }
            boostActive_ = false;
            writeIntFile(kBigMinPath, savedBigMin_);
            logf("ZZPOWER boost_expired restoredMin=%d\n", savedBigMin_);
        }
        if (boostActive_) {
            boostActive_ = false;
            writeIntFile(kBigMinPath, savedBigMin_);
        }
    }

    std::mutex modeMtx_;
    int bigOrigMax_ = kDefaultBigMax;
    int bigOrigMin_ = kDefaultBigMin;
    int littleOrigMax_ = kDefaultLittleMax;
    int littleOrigMin_ = kDefaultLittleMin;
    bool lowPower_ = false;
    bool sustained_ = false;

    std::mutex boostMtx_;
    std::condition_variable boostCv_;
    std::thread boostThread_;
    bool boostStop_ = false;
    bool boostActive_ = false;
    int savedBigMin_ = kDefaultBigMin;
    std::chrono::steady_clock::time_point boostDeadline_{};
};

}  // namespace

int main() {
    signal(SIGPIPE, SIG_IGN);
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    ABinderProcess_startThreadPool();
    std::shared_ptr<Power> power = ndk::SharedRefBase::make<Power>();
    const std::string instance = std::string(Power::descriptor) + "/default";
    binder_status_t status = AServiceManager_addService(power->asBinder().get(), instance.c_str());
    if (status != STATUS_OK) {
        logf("ZZPOWER addService %s failed status=%d\n", instance.c_str(), status);
        return 1;
    }
    logf("ZZPOWER service registered %s\n", instance.c_str());
    ABinderProcess_joinThreadPool();
    return 0;
}
