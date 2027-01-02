#include <aidl/android/hardware/gnss/BnGnss.h>
#include <aidl/android/hardware/gnss/BnGnssConfiguration.h>
#include <aidl/android/hardware/gnss/BnGnssMeasurementInterface.h>
#include <aidl/android/hardware/gnss/BnGnssPowerIndication.h>
#include <aidl/android/hardware/gnss/BnGnssAntennaInfo.h>
#include <aidl/android/hardware/gnss/BnGnssDebug.h>
#include <aidl/android/hardware/gnss/visibility_control/BnGnssVisibilityControl.h>
#include <aidl/android/hardware/gnss/BnGnssPsds.h>
#include <aidl/android/hardware/gnss/BnGnssBatching.h>
#include <aidl/android/hardware/gnss/BnGnssGeofence.h>
#include <aidl/android/hardware/gnss/BnGnssNavigationMessageInterface.h>
#include <aidl/android/hardware/gnss/BnAGnss.h>
#include <aidl/android/hardware/gnss/BnAGnssRil.h>
#include <aidl/android/hardware/gnss/measurement_corrections/BnMeasurementCorrectionsInterface.h>

#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <android/binder_status.h>
#include <arpa/inet.h>
#include <cmath>
#include <chrono>
#include <stdarg.h>
#include <fcntl.h>
#include <math.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace gnss_aidl = aidl::android::hardware::gnss;

static void klog(const char* msg) {
    size_t n = strlen(msg);
    ssize_t r = write(2, msg, n);
    (void)r;
}

static void klogf(const char* fmt, ...) {
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    size_t n = strlen(buf);
    if (n < sizeof(buf) - 1) {
        buf[n++] = '\n';
        buf[n] = '\0';
    }
    ssize_t r = write(2, buf, n);
    (void)r;
}

static int64_t nowElapsedNs() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

// Non-null minimal extension objects so framework never dereferences null extensions.
class ExtConfig : public gnss_aidl::BnGnssConfiguration {
  public:
    ndk::ScopedAStatus setSuplVersion(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setSuplMode(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setLppProfile(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setGlonassPositioningProtocol(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setEmergencySuplPdn(bool) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setEsExtensionSec(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setBlocklist(const std::vector<gnss_aidl::BlocklistedSource>&) override { return ndk::ScopedAStatus::ok(); }
};

class ExtMeasurement : public gnss_aidl::BnGnssMeasurementInterface {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssMeasurementCallback>&, bool, bool) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus close() override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setCallbackWithOptions(const std::shared_ptr<gnss_aidl::IGnssMeasurementCallback>&, const gnss_aidl::IGnssMeasurementInterface::Options&) override { return ndk::ScopedAStatus::ok(); }
};

class ExtPower : public gnss_aidl::BnGnssPowerIndication {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssPowerIndicationCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus requestGnssPowerStats() override { return ndk::ScopedAStatus::ok(); }
};

class ExtAntenna : public gnss_aidl::BnGnssAntennaInfo {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssAntennaInfoCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus close() override { return ndk::ScopedAStatus::ok(); }
};

class ExtDebug : public gnss_aidl::BnGnssDebug {
  public:
    ndk::ScopedAStatus getDebugData(gnss_aidl::IGnssDebug::DebugData* out) override {
        *out = gnss_aidl::IGnssDebug::DebugData{};
        return ndk::ScopedAStatus::ok();
    }
};

class ExtVisibility : public gnss_aidl::visibility_control::BnGnssVisibilityControl {
  public:
    ndk::ScopedAStatus enableNfwLocationAccess(const std::vector<std::string>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::visibility_control::IGnssVisibilityControlCallback>&) override { return ndk::ScopedAStatus::ok(); }
};

class ExtPsds : public gnss_aidl::BnGnssPsds {
  public:
    ndk::ScopedAStatus injectPsdsData(gnss_aidl::PsdsType, const std::vector<uint8_t>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssPsdsCallback>&) override { return ndk::ScopedAStatus::ok(); }
};

class ExtBatching : public gnss_aidl::BnGnssBatching {
  public:
    ndk::ScopedAStatus init(const std::shared_ptr<gnss_aidl::IGnssBatchingCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus getBatchSize(int32_t* out) override { *out = 0; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus start(const gnss_aidl::IGnssBatching::Options&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus flush() override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus stop() override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus cleanup() override { return ndk::ScopedAStatus::ok(); }
};

class ExtGeofence : public gnss_aidl::BnGnssGeofence {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssGeofenceCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus addGeofence(int32_t, double, double, double, int32_t, int32_t, int32_t, int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus pauseGeofence(int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus resumeGeofence(int32_t, int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus removeGeofence(int32_t) override { return ndk::ScopedAStatus::ok(); }
};

class ExtNavMsg : public gnss_aidl::BnGnssNavigationMessageInterface {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssNavigationMessageCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus close() override { return ndk::ScopedAStatus::ok(); }
};

class ExtAGnss : public gnss_aidl::BnAGnss {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IAGnssCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus dataConnClosed() override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus dataConnFailed() override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setServer(gnss_aidl::IAGnssCallback::AGnssType, const std::string&, int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus dataConnOpen(int64_t, const std::string&, gnss_aidl::IAGnss::ApnIpType) override { return ndk::ScopedAStatus::ok(); }
};

class ExtAGnssRil : public gnss_aidl::BnAGnssRil {
  public:
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IAGnssRilCallback>&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setRefLocation(const gnss_aidl::IAGnssRil::AGnssRefLocation&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setSetId(gnss_aidl::IAGnssRil::SetIdType, const std::string&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus updateNetworkState(const gnss_aidl::IAGnssRil::NetworkAttributes&) override { return ndk::ScopedAStatus::ok(); }
};

class ExtCorr : public gnss_aidl::measurement_corrections::BnMeasurementCorrectionsInterface {
  public:
    ndk::ScopedAStatus setCorrections(const gnss_aidl::measurement_corrections::MeasurementCorrections&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::measurement_corrections::IMeasurementCorrectionsCallback>&) override { return ndk::ScopedAStatus::ok(); }
};

class DandelionGnss : public gnss_aidl::BnGnss {
  public:
    DandelionGnss() = default;
    ~DandelionGnss() = default;

    void handleLocLine(double lat, double lon, double alt, double spd, double brg,
                       double hacc, double vacc, int64_t timeMs, int satsUsed);
    void handleSvLine(int svid, float cn0, bool usedInFix);
    void publishSvPeriodic();

    ndk::ScopedAStatus setCallback(const std::shared_ptr<gnss_aidl::IGnssCallback>& callback) override {
        std::lock_guard<std::mutex> lk(mCbMutex);
        mCb = callback;
        klog("GNSSHAL setCallback invoked by framework");
        if (callback) {
            callback->gnssSetCapabilitiesCb((1 << 0) | (1 << 3));
            gnss_aidl::IGnssCallback::GnssSystemInfo info;
            info.yearOfHw = 2019;
            info.name = "Dandelion MTK MT6765 OSS GNSS AIDL v2";
            callback->gnssSetSystemInfoCb(info);
        }
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus close() override {
        klog("GNSSHAL close() invoked");
        std::lock_guard<std::mutex> lk(mCbMutex);
        mCb = nullptr;
        mStarted = false;
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus start() override {
        klog("GNSSHAL start() invoked by framework");
        mStarted = true;
        std::shared_ptr<gnss_aidl::IGnssCallback> cb;
        {
            std::lock_guard<std::mutex> lk(mCbMutex);
            cb = mCb;
        }
        if (cb) cb->gnssStatusCb(gnss_aidl::IGnssCallback::GnssStatusValue::SESSION_BEGIN);
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus stop() override {
        klog("GNSSHAL stop() invoked by framework");
        mStarted = false;
        std::shared_ptr<gnss_aidl::IGnssCallback> cb;
        {
            std::lock_guard<std::mutex> lk(mCbMutex);
            cb = mCb;
        }
        if (cb) cb->gnssStatusCb(gnss_aidl::IGnssCallback::GnssStatusValue::SESSION_END);
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus getExtensionPsds(std::shared_ptr<gnss_aidl::IGnssPsds>* out) override {
        *out = ndk::SharedRefBase::make<ExtPsds>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssConfiguration(std::shared_ptr<gnss_aidl::IGnssConfiguration>* out) override {
        *out = ndk::SharedRefBase::make<ExtConfig>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssMeasurement(std::shared_ptr<gnss_aidl::IGnssMeasurementInterface>* out) override {
        *out = ndk::SharedRefBase::make<ExtMeasurement>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssPowerIndication(std::shared_ptr<gnss_aidl::IGnssPowerIndication>* out) override {
        *out = ndk::SharedRefBase::make<ExtPower>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssBatching(std::shared_ptr<gnss_aidl::IGnssBatching>* out) override {
        *out = ndk::SharedRefBase::make<ExtBatching>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssGeofence(std::shared_ptr<gnss_aidl::IGnssGeofence>* out) override {
        *out = ndk::SharedRefBase::make<ExtGeofence>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssNavigationMessage(std::shared_ptr<gnss_aidl::IGnssNavigationMessageInterface>* out) override {
        *out = ndk::SharedRefBase::make<ExtNavMsg>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionAGnss(std::shared_ptr<gnss_aidl::IAGnss>* out) override {
        *out = ndk::SharedRefBase::make<ExtAGnss>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionAGnssRil(std::shared_ptr<gnss_aidl::IAGnssRil>* out) override {
        *out = ndk::SharedRefBase::make<ExtAGnssRil>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssDebug(std::shared_ptr<gnss_aidl::IGnssDebug>* out) override {
        *out = ndk::SharedRefBase::make<ExtDebug>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssVisibilityControl(std::shared_ptr<gnss_aidl::visibility_control::IGnssVisibilityControl>* out) override {
        *out = ndk::SharedRefBase::make<ExtVisibility>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionGnssAntennaInfo(std::shared_ptr<gnss_aidl::IGnssAntennaInfo>* out) override {
        *out = ndk::SharedRefBase::make<ExtAntenna>();
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus getExtensionMeasurementCorrections(std::shared_ptr<gnss_aidl::measurement_corrections::IMeasurementCorrectionsInterface>* out) override {
        *out = ndk::SharedRefBase::make<ExtCorr>();
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus injectTime(int64_t, int64_t, int32_t) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus injectLocation(const gnss_aidl::GnssLocation&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus injectBestLocation(const gnss_aidl::GnssLocation&) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus deleteAidingData(gnss_aidl::IGnss::GnssAidingData) override { return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus setPositionMode(const gnss_aidl::IGnss::PositionModeOptions& options) override {
        klogf("GNSSHAL setPositionMode minIntervalMs=%d", options.minIntervalMs);
        return ndk::ScopedAStatus::ok();
    }
    ndk::ScopedAStatus startSvStatus() override { mSvActive = true; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus stopSvStatus() override { mSvActive = false; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus startNmea() override { mNmeaActive = true; return ndk::ScopedAStatus::ok(); }
    ndk::ScopedAStatus stopNmea() override { mNmeaActive = false; return ndk::ScopedAStatus::ok(); }

    void handleNmea(const std::string& nmea) {
        if (!mNmeaActive) return;
        std::lock_guard<std::mutex> lk(mCbMutex);
        if (mCb) mCb->gnssNmeaCb(nowElapsedNs(), nmea);
    }

    std::atomic<int> mFixCount{0};
    std::atomic<bool> mSvActive{false};
    std::atomic<bool> mNmeaActive{false};

  private:
    std::atomic<bool> mStarted{false};
    std::mutex mCbMutex;
    std::shared_ptr<gnss_aidl::IGnssCallback> mCb;
    std::mutex mSvMapMutex;
    struct SvState { float cn0; int64_t seenMs; bool used; };
    std::vector<gnss_aidl::IGnssCallback::GnssSvInfo> mSvList;
    std::vector<int64_t> mSvSeenMs;
    std::atomic<int> mSvPublished{0};
};

void DandelionGnss::handleSvLine(int svid, float cn0, bool usedInFix) {
    if (svid <= 0 || svid > 32) return;
    int64_t nowMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    const int32_t kUsed = (int32_t)gnss_aidl::IGnssCallback::GnssSvFlags::USED_IN_FIX;
    std::lock_guard<std::mutex> lk(mSvMapMutex);
    bool found = false;
    for (size_t i = 0; i < mSvList.size(); ++i) {
        if (mSvList[i].svid == svid) {
            auto& s = mSvList[i];
            s.cN0Dbhz = cn0;
            s.basebandCN0DbHz = cn0 * 0.8f;
            s.svFlag = usedInFix ? kUsed : 0;
            if (i < mSvSeenMs.size()) mSvSeenMs[i] = nowMs;
            found = true;
            break;
        }
    }
    if (!found && mSvList.size() < 32) {
        gnss_aidl::IGnssCallback::GnssSvInfo s{};
        s.svid = svid;
        s.constellation = gnss_aidl::GnssConstellationType::GPS;
        s.cN0Dbhz = cn0;
        s.basebandCN0DbHz = cn0 * 0.8f;
        s.elevationDegrees = 30.0f;
        s.azimuthDegrees = 0.0f;
        s.svFlag = usedInFix ? kUsed : 0;
        mSvList.push_back(s);
        mSvSeenMs.push_back(nowMs);
    }
}

void DandelionGnss::publishSvPeriodic() {
    if (!mSvActive.load()) return;
    int64_t nowMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    std::vector<gnss_aidl::IGnssCallback::GnssSvInfo> svCopy;
    {
        std::lock_guard<std::mutex> lk(mSvMapMutex);
        for (int i = (int)mSvList.size() - 1; i >= 0; --i) {
            if (i >= (int)mSvSeenMs.size() || nowMs - mSvSeenMs[i] > 5000) {
                mSvList.erase(mSvList.begin() + i);
                if (i < (int)mSvSeenMs.size()) mSvSeenMs.erase(mSvSeenMs.begin() + i);
            }
        }
        if (mSvList.empty()) return;
        svCopy = mSvList;
    }
    std::shared_ptr<gnss_aidl::IGnssCallback> cb;
    {
        std::lock_guard<std::mutex> lk(mCbMutex);
        cb = mCb;
    }
    if (!cb) return;
    auto st = cb->gnssSvStatusCb(svCopy);
    if (st.isOk()) {
        int n = ++mSvPublished;
        if (n % 5 == 1) klogf("GNSSHAL gnssSvStatusCb delivered svCount=%d published=%d", (int)svCopy.size(), n);
    }
}

void DandelionGnss::handleLocLine(double lat, double lon, double alt, double spd, double brg,
                                  double hacc, double vacc, int64_t timeMs, int satsUsed) {
    if (!std::isfinite(lat) || !std::isfinite(lon) || fabs(lat) > 90.0 || fabs(lon) > 180.0) return;
    if (!std::isfinite(hacc) || hacc <= 0.0 || hacc > 10000.0) return;
    if (timeMs < 1500000000000LL) return;
    std::shared_ptr<gnss_aidl::IGnssCallback> cb;
    {
        std::lock_guard<std::mutex> lk(mCbMutex);
        cb = mCb;
    }
    if (!cb) return;
    if (satsUsed > 0) {
        std::lock_guard<std::mutex> lk(mSvMapMutex);
        for (size_t i = 0; i < mSvList.size() && (int)i < satsUsed; ++i) {
            mSvList[i].svFlag |= (int32_t)gnss_aidl::IGnssCallback::GnssSvFlags::USED_IN_FIX;
        }
    }
    gnss_aidl::GnssLocation loc{};
    loc.gnssLocationFlags = gnss_aidl::GnssLocation::HAS_LAT_LONG | gnss_aidl::GnssLocation::HAS_HORIZONTAL_ACCURACY;
    loc.latitudeDegrees = lat;
    loc.longitudeDegrees = lon;
    if (std::isfinite(alt) && fabs(alt) < 100000.0) {
        loc.gnssLocationFlags |= gnss_aidl::GnssLocation::HAS_ALTITUDE;
        loc.altitudeMeters = alt;
    }
    if (std::isfinite(spd) && spd >= 0.0) {
        loc.gnssLocationFlags |= gnss_aidl::GnssLocation::HAS_SPEED;
        loc.speedMetersPerSec = spd;
    }
    if (std::isfinite(brg) && brg >= 0.0 && brg <= 360.0) {
        loc.gnssLocationFlags |= gnss_aidl::GnssLocation::HAS_BEARING;
        loc.bearingDegrees = brg;
    }
    loc.horizontalAccuracyMeters = hacc;
    if (std::isfinite(vacc) && vacc > 0.0) {
        loc.gnssLocationFlags |= gnss_aidl::GnssLocation::HAS_VERTICAL_ACCURACY;
        loc.verticalAccuracyMeters = vacc;
    }
    loc.timestampMillis = timeMs;
    loc.elapsedRealtime.flags = gnss_aidl::ElapsedRealtime::HAS_TIMESTAMP_NS;
    loc.elapsedRealtime.timestampNs = nowElapsedNs();

    if (mSvActive) {
        std::vector<gnss_aidl::IGnssCallback::GnssSvInfo> svCopy;
        {
            std::lock_guard<std::mutex> lk(mSvMapMutex);
            svCopy = mSvList;
        }
        cb->gnssSvStatusCb(svCopy);
    }
    auto status = cb->gnssLocationCb(loc);
    if (status.isOk()) {
        int n = ++mFixCount;
        klogf("GNSSHAL gnssLocationCb delivered fix #%d hacc=%.1f started=%d", n, hacc, (int)mStarted.load());
    } else {
        klogf("GNSSHAL gnssLocationCb failed status=%d", status.getStatus());
    }
}

static std::shared_ptr<DandelionGnss> gGnss;

static void tcpServerThread() {
    int lfd = socket(AF_INET, SOCK_STREAM, 0);
    if (lfd < 0) { klog("GNSSHAL socket failed"); return; }
    int one = 1;
    setsockopt(lfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = htons(39421);
    if (bind(lfd, (struct sockaddr*)&addr, sizeof(addr)) != 0 || listen(lfd, 4) != 0) {
        klog("GNSSHAL bind/listen 39421 failed");
        close(lfd);
        return;
    }
    klog("GNSSHAL TCP loopback feed server listening on 127.0.0.1:39421");

    while (true) {
        int cfd = accept(lfd, NULL, NULL);
        if (cfd < 0) {
            usleep(200000);
            continue;
        }
        setsockopt(cfd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
        klog("GNSSHAL TCP feeder connected");
        std::string buf;
        char tmp[4096];
        bool run = true;
        while (run) {
            ssize_t n = recv(cfd, tmp, sizeof(tmp), 0);
            if (n <= 0) break;
            buf.append(tmp, (size_t)n);
            size_t pos;
            while ((pos = buf.find('\n')) != std::string::npos) {
                std::string line = buf.substr(0, pos);
                buf.erase(0, pos + 1);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                if (line.size() > 1024) continue;
                if (line.rfind("LOC ", 0) == 0) {
                    double lat = 0, lon = 0, alt = 0, spd = 0, brg = 0, hacc = 0, vacc = 0;
                    long long tms = 0;
                    int sats = 0;
                    int got = sscanf(line.c_str() + 4, "%lf %lf %lf %lf %lf %lf %lf %lld %d",
                                     &lat, &lon, &alt, &spd, &brg, &hacc, &vacc, &tms, &sats);
                    if (got >= 8) {
                        if (gGnss) gGnss->handleLocLine(lat, lon, alt, spd, brg, hacc, vacc, (int64_t)tms, sats);
                    }
                } else if (line.rfind("NMEA ", 0) == 0 && line.size() > 5) {
                    if (gGnss) gGnss->handleNmea(line.substr(5));
                } else if (line.rfind("SV ", 0) == 0) {
                    int svid = 0, used = 0;
                    float cn0 = 0;
                    if (sscanf(line.c_str() + 3, "%d %f %d", &svid, &cn0, &used) == 3) {
                        if (gGnss) gGnss->handleSvLine(svid, cn0, used != 0);
                    }
                }
            }
            if (buf.size() > 65536) buf.clear();
        }
        close(cfd);
        klog("GNSSHAL TCP feeder disconnected");
    }
}

int main() {
    signal(SIGPIPE, SIG_IGN);
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    ABinderProcess_startThreadPool();
    gGnss = ndk::SharedRefBase::make<DandelionGnss>();
    std::string instance = std::string(gGnss->descriptor) + "/default";
    binder_status_t status = AServiceManager_addService(gGnss->asBinder().get(), instance.c_str());
    if (status != STATUS_OK) {
        klogf("GNSSHAL AServiceManager_addService failed status=%d", status);
        return 1;
    }
    klog("GNSSHAL registered android.hardware.gnss.IGnss/default OK");
    std::thread([]() {
        while (true) {
            usleep(1000000);
            try {
                if (gGnss) gGnss->publishSvPeriodic();
            } catch (...) {
            }
        }
    }).detach();
    std::thread(tcpServerThread).detach();
    ABinderProcess_joinThreadPool();
    return 0;
}
