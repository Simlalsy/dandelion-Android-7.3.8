/* Android 13 (bionic 33) compatibility shims for libcamera v0.7.2+r1 code. */
#pragma once
#include <pthread.h>
#include <sched.h>
#include <stddef.h>
#include <unistd.h>
#include <sys/syscall.h>
#include <cmath>

#ifndef LIBCAMERA_HAVE_PTHREAD_SETAFFINITY_NP
static inline int pthread_setaffinity_np(pthread_t t, size_t cpusetsize, const cpu_set_t *cpuset)
{
	return sched_setaffinity((pid_t)t, cpusetsize, cpuset);
}
#endif

/* linux/close_range.h syscall; libc wrapper only appeared in bionic after API 33. */
static inline int close_range(unsigned int first, unsigned int last, unsigned int flags)
{
	return (int)syscall(__NR_close_range, first, last, flags);
}

/* C++20 std::lerp is absent from the libc++ shipped with AOSP 13 (LLVM 14). */
namespace std {
inline float lerp(float a, float b, float t) { return a + t * (b - a); }
inline double lerp(double a, double b, double t) { return a + t * (b - a); }
inline long double lerp(long double a, long double b, long double t) { return a + t * (b - a); }
}
