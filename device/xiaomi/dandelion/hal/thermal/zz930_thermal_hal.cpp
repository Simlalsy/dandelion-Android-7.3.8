/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Real thermal sensor HAL (HIDL android.hardware.thermal@2.0 / @1.0 default) for
 * Redmi 9A (dandelion) on kernel 7.3.8. Replaces Redroid's AOSP mock HAL that
 * hardcoded a single fake 30.8 C skin sensor and fake fan cooling device.
 * Interface declarations come from AOSP hardware/interfaces/thermal (Apache-2.0).
 */
#include <android/hardware/thermal/2.0/IThermal.h>
#include <android/hardware/thermal/2.0/IThermalChangedCallback.h>
#include <android/hardware/thermal/2.0/types.h>
#include <android-base/logging.h>
#include <hidl/HidlSupport.h>
#include <hidl/HidlTransportSupport.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <unistd.h>
#include <vector>

namespace android {
namespace hardware {
namespace thermal {
namespace V2_0 {
namespace implementation {

namespace {

constexpr char kThermalClassDir[] = "/sys/class/thermal";

std::string trimLine(const std::string &s) {
    size_t a = 0;
    while (a < s.size() && (s[a] == ' ' || s[a] == '\t' || s[a] == '\n' || s[a] == '\r')) ++a;
    size_t b = s.size();
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\n' || s[b - 1] == '\r')) --b;
    return s.substr(a, b - a);
}

bool readFirstLine(const std::string &path, std::string *out) {
    FILE *f = fopen(path.c_str(), "re");
    if (!f) return false;
    char buf[512];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    if (n == 0) return false;
    buf[n] = '\0';
    *out = trimLine(std::string(buf, n));
    return !out->empty();
}

bool readFloatFile(const std::string &path, float *out) {
    std::string s;
    if (!readFirstLine(path, &s)) return false;
    char *end = nullptr;
    double v = strtod(s.c_str(), &end);
    if (end == s.c_str() || *end != '\0') return false;
    *out = static_cast<float>(v);
    return true;
}

bool readU64File(const std::string &path, uint64_t *out) {
    std::string s;
    if (!readFirstLine(path, &s)) return false;
    char *end = nullptr;
    unsigned long long v = strtoull(s.c_str(), &end, 10);
    if (end == s.c_str() || *end != '\0') return false;
    *out = static_cast<uint64_t>(v);
    return true;
}

float milliCtoC(const std::string &path) {
    float raw = 0.0f;
    if (!readFloatFile(path, &raw)) return NAN;
    return raw / 1000.0f;
}

}  // namespace

using ::android::hardware::interfacesEqual;

// Aliases avoiding name collisions between V1_0 and V2_0.
using CpuUsage = ::android::hardware::thermal::V1_0::CpuUsage;
using CoolingDevice_1_0 = ::android::hardware::thermal::V1_0::CoolingDevice;
using Temperature_1_0 = ::android::hardware::thermal::V1_0::Temperature;
using V1_0_CoolingType = ::android::hardware::thermal::V1_0::CoolingType;
using V1_0_TemperatureType = ::android::hardware::thermal::V1_0::TemperatureType;
using CoolingDevice = ::android::hardware::thermal::V2_0::CoolingDevice;
using Temperature = ::android::hardware::thermal::V2_0::Temperature;
using ThermalStatus = ::android::hardware::thermal::V1_0::ThermalStatus;
using ThermalStatusCode = ::android::hardware::thermal::V1_0::ThermalStatusCode;

struct SensorInfo {
    std::string zoneName;       // e.g. thermal_zone1
    std::string kernelType;     // e.g. soc-thermal
    std::string name;           // HAL-exposed unique sensor name
    TemperatureType type;       // V2_0::TemperatureType
    float passiveThreshold;     // NAN if none
    float criticalThreshold;    // NAN if none
};

struct CoolingInfo {
    std::string cdevName;       // cooling_device0
    std::string name;           // kernel cooling type string
    CoolingType type;           // V2_0::CoolingType
};

struct CallbackSetting {
    CallbackSetting(sp<IThermalChangedCallback> cb, bool filter, TemperatureType t)
        : callback(cb), is_filter_type(filter), type(t) {}
    sp<IThermalChangedCallback> callback;
    bool is_filter_type;
    TemperatureType type;
};

static ThermalStatus okStatus() {
    ThermalStatus s;
    s.code = ThermalStatusCode::SUCCESS;
    s.debugMessage = "";
    return s;
}

static ThermalStatus failStatus(const char *msg) {
    ThermalStatus s;
    s.code = ThermalStatusCode::FAILURE;
    s.debugMessage = msg;
    return s;
}

class ThermalImpl : public IThermal {
   public:
    ThermalImpl() {
        discoverSensors();
        discoverCoolingDevices();
        mWorker = std::thread([this]() { pollLoop(); });
        mWorker.detach();
        LOG(INFO) << "zz930 thermal HAL initialized: sensors=" << mSensors.size()
                  << " coolingDevices=" << mCooling.size();
    }

    Return<void> getTemperatures(getTemperatures_cb _hidl_cb) override {
        hidl_vec<Temperature_1_0> out;
        std::vector<Temperature_1_0> vec;
        for (const auto &spec : mSensors) {
            Temperature_1_0 t{};
            t.type = static_cast<V1_0_TemperatureType>(static_cast<int32_t>(spec.type));
            t.name = spec.name;
            t.currentValue = milliCtoC(sensorDir(spec) + "/temp");
            t.throttlingThreshold = spec.passiveThreshold;
            t.shutdownThreshold = spec.criticalThreshold;
            t.vrThrottlingThreshold = NAN;
            vec.push_back(t);
        }
        out = vec;
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> getCpuUsages(getCpuUsages_cb _hidl_cb) override {
        hidl_vec<CpuUsage> out;
        std::vector<CpuUsage> usages;
        long clkTck = sysconf(_SC_CLK_TCK);
        if (clkTck <= 0) clkTck = 100;
        FILE *f = fopen("/proc/stat", "re");
        if (f) {
            char line[512];
            while (fgets(line, sizeof(line), f)) {
                if (strncmp(line, "cpu", 3) != 0 || line[3] < '0' || line[3] > '9') continue;
                char name[32] = {0};
                unsigned long long user = 0, nice = 0, sys = 0, idle = 0, iow = 0, irq = 0, sirq = 0, steal = 0;
                int n = sscanf(line, "%31s %llu %llu %llu %llu %llu %llu %llu %llu",
                               name, &user, &nice, &sys, &idle, &iow, &irq, &sirq, &steal);
                if (n < 8) continue;
                unsigned long long total = user + nice + sys + idle + iow + irq + sirq + steal;
                unsigned long long active = total - (idle + iow);
                CpuUsage u{};
                u.name = name;
                u.active = (active * 1000ULL) / static_cast<unsigned long long>(clkTck);
                u.total = (total * 1000ULL) / static_cast<unsigned long long>(clkTck);
                std::string onlinePath = std::string("/sys/devices/system/cpu/") + name + "/online";
                uint64_t online = 1;
                if (readU64File(onlinePath, &online)) {
                    u.isOnline = (online != 0);
                } else {
                    u.isOnline = (strcmp(name, "cpu0") == 0);
                }
                usages.push_back(u);
            }
            fclose(f);
        }
        out = usages;
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> getCoolingDevices(getCoolingDevices_cb _hidl_cb) override {
        // V1_0 CoolingType only defines FAN_RPM; this platform has no fan device.
        hidl_vec<CoolingDevice_1_0> out;
        out.resize(0);
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> getCurrentTemperatures(bool filterType, TemperatureType type,
                                        getCurrentTemperatures_cb _hidl_cb) override {
        hidl_vec<Temperature> out;
        std::vector<Temperature> vec;
        for (const auto &spec : mSensors) {
            if (filterType && spec.type != type) continue;
            vec.push_back(readOneTemperature(spec));
        }
        out = vec;
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> getTemperatureThresholds(bool filterType, TemperatureType type,
                                          getTemperatureThresholds_cb _hidl_cb) override {
        hidl_vec<TemperatureThreshold> out;
        std::vector<TemperatureThreshold> vec;
        for (const auto &spec : mSensors) {
            if (filterType && spec.type != type) continue;
            TemperatureThreshold th{};
            th.type = spec.type;
            th.name = spec.name;
            for (size_t i = 0; i < 7; ++i) {
                th.hotThrottlingThresholds[i] = NAN;
                th.coldThrottlingThresholds[i] = NAN;
            }
            if (!std::isnan(spec.passiveThreshold)) {
                th.hotThrottlingThresholds[static_cast<uint32_t>(ThrottlingSeverity::SEVERE)] =
                    spec.passiveThreshold;
            }
            if (!std::isnan(spec.criticalThreshold)) {
                th.hotThrottlingThresholds[static_cast<uint32_t>(ThrottlingSeverity::CRITICAL)] =
                    spec.criticalThreshold;
            }
            th.vrThrottlingThreshold = NAN;
            vec.push_back(th);
        }
        out = vec;
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> getCurrentCoolingDevices(bool filterType, CoolingType type,
                                          getCurrentCoolingDevices_cb _hidl_cb) override {
        hidl_vec<CoolingDevice> out;
        std::vector<CoolingDevice> vec;
        for (const auto &c : mCooling) {
            if (filterType && c.type != type) continue;
            CoolingDevice d{};
            d.type = c.type;
            d.name = c.name;
            uint64_t cur = 0;
            if (readU64File(std::string(kThermalClassDir) + "/" + c.cdevName + "/cur_state", &cur)) {
                d.value = cur;
            } else {
                d.value = 0;
            }
            vec.push_back(d);
        }
        out = vec;
        _hidl_cb(okStatus(), out);
        return Void();
    }

    Return<void> registerThermalChangedCallback(
        const sp<IThermalChangedCallback> &callback, bool filterType, TemperatureType type,
        registerThermalChangedCallback_cb _hidl_cb) override {
        ThermalStatus status = okStatus();
        if (callback == nullptr) {
            status = failStatus("Invalid nullptr callback");
            _hidl_cb(status);
            return Void();
        }
        {
            std::lock_guard<std::mutex> lock(thermal_callback_mutex_);
            for (const auto &c : callbacks_) {
                if (interfacesEqual(c.callback, callback)) {
                    status = failStatus("Same callback interface registered already");
                    break;
                }
            }
            if (status.code == ThermalStatusCode::SUCCESS) {
                callbacks_.emplace_back(callback, filterType, type);
            }
        }
        if (status.code == ThermalStatusCode::SUCCESS) {
            std::lock_guard<std::mutex> lock(wake_mutex_);
            mForceFullNotify = true;
            wake_cv_.notify_one();
        }
        _hidl_cb(status);
        return Void();
    }

    Return<void> unregisterThermalChangedCallback(
        const sp<IThermalChangedCallback> &callback,
        unregisterThermalChangedCallback_cb _hidl_cb) override {
        ThermalStatus status = okStatus();
        if (callback == nullptr) {
            status = failStatus("Invalid nullptr callback");
            _hidl_cb(status);
            return Void();
        }
        bool removed = false;
        {
            std::lock_guard<std::mutex> lock(thermal_callback_mutex_);
            size_t before = callbacks_.size();
            callbacks_.erase(
                std::remove_if(callbacks_.begin(), callbacks_.end(),
                               [&](const CallbackSetting &c) {
                                   return interfacesEqual(c.callback, callback);
                               }),
                callbacks_.end());
            removed = (callbacks_.size() != before);
        }
        if (!removed) status = failStatus("The callback was not registered before");
        _hidl_cb(status);
        return Void();
    }

   private:

    std::string sensorDir(const SensorInfo &s) const {
        return std::string(kThermalClassDir) + "/" + s.zoneName;
    }

    static TemperatureType toV2TempType(V1_0_TemperatureType t) {
        return static_cast<TemperatureType>(static_cast<int32_t>(t));
    }

    static TemperatureType classifyZone(const std::string &kernelType, std::string *nameOut, bool *known) {
        *known = true;
        if (kernelType == "soc-thermal") {
            *nameOut = "soc_skin";
            return toV2TempType(V1_0_TemperatureType::SKIN);
        }
        if (kernelType == "mt6357-battery") {
            *nameOut = "battery";
            return toV2TempType(V1_0_TemperatureType::BATTERY);
        }
        if (kernelType == "cpu-big-thermal") {
            *nameOut = "cpu_big";
            return toV2TempType(V1_0_TemperatureType::CPU);
        }
        if (kernelType == "cpu-little-thermal") {
            *nameOut = "cpu_little";
            return toV2TempType(V1_0_TemperatureType::CPU);
        }
        if (kernelType == "gpu-thermal") {
            *nameOut = "gpu";
            return toV2TempType(V1_0_TemperatureType::GPU);
        }
        *known = false;
        return toV2TempType(V1_0_TemperatureType::SKIN);
    }

    void readZoneTrips(const std::string &dir, float *passiveOut, float *critOut) {
        *passiveOut = NAN;
        *critOut = NAN;
        for (int i = 0; i < 16; ++i) {
            std::string base = dir + "/trip_point_" + std::to_string(i);
            std::string ptype;
            if (!readFirstLine(base + "_type", &ptype)) break;
            float temp = milliCtoC(base + "_temp");
            if (std::isnan(temp)) continue;
            if (ptype == "passive" && std::isnan(*passiveOut)) *passiveOut = temp;
            if (ptype == "critical" && std::isnan(*critOut)) *critOut = temp;
        }
    }

    void discoverSensors() {
        DIR *d = opendir(kThermalClassDir);
        if (!d) {
            LOG(ERROR) << "Cannot open " << kThermalClassDir;
            return;
        }
        struct dirent *ent = nullptr;
        while ((ent = readdir(d)) != nullptr) {
            std::string zname = ent->d_name;
            if (zname.rfind("thermal_zone", 0) != 0) continue;
            std::string dir = std::string(kThermalClassDir) + "/" + zname;
            std::string ktype;
            if (!readFirstLine(dir + "/type", &ktype)) continue;
            std::string name;
            bool known = false;
            TemperatureType ttype = classifyZone(ktype, &name, &known);
            if (!known) {
                LOG(INFO) << "Skipping unmapped thermal zone " << zname << " (" << ktype << ")";
                continue;
            }
            SensorInfo s;
            s.zoneName = zname;
            s.kernelType = ktype;
            s.name = name;
            s.type = ttype;
            readZoneTrips(dir, &s.passiveThreshold, &s.criticalThreshold);
            mSensors.push_back(s);
            mLastStatus[name] = ThrottlingSeverity::NONE;
            LOG(INFO) << "Sensor " << s.name << " zone=" << s.zoneName
                      << " type=" << static_cast<int>(s.type)
                      << " passive=" << s.passiveThreshold << " crit=" << s.criticalThreshold;
        }
        closedir(d);
        std::sort(mSensors.begin(), mSensors.end(),
                  [](const SensorInfo &a, const SensorInfo &b) { return a.name < b.name; });
    }

    void discoverCoolingDevices() {
        DIR *d = opendir(kThermalClassDir);
        if (!d) return;
        struct dirent *ent = nullptr;
        while ((ent = readdir(d)) != nullptr) {
            std::string cname = ent->d_name;
            if (cname.rfind("cooling_device", 0) != 0) continue;
            std::string dir = std::string(kThermalClassDir) + "/" + cname;
            std::string ctype;
            if (!readFirstLine(dir + "/type", &ctype)) continue;
            CoolingInfo c;
            c.cdevName = cname;
            c.name = ctype;
            if (ctype.find("cpufreq") != std::string::npos || ctype == "Processor") {
                c.type = CoolingType::CPU;
            } else if (ctype.find("devfreq") != std::string::npos || ctype.find("gpu") != std::string::npos) {
                c.type = CoolingType::GPU;
            } else {
                c.type = CoolingType::COMPONENT;
            }
            mCooling.push_back(c);
        }
        closedir(d);
        std::sort(mCooling.begin(), mCooling.end(),
                  [](const CoolingInfo &a, const CoolingInfo &b) { return a.name < b.name; });
    }

    static ThrottlingSeverity severityFor(const SensorInfo &s, float value) {
        if (std::isnan(value)) return ThrottlingSeverity::NONE;
        if (!std::isnan(s.criticalThreshold) && value >= s.criticalThreshold) {
            return ThrottlingSeverity::CRITICAL;
        }
        if (!std::isnan(s.passiveThreshold) && value >= s.passiveThreshold) {
            return ThrottlingSeverity::SEVERE;
        }
        return ThrottlingSeverity::NONE;
    }

    static Temperature readOneTemperature(const SensorInfo &s) {
        Temperature t{};
        t.type = s.type;
        t.name = s.name;
        t.value = milliCtoC((std::string(kThermalClassDir) + "/" + s.zoneName + "/temp"));
        t.throttlingStatus = severityFor(s, t.value);
        return t;
    }

    void pollLoop() {
        while (true) {
            {
                std::unique_lock<std::mutex> lock(wake_mutex_);
                wake_cv_.wait_for(lock, std::chrono::milliseconds(2000), [this]() {
                    return mForceFullNotify;
                });
            }
            bool fullNotify = false;
            {
                std::lock_guard<std::mutex> lock(wake_mutex_);
                fullNotify = mForceFullNotify;
                mForceFullNotify = false;
            }
            std::vector<Temperature> changed;
            for (const auto &s : mSensors) {
                Temperature t = readOneTemperature(s);
                ThrottlingSeverity prev = ThrottlingSeverity::NONE;
                {
                    std::lock_guard<std::mutex> lock(status_mutex_);
                    auto it = mLastStatus.find(s.name);
                    if (it != mLastStatus.end()) prev = it->second;
                    mLastStatus[s.name] = t.throttlingStatus;
                }
                bool statusChanged = (t.throttlingStatus != prev);
                bool activeThrottling = (t.throttlingStatus != ThrottlingSeverity::NONE);
                if (fullNotify || statusChanged || activeThrottling) {
                    changed.push_back(t);
                }
            }
            if (changed.empty()) continue;
            std::vector<CallbackSetting> callbacksCopy;
            {
                std::lock_guard<std::mutex> lock(thermal_callback_mutex_);
                callbacksCopy = callbacks_;
            }
            for (const auto &c : callbacksCopy) {
                if (c.callback == nullptr) continue;
                for (const auto &t : changed) {
                    if (c.is_filter_type && c.type != t.type) continue;
                    c.callback->notifyThrottling(t);
                }
            }
        }
    }

    std::vector<SensorInfo> mSensors;
    std::vector<CoolingInfo> mCooling;
    std::mutex thermal_callback_mutex_;
    std::vector<CallbackSetting> callbacks_;
    std::mutex status_mutex_;
    std::map<std::string, ThrottlingSeverity> mLastStatus;
    std::mutex wake_mutex_;
    std::condition_variable wake_cv_;
    bool mForceFullNotify = true;
    std::thread mWorker;
};

}  // namespace implementation
}  // namespace V2_0
}  // namespace thermal
}  // namespace hardware
}  // namespace android

using ::android::OK;
using ::android::status_t;
using ::android::hardware::configureRpcThreadpool;
using ::android::hardware::joinRpcThreadpool;
using ::android::hardware::thermal::V2_0::IThermal;
using ::android::hardware::thermal::V2_0::implementation::ThermalImpl;

int main(int /*argc*/, char ** /*argv*/) {
    ::android::sp<IThermal> service = new ThermalImpl();
    configureRpcThreadpool(4, true /* callerWillJoin */);
    status_t status = service->registerAsService("default");
    if (status != OK) {
        LOG(ERROR) << "Failed to register thermal HAL 2.0 default: " << status;
        return 1;
    }
    LOG(INFO) << "zz930 real thermal HAL 2.0 registered successfully";
    joinRpcThreadpool();
    return 1;
}
