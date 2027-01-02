#include <aidl/android/hardware/light/BnLights.h>
#include <log/log.h>
#include <cerrno>
#include <cstdlib>
#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <android/binder_status.h>
#include <fcntl.h>
#include <unistd.h>

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace aidl::android::hardware::light {

static const char* kBacklightPath = "/sys/class/backlight/14014000.dsi.0/brightness";
static const char* kMaxBrightnessPath = "/sys/class/backlight/14014000.dsi.0/max_brightness";

class DandelionLights : public BnLights {
  public:
    ndk::ScopedAStatus getLights(std::vector<HwLight>* types) override {
        types->clear();
        HwLight backlight;
        backlight.id = 0;
        backlight.ordinal = 1;
        backlight.type = LightType::BACKLIGHT;
        types->push_back(backlight);
        ALOGI("zz930-lights getLights: reporting BACKLIGHT id=0");
        return ndk::ScopedAStatus::ok();
    }

    ndk::ScopedAStatus setLightState(int32_t id, const HwLightState& state) override {
        if (id != 0) {
            return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
        }
        int32_t c = state.color;
        int r = (c >> 16) & 0xff;
        int g = (c >> 8) & 0xff;
        int b = c & 0xff;
        int bri255 = ((77 * r) + (150 * g) + (29 * b)) >> 8;
        if (bri255 < 0) bri255 = 0;
        if (bri255 > 255) bri255 = 255;

        int maxb = 2047;
        int mfd = open(kMaxBrightnessPath, O_RDONLY | O_CLOEXEC);
        if (mfd >= 0) {
            char buf[32] = {0};
            ssize_t n = read(mfd, buf, sizeof(buf) - 1);
            close(mfd);
            if (n > 0) {
                int v = atoi(buf);
                if (v > 0) maxb = v;
            }
        }
        int outVal = (bri255 * maxb + 127) / 255;

        int fd = open(kBacklightPath, O_WRONLY | O_CLOEXEC);
        if (fd < 0) {
            ALOGE("zz930-lights open backlight failed errno=%d", errno);
            return ndk::ScopedAStatus::fromStatus(STATUS_UNKNOWN_ERROR);
        }
        char out[32];
        int len = snprintf(out, sizeof(out), "%d\n", outVal);
        ssize_t w = write(fd, out, len);
        close(fd);
        if (w != len) {
            ALOGE("zz930-lights write backlight failed val=%d", outVal);
            return ndk::ScopedAStatus::fromStatus(STATUS_UNKNOWN_ERROR);
        }
        ALOGI("zz930-lights setLightState id=0 bri255=%d -> sysfs=%d", bri255, outVal);
        return ndk::ScopedAStatus::ok();
    }
};

}  // namespace aidl::android::hardware::light

int main() {
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    ABinderProcess_startThreadPool();
    std::shared_ptr<aidl::android::hardware::light::DandelionLights> svc =
            ndk::SharedRefBase::make<aidl::android::hardware::light::DandelionLights>();
    std::string instance = std::string(svc->descriptor) + "/default";
    binder_status_t status = AServiceManager_addService(svc->asBinder().get(), instance.c_str());
    if (status != STATUS_OK) {
        ALOGE("zz930-lights AServiceManager_addService failed status=%d", status);
        return 1;
    }
    ALOGE("zz930-lights AServiceManager_addService ok for %s", instance.c_str());
    ABinderProcess_joinThreadPool();
    return 0;
}
